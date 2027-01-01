# /// script
# requires-python = ">=3.12,<3.14"
# dependencies = [
#   "huggingface-hub==0.36.0", "numpy==2.2.6",
#   "onnxruntime==1.23.2", "tokenizers==0.22.1",
# ]
# ///
"""Run with uv run --no-project --python 3.12 examples/hybrid_retrieval/retrieval.py."""

import hashlib
import json
import random
import re
import statistics
import zipfile
from pathlib import Path
from time import perf_counter

ARCHIVE = Path(__file__).resolve().parents[2] / "artifacts/data.zip"
MODEL = "sentence-transformers/all-MiniLM-L6-v2"
REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
QUERY = "ISS-40001"
SEED = 157
IDENTIFIER = re.compile(r"\b[a-z][a-z0-9_]*-\d+\b", re.I)


def ticket_number(row):
    return int(row["ticket_id"].removeprefix("TKT-"))


def record_text(row, heading):
    return row[heading] + "\n" + row["description"]


def embedding_text(row, heading):
    return IDENTIFIER.sub(" ", record_text(row, heading))


def load_fixtures(archive_path=ARCHIVE):
    with zipfile.ZipFile(archive_path) as archive:
        with archive.open("pm_json_data/issues.json") as source:
            issue = next(r for r in json.load(source) if r["issue_id"] == QUERY)
        with archive.open("cs_json_data/tickets.json") as source:
            tickets = json.load(source)
    return issue, tickets


def sample_pools(issue, tickets, sample_size=2000):
    components = set(issue["components"])
    same, other, missing = [], [], []
    for ticket in tickets:
        parts = ticket.get("components") or []
        if components.intersection(parts):
            same.append(ticket)
        elif parts:
            other.append(ticket)
        else:
            missing.append(ticket)
    rng = random.Random(SEED)
    base = same + rng.sample(sorted(other, key=ticket_number), sample_size)
    extra = rng.sample(sorted(missing, key=ticket_number), sample_size)
    coverage = dict(
        fixture=len(tickets),
        populated=len(same) + len(other),
        missing=len(missing),
        overlap=len(same),
    )
    return sorted(base, key=ticket_number), sorted(extra, key=ticket_number), coverage


def encoder():
    import numpy as np
    import onnxruntime as ort
    from huggingface_hub import hf_hub_download
    from tokenizers import Tokenizer

    def artifact(name):
        return hf_hub_download(MODEL, name, revision=REVISION, token=False)

    tokenizer = Tokenizer.from_file(artifact("tokenizer.json"))
    tokenizer.enable_truncation(max_length=256)
    tokenizer.enable_padding(pad_id=0, pad_token="[PAD]")
    options = ort.SessionOptions()
    options.intra_op_num_threads = 4
    model = ort.InferenceSession(
        artifact("onnx/model.onnx"), options, providers=["CPUExecutionProvider"]
    )

    def encode(texts):
        batches = []
        for start in range(0, len(texts), 32):
            tokens = tokenizer.encode_batch(texts[start : start + 32])
            inputs = {
                name: np.asarray([getattr(t, attr) for t in tokens], dtype=np.int64)
                for name, attr in (
                    ("input_ids", "ids"),
                    ("attention_mask", "attention_mask"),
                    ("token_type_ids", "type_ids"),
                )
            }
            hidden = model.run(["last_hidden_state"], inputs)[0]
            mask = inputs["attention_mask"][:, :, None].astype(np.float32)
            means = (hidden * mask).sum(axis=1) / mask.sum(axis=1)
            batches.append(means / np.linalg.norm(means, axis=1, keepdims=True))
        return np.concatenate(batches)

    return encode


