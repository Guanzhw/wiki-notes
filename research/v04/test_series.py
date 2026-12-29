"""Regrade all recorded trials and check the frozen inputs, offline."""
import json
import runpy
import unittest

from .recovery import grade, tasks
from .replay import preflight
from .report import ROOT, load, pick, recovery
from .sequence import episode
from .study import HERE, MODEL, digest, git, score


class Series(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pairs = [load(f"{i:02}") for i in range(1, 10)]
        cls.series = {arm: load("10-" + arm) for arm in "CABFG"}
        cls.recovery = {arm: recovery(arm) for arm in "AFG"}

    def check_row(self, row, answer, evidence, valid):
        self.assertEqual(row["correct"], row["answer"] == str(answer) and valid)
        self.assertEqual(row["over_limit"], len(row["calls"]) > 6)
        for call in row["calls"]:
            self.assertEqual(len(call["delivered"]), len(evidence))
            self.assertRegex(call["output_hash"], "^[0-9a-f]{64}$")
            if call["error"]:
                self.assertFalse(any(call["delivered"]))
        self.assertEqual(row["delivered"],
                         [any(c["delivered"][i] for c in row["calls"]) for i in range(len(evidence))])

    def test_paired_fixtures_and_postconditions(self):
        for i, data in enumerate(self.pairs, 1):
            number = f"{i:02}"
            self.assertEqual(data["number"], number)
            fixture = HERE / f"r{number}.py"
            self.assertEqual(data["fixture"], digest(fixture.read_bytes()))
            self.assertEqual(data["harness"], digest((HERE / "study.py").read_bytes()))
            config = runpy.run_path(str(fixture))
            tasks = {}
            for arm in "AB":
                for case in config["cases"](arm):
                    for j, turn in enumerate(case["turns"]):
                        tasks[arm, case["name"], j] = case, turn
            for row in data["rows"]:
                case, (_, answer, evidence) = tasks.pop((row["arm"], row["name"], row["turn"]))
                valid = "grade" not in config or config["grade"](case, row)
                self.check_row(row, answer, evidence, valid)
            self.assertFalse(tasks)

    def test_continuous_handoffs_and_disk_checks(self):
        for arm, data in self.series.items():
            self.assertEqual(data["arm"], arm)
            self.assertEqual(data["script"], digest((HERE / "sequence.py").read_bytes()))
            self.assertEqual([r["step"] for r in data["rows"]], list(range(1, 101)))
            for row in data["rows"]:
                i, j = divmod(row["step"] - 1, 10)
                _, answer, evidence = episode(i)[j]
                self.assertEqual("write_ok" in row, j == 5)
                if j == 5:
                    self.assertEqual(row["write_ok"], row["actual"] == row["expected"])
                self.check_row(row, answer, evidence, row.get("write_ok", True))
        for i in range(5, 100, 10):
            self.assertEqual(len({d["rows"][i]["target"] for d in self.series.values()}), 1)

    def test_recovery_matches_frozen_tasks_and_disk_state(self):
        for arm, data in self.recovery.items():
            self.assertEqual(data["arm"], arm)
            self.assertEqual(data["commit"], self.series[arm]["commit"])
            self.assertEqual(data["script"], digest((HERE / "recovery.py").read_bytes()))
            for case, row in zip(tasks(), data["rows"], strict=True):
                kind, name, value, _ = case
                self.assertEqual((row["kind"], row["name"]), (kind, name))
                expected = dict(signed=str(value+value//10), confirm="OK", paths="BOTH")[kind]
                self.assertEqual(row["expected"], expected)
                self.check_row(dict(row, correct=row["answer_ok"]), expected, range(1 if kind == "confirm" else 2), True)
                self.assertEqual(row["passed"], grade(row))
                if kind != "confirm" or not row["passed"]:
                    self.assertEqual(row["before"], row["after"])
            self.assertEqual(sum(r["passed"] for r in data["rows"]), {"A": 2, "F": 4, "G": 6}[arm])

    @unittest.skipUnless((ROOT / ".git").exists(), "requires Git history")
    def test_preflight_reports_are_distinct_from_link_validity(self):
        results = list(preflight())
        self.assertEqual(len(results), 6)
        for arm, name, response, reply in results:
            self.assertEqual(response, reply)
            self.assertEqual(response, "OK" if arm == "A" or name == "preflight-2" else "BAD")

    def test_no_duplicate_receipts_or_unaccounted_usage(self):
        receipts = set()
        rows = []
        for data in [*self.pairs, *self.series.values(), *self.recovery.values()]:
            self.assertEqual((data["model"], data["pi"]), (MODEL, "1.7.0"))
            rows.extend(data["rows"])
            for row in data["rows"]:
                self.assertTrue(row["receipts"])
                for receipt in row["receipts"]:
                    self.assertNotIn(receipt["id_hash"], receipts)
                    receipts.add(receipt["id_hash"])
                    self.assertGreater(receipt["input"], 0)
                    self.assertGreater(receipt["output"], 0)
        initial = rows[:358]
        self.assertEqual((len(rows), len(receipts)), (576, 1833))
        self.assertEqual(sum(len(r["calls"]) for r in rows), 1534)
        self.assertEqual(sum(t["input"] + t["output"] for r in rows for t in r["receipts"]), 5288545)
        self.assertEqual(sum(len(r["receipts"]) for r in initial), 1148)
        self.assertEqual(score(initial), dict(correct=350, supported=336, tokens=3489197, tools=947, errors=24))

    def test_import_gate(self):
        data = json.loads((ROOT / "results/v04/scale.json").read_text())
        self.assertLessEqual(data["B"]["repeated_reads"] * 20, data["A"]["repeated_reads"])

    @unittest.skipUnless((ROOT / ".git").exists(), "requires Git history")
    def test_git_provenance_and_release_choice(self):
        def commit(ref):
            return git("rev-parse", ref + "^{commit}").decode().strip()

        def blob(ref, name):
            return git("show", ref + ":" + name)

        for i, data in enumerate(self.pairs, 1):
            candidate = data["commits"]["B"]
            self.assertEqual(data["commits"]["A"], commit(f"v0.3.{i-1}"))
            self.assertEqual(commit(f"v0.3.{i}^"), candidate)
            self.assertEqual(digest(blob(candidate + "^", f"research/v04/r{i:02}.py")), data["fixture"])
            self.assertEqual(digest(blob(candidate + "^", "research/v04/study.py")), data["harness"])
        for arm, ref in zip("CAG", ("v0.3.0", "v0.3.9", "v0.4.0^")):
            self.assertEqual(self.series[arm]["commit"], commit(ref))
        self.assertEqual(self.series["B"]["commit"], "d9b3e851151fb85fe5127ee019df57938263f78b")
        self.assertEqual(self.series["F"]["commit"], "7557f74c71f5a792562e1974dfa80515d3482eab")
        for arm in self.series:
            self.assertEqual(self.series[arm]["script"], digest(blob("v0.3.1^^", "research/v04/sequence.py")))
        chosen = pick(*(score(self.series[arm]["rows"]) for arm in "AB"))
        self.assertEqual(chosen, "B")
        self.assertEqual(commit("v0.4.0^^^"), commit("v0.3.9"))
        self.assertEqual(digest(blob("v0.4.0^^", "research/v04/recovery.py")), self.recovery["G"]["script"])
        changes = git("diff", "--name-only", self.series["G"]["commit"], "v0.4.0").decode().splitlines()
        self.assertTrue(changes)
        self.assertTrue(all(p.startswith(("research/v04/", "results/v04/")) for p in changes), changes)
        for path in ("package.json", "integrations/pi/package.json"):
            self.assertEqual(json.loads(blob("v0.4.0", path))["version"], "0.4.0")
