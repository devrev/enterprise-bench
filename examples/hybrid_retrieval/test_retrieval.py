import json
import tempfile
import unittest
import zipfile
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

from retrieval import QUERY, embedding_text, load_fixtures, rank, sample_pools, structured


class RetrievalTests(unittest.TestCase):
    def test_sampling_is_repeatable_and_independent_of_fixture_order(self):
        rows = [
            dict(ticket_id=f"TKT-{i}", components=[part])
            for i, part in enumerate("ABBBBBB", start=1)
        ]
        rows += [dict(ticket_id=f"TKT-{i}") for i in range(8, 14)]
        issue = dict(components=["A"])
        base, extra, coverage = sample_pools(issue, rows, sample_size=3)
        self.assertEqual((base, extra, coverage), sample_pools(issue, rows[::-1], sample_size=3))
        self.assertEqual([r["ticket_id"] for r in base], ["TKT-1", "TKT-3", "TKT-5", "TKT-6"])
        self.assertEqual([r["ticket_id"] for r in extra], ["TKT-8", "TKT-9", "TKT-12"])

    def test_missing_component_representations_go_only_in_additional_pool(self):
        rows = [
            dict(ticket_id="TKT-1", components=[]),
            dict(ticket_id="TKT-2", components=None),
            dict(ticket_id="TKT-3"),
        ] + [dict(ticket_id=f"TKT-{i}", components=["B"]) for i in range(4, 7)]
        base, extra, coverage = sample_pools(dict(components=["A"]), rows, sample_size=3)
        self.assertEqual(extra, rows[:3])
        self.assertEqual(base, rows[3:])
        self.assertEqual(coverage, dict(fixture=6, populated=3, missing=3, overlap=0))

    def test_reference_and_component_are_separate(self):
        issue = dict(issue_id="ISS-42", title="See TKT-12", description="", components=["A"])
        pool = [
            dict(ticket_id="TKT-12", subject="", description=""),
            dict(ticket_id="TKT-23", subject="", description="Tracked by iss-42.", components=None),
            dict(ticket_id="TKT-120", subject="ISS-420", description="", components=["A"]),
        ]
        self.assertEqual(structured(issue, pool), (["TKT-12", "TKT-23"], ["TKT-120"]))

    def test_embedding_text_masks_ids_and_ignores_metadata(self):
        row = dict(
            subject="ISS-42: tkt-12",
            description="on PART-041 has 3 failures",
            ticket_id="TKT-999",
            tags=["private"],
            evidence="evaluation-only phrase",
        )
        self.assertEqual(
            embedding_text(row, "subject").split(), [":", "on", "has", "3", "failures"]
        )

    def test_loader_reads_only_the_two_retrieval_members(self):
        allowed = {
            "pm_json_data/issues.json": [{"issue_id": QUERY}],
            "cs_json_data/tickets.json": [{"ticket_id": "TKT-7"}],
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "fixture.zip"
            with zipfile.ZipFile(path, "w") as archive:
                for name, data in allowed.items():
                    archive.writestr(name, json.dumps(data))
                archive.writestr("email_json_data/messages.json", "held-out evidence")
                archive.writestr("calendar_json_data/events.json", "held-out evidence")
            with patch.object(
                zipfile.ZipFile, "open", autospec=True, side_effect=zipfile.ZipFile.open
            ) as opened:
                issue, tickets = load_fixtures(path)
            self.assertCountEqual([call.args[1] for call in opened.call_args_list], allowed)
            self.assertEqual((issue["issue_id"], tickets[0]["ticket_id"]), (QUERY, "TKT-7"))

    @unittest.skipUnless(find_spec("numpy"), "ranking test requires the example's numpy dependency")
    def test_numeric_ties_and_scores_survive_filtering_and_reordering(self):
        import numpy as np

        pool = [
            dict(ticket_id="TKT-20", components=["A"]),
            dict(ticket_id="TKT-2", components=["A"]),
            dict(ticket_id="TKT-5"),
        ]
        vectors = np.array([[0, 1], [0, 1], [1, 0]], dtype=np.float32)
        query = np.array([1, 0], dtype=np.float32)
        for rows, matrix in ((pool, vectors), (pool[::-1], vectors[::-1])):
            indices, scores = rank(query, matrix, rows)
            filtered, eligible_scores = rank(query, matrix, rows, {"A"})
            ids = [rows[i]["ticket_id"] for i in indices]
            self.assertEqual(ids, ["TKT-5", "TKT-2", "TKT-20"])
            self.assertEqual([rows[i]["ticket_id"] for i in filtered], ids[1:])
            np.testing.assert_array_equal(eligible_scores, scores[1:])


if __name__ == "__main__":
    unittest.main()
