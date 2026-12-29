"""Offline checks. Use a clone with full release history for the historical comparisons."""
from copy import deepcopy
import json
import subprocess
import unittest

from .report import RESULTS, ROOT, load, recommend, summarize, verify
from research.v04.replay import run


class Results(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = load()
        cls.stats = {name: summarize(rows) for name, rows in cls.rows.items()}

    def test_frozen_runtime(self):
        for experiment, ref in [("pilot", "v0.4.0"), ("control", "v0.4.0"),
                                ("candidate", "87c6851"), ("final", "87c6851")]:
            commit = json.loads((RESULTS / (experiment + ".json")).read_text())["commit"]
            self.assertEqual(commit[:7], "98e03b1" if ref == "v0.4.0" else ref)
            subprocess.run(["git", "diff", "--exit-code", ref, commit, "--", "plugin", "integrations",
                            "package.json", "docs", "bin", "README.md"], cwd=ROOT, check=True)

    def test_old_calls_and_recovery(self):
        for job, count in [("--handoffs", 100), ("--recover", 6)]:
            old = run("v0.4.0", "G", job)
            self.assertEqual(len(old), count)
            self.assertEqual(run("87c6851", "G", job), old)

    def test_choice_uses_pilot_only(self):
        self.assertTrue(recommend(self.stats["pilotA"], self.stats["candidateA"]))
        base = dict(grounded=5, correct=10, tokens=100)
        for changes, want in [({"grounded": 6, "correct": 9}, False), ({"grounded": 6}, True),
                              ({"grounded": 4, "tokens": 70}, False), ({"tokens": 95}, True),
                              ({"tokens": 96}, False)]:
            self.assertEqual(recommend(base, {**base, **changes}), want)

    def test_separate_index_fallbacks(self):
        paired = [(a, b) for a, b in zip(self.rows["pilotA"], self.rows["pilotB"], strict=True)
                  if b["index"]["committed"]]
        self.assertEqual(len(paired), 5)
        self.assertEqual([summarize(rows)["grounded"] for rows in zip(*paired)], [2, 2])
        for b in self.rows["pilotB"]:
            if not b["index"]["committed"]:
                self.assertEqual(b["index"]["receipts"][0]["finish"], "length")

    def test_receipt_and_evidence_integrity(self):
        row = deepcopy(self.rows["pilotA"][0])
        seen = set()
        verify(row, seen)
        with self.assertRaises(ValueError):
            verify(row, seen)
        row["covered"] = not row["covered"]
        with self.assertRaises(ValueError):
            verify(row, set())
