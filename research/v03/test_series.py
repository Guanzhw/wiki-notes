"""Offline invariants for the ten archived comparisons. No model or store access."""
import contextlib
import io
import json
import unittest

from .experiment import HERE, RESULTS, digest, git, total, verify


class Series(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.records = [json.loads((RESULTS / f"r{i:02}.json").read_text()) for i in range(1, 11)]

    def test_regrade_every_delivery_and_reconcile_model_usage(self):
        ids, deliveries, tokens, calls = set(), 0, 0, 0
        for i, data in enumerate(self.records, 1):
            self.assertEqual(data["round"], f"{i:02}")
            with contextlib.redirect_stdout(io.StringIO()):
                verify(data, HERE / f"r{i:02}.py")
            for row in data["results"]:
                deliveries += 1
                calls += len(row["calls"])
                tokens += total(row)
                self.assertFalse(row["over_limit"])
                for receipt in row["receipts"]:
                    self.assertNotIn(receipt["id_hash"], ids)
                    ids.add(receipt["id_hash"])
        self.assertEqual((deliveries, calls, len(ids), tokens), (90, 208, 272, 610413))

    def test_frozen_candidates_and_harness(self):
        if not (HERE.parents[1] / ".git").exists():
            self.skipTest("requires the Git history")
        for i, data in enumerate(self.records, 1):
            base = f"v0.2.{i-1}"
            candidate = data["commits"]["B"]
            self.assertEqual(git("rev-parse", base + "^{commit}").decode().strip(), data["commits"]["A"])
            self.assertEqual(digest(git("show", candidate + ":research/v03/experiment.py")), data["harness"])
            self.assertEqual(digest(git("show", f"{candidate}^:research/v03/r{i:02}.py")), data["fixture"])
            version = f"0.2.{i}" if i < 10 else "0.3.0"
            for path in ["package.json", "integrations/pi/package.json"]:
                self.assertEqual(json.loads(git("show", candidate + ":" + path))["version"], version)

    def test_accepted_ref_lookup_preserves_results_at_scale(self):
        data = json.loads((RESULTS / "scale.json").read_text())
        for size in ["100", "10000"]:
            self.assertEqual(data[size]["A"]["output_sha256"], data[size]["B"]["output_sha256"])
        self.assertLess(10 * data["10000"]["B"]["steps"], data["10000"]["A"]["steps"])
