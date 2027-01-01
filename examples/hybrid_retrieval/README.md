# Finding support tickets for one engineering escalation

**Non-standard data-access experiment for Enterprise-Bench 2.0.** An engineer investigating FX rounding wants to find the customer ticket behind PM issue `ISS-40001`. Many tickets describe a small remainder after currency conversion. Can a local sentence model retrieve the documented ticket, and does filtering by product component change its rank?

## Run from the repository root

```sh
uv run --no-project --python 3.12 examples/hybrid_retrieval/retrieval.py
```

The command prints JSON for both pools. On first use, uv installs the script’s dependencies and the script downloads the public MiniLM tokenizer and ONNX weights. Inference runs locally on CPU. With the same Python, package cache and model cache, set `UV_OFFLINE=1 HF_HUB_OFFLINE=1` to repeat offline.

Use the tracked `artifacts/data.zip` from commit `caaa5e633c8c2d9dfd346a339fe7f62a949754b8` (SHA-256 `682ed699cf093202deecdea206c874d8aafc2978782d224958cc4cd872f34ece`). The script reads the raw PM issues and Support tickets directly from the archive. Fixture IDs here are imported identifiers. [Data schema](../../docs/data-schema.md)

## Retrieval and evaluation

- **Baseline pool.** Keep all 2,003 tickets sharing the issue’s component, `PART-041`. Sample 2,000 tickets with other populated components. Sort each sampling population by numeric ticket ID and sample without replacement with Python’s random generator seeded at 157.
- **Sensitivity pool.** Keep the baseline intact and use the next draw from the same generator to add 2,000 tickets with empty component metadata. Reuse the original query and baseline ticket vectors so adding candidates is the only change.
- **Structured.** Search the issue title and description for exact ticket IDs and ticket subjects and descriptions for the exact issue ID. Report those mentions separately from the unordered set of tickets sharing a component.
- **Semantic.** Embed issue title or ticket subject plus description. Strip tokens shaped like `ISS-40001`, `TKT-40001` and `PART-041` before tokenization. Use MiniLM with a 256-token limit, attention-masked mean pooling, L2 normalization and cosine ranking. Break equal scores by ascending numeric ticket ID. [Pinned model revision](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/tree/1110a243fdf4706b3f48f1d95db1a4f5529b4d41)
- **Hybrid.** Keep tickets sharing a structured component, then apply the same cosine ranking and tie-break.
- **Held-out judgment.** Email `EMAIL-0042` discusses the customer ticket and engineering issue together. Event `EVT-0138` names the ticket in its subject and the issue in the escalation request. They document one pair. Retrieval reads neither source. After ranking, the evaluator checks the position of `TKT-40001`.

## Measured results

| Method | Baseline candidates | Expanded candidates | Documented ticket in each pool | Median retrieval, baseline / expanded |
|---|---:|---:|---|---:|
| Structured | 2,003 overlap | 2,003 overlap | In overlap set, zero explicit mentions | 12.15 / 18.37 ms |
| Semantic | 4,003 | 6,003 | Rank 1, in top 5 | 0.76 / 1.12 ms |
| Hybrid | 2,003 | 2,003 | Rank 1, in top 5 | 0.98 / 1.10 ms |

Both ranked methods returned the same leading tickets in both pools.

| Rank | Ticket | Cosine |
|---:|---|---:|
| 1 | TKT-40001 | 0.789931 |
| 2 | TKT-104101 | 0.637823 |
| 3 | TKT-112226 | 0.635322 |
| 4 | TKT-276712 | 0.635141 |
| 5 | TKT-402694 | 0.634936 |

The first newly admitted ticket, `TKT-133388`, entered the semantic ranking at **45** (cosine **0.624602**). It reports unexplained remainders on 59 converted settlements despite correct original-currency totals and exchange rates. That symptom merits investigation. Its relationship to this escalation is unverified. The hybrid filter excludes it because its component list is empty.

Times are for one macOS arm64 run on Python 3.12. Retrieval is the median of 31 in-memory runs per method and includes filtering and ordering where applicable. Encoding took 26.53 s for baseline tickets, 11.71 s for the additions and 16.01 ms for the query. Archive reads, model loading and downloads are outside those timings. Compare pool fingerprints, top IDs and rounded scores across runs. The JSON includes both complete SHA-256 fingerprints (expected prefixes `fcd17b0d20ee` and `e78d174b8196`).

## Interpretation and limits

The model surfaced the documented escalation from symptom text alone. Component filtering added no top-five benefit here. The chosen pair shares a component, so the filter was guaranteed to retain it. The stratified pools deliberately overrepresent that component. Across all 377,053 tickets, 241,901 (64.16%) have empty component metadata and cannot pass this filter. The added sample covers only 2,000 of them.

There is one judged pair and no exhaustive list of relevant tickets. Unverified results can still be related. Precision, population recall and general claims about link recovery would require further judgments. These ranks belong to this offline example and are separate from the MCP leaderboard.

To run the six synthetic regression tests without downloading model weights:

```sh
uv run --no-project --python 3.12 --with numpy==2.2.6 python -m unittest discover -s examples/hybrid_retrieval -v
```