def structured(issue, pool):
    issue_text = record_text(issue, "title")
    mentioned = {m.upper() for m in IDENTIFIER.findall(issue_text)}
    issue_ref = re.compile(r"\b" + re.escape(issue["issue_id"]) + r"\b", re.I)
    direct, overlap = [], []
    components = set(issue["components"])
    for row in pool:
        if row["ticket_id"] in mentioned or issue_ref.search(record_text(row, "subject")):
            direct.append(row["ticket_id"])
        if components.intersection(row.get("components") or []):
            overlap.append(row["ticket_id"])
    return direct, overlap


def rank(query, embeddings, pool, components=None):
    import numpy as np

    indices = np.arange(len(pool))
    if components is not None:
        indices = np.asarray(
            [
                i
                for i, row in enumerate(pool)
                if components.intersection(row.get("components") or [])
            ],
            dtype=int,
        )
        embeddings = embeddings[indices]
    scores = np.einsum("ij,j->i", embeddings, query, optimize=False)
    ticket_numbers = [ticket_number(pool[i]) for i in indices]
    order = np.lexsort((ticket_numbers, -scores))
    return indices[order], scores[order]


def measure(operation, repeats):
    samples = []
    for _ in range(repeats):
        start = perf_counter()
        value = operation()
        samples.append(perf_counter() - start)
    return value, statistics.median(samples)


def run_pool(issue, pool, query, documents):
    components = set(issue["components"])
    return {
        "structured": measure(lambda: structured(issue, pool), 31),
        "semantic": measure(lambda: rank(query, documents, pool), 31),
        "hybrid": measure(lambda: rank(query, documents, pool, components), 31),
    }


def evaluate(pool, results, documented):
    ids = [r["ticket_id"] for r in pool]
    fingerprint = "\n".join(row["ticket_id"] for row in sorted(pool, key=ticket_number))
    (direct, overlap), structured_s = results["structured"]
    report = dict(
        pool_size=len(ids),
        pool_sha256=hashlib.sha256(fingerprint.encode()).hexdigest(),
        structured=dict(
            explicit=direct,
            overlap_count=len(overlap),
            documented_in_overlap=documented in overlap,
            ms=structured_s * 1000,
        ),
    )
    for method in ("semantic", "hybrid"):
        (indices, scores), seconds = results[method]
        ranked = [ids[i] for i in indices]
        position = ranked.index(documented) + 1 if documented in ranked else None
        report[method] = dict(
            candidates=len(ranked),
            rank=position,
            top1=position == 1,
            top5=position in range(1, 6),
            ms=seconds * 1000,
            top=[
                dict(id=ids[i], subject=pool[i]["subject"], cosine=float(score))
                for i, score in zip(indices[:5], scores[:5])
            ],
        )
    return report


def main():
    import numpy as np

    issue, tickets = load_fixtures()
    base, extra, coverage = sample_pools(issue, tickets)
    del tickets
    encode = encoder()
    query, query_s = measure(lambda: encode([embedding_text(issue, "title")]), 1)

    def embed(rows):
        return encode([embedding_text(r, "subject") for r in rows])

    documents, base_s = measure(lambda: embed(base), 1)
    additions, extra_s = measure(lambda: embed(extra), 1)
    expanded = base + extra
    baseline = run_pool(issue, base, query[0], documents)
    sensitivity = run_pool(issue, expanded, query[0], np.concatenate((documents, additions)))
    # Both retrieval runs are complete before using the external judgment.
    (semantic_indices, scores), _ = sensitivity["semantic"]
    documented = "TKT-40001"
    first = next(pos for pos, idx in enumerate(semantic_indices) if idx >= len(base))
    print(
        json.dumps(
            dict(
                query=QUERY,
                model=MODEL,
                revision=REVISION,
                seed=SEED,
                coverage=coverage,
                embedding_seconds=dict(issue=query_s, base=base_s, additional=extra_s),
                documented=documented,
                baseline=evaluate(base, baseline, documented),
                sensitivity=evaluate(expanded, sensitivity, documented),
                first_missing=dict(
                    rank=first + 1,
                    id=expanded[semantic_indices[first]]["ticket_id"],
                    cosine=float(scores[first]),
                ),
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
