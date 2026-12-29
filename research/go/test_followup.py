import unittest
import json

from .followup import evidence


class Evidence(unittest.TestCase):
    def test_every_marked_turn_is_required_even_in_one_session(self):
        for count in (1, 2, 4):
            turns = [dict(role="user", has_answer=True, content="same words") for _ in range(count)]
            turns.append(dict(role="assistant", has_answer=True, content="same words"))
            row = dict(question_type="knowledge-update", question_id="x", answer="2",
                       answer_session_ids=["s"], haystack_session_ids=["s"], haystack_sessions=[turns],
                       haystack_dates=["today"])
            sources, _, labels = evidence(row)
            self.assertEqual(len(labels), count)
            self.assertEqual(len(set(labels.values())), count)
            self.assertTrue(all(t in sources[0]["text"] for t in labels.values()))
            self.assertEqual(evidence({**row, "question_id": "x_abs"})[-1], {})

    def test_index_validation_ignores_unrelated_examples_in_sources(self):
        from unittest.mock import patch
        from .followup import run_one
        from . import live

        for n in (1, 3):
            row = dict(question_type="knowledge-update", question_id="x", answer="2",
                       answer_session_ids=["s"], haystack_session_ids=["s"],
                       haystack_sessions=[[dict(role="user", content="[[unresolved]] " * n, has_answer=True)]],
                       haystack_dates=["today"])
            with patch.object(live, "turn", return_value={"content": "- topic [[S01]]"}), \
                    patch.object(live, "answer"):
                self.assertTrue(run_one(row, "I")["index"]["committed"])


class Recheck(unittest.TestCase):
    def test_paired_runs_and_provenance(self):
        from .followup_report import audit, git, report
        data = audit()
        summary = report(data)
        self.assertEqual([len(data[k]) for k in ("nextA", "nextI", "nextB", "confirmA", "confirmB")],
                         [20, 19, 20, 20, 20])
        self.assertFalse(summary["recommend_index"])
        self.assertEqual(sum(summary["index"]["outcomes"].values()), 19)
        for ref in ("4c797d4", "f73f1b3"):
            self.assertEqual(git("diff", "3b1d683", ref, "--", "plugin", "integrations/tools.json"), "")
        for key in ("read", "list", "search"):
            specs = [json.loads(git("show", f"{ref}:integrations/tools.json"))[key]
                     for ref in ("151e075", "245fa96")]
            self.assertEqual(*specs)

    def test_bundle_regression_and_path_import(self):
        from .followup_report import RESULTS
        from research.v04.replay import run
        for job in ("--handoffs", "--recover"):
            self.assertEqual(run("v0.4.0", "G", job), run("245fa96", "G", job))
        sizes = json.loads((RESULTS / "files.json").read_text())["results"]
        self.assertEqual([r["mib"] for r in sizes], [1, 32, 128])
        self.assertLess(sizes[-1]["new"] * 4, sizes[-1]["old"])
