"""Use an actual v0.5.0 engine as the other host on the same project."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from plugin import WikiNotes
from .engines import parent


class Upgrade(unittest.TestCase):
    def test_existing_cursor_and_committed_keys(self):
        with TemporaryDirectory() as tmp, parent("v0.5.0") as original:
            old, new = original(Path(tmp), "local"), WikiNotes(Path(tmp), "local")
            text = "# 温度\n读数 12\n读数 17\n读数 18\n# 例外\n读数 25"
            ref = old.request("create", text=text)["ref"]
            opts = dict(format="passages", queries=["读数", "例外"], limit=1)
            search = old.search(**opts)
            part = old.read(ref, section="温度", max_chars=5)
            rest = new.read(ref, cursor=part["next_cursor"], max_chars=200)
            self.assertEqual(part["text"] + rest["text"], "# 温度\n读数 12\n读数 17\n读数 18")
            more = new.search(**opts, cursor=search["next_cursor"])
            self.assertEqual([len(g["hits"]) for g in more["groups"]], [1, 0])
            self.assertEqual(more["groups"][0]["hits"][0]["match_ref"], ref + "#L3")
            for engine, retry, before, after, rev in [
                (old, new, "12", "14", 1),
                (new, old, "17", "15", 2),
            ]:
                write = dict(op="edit", ref=ref, before=before, after=after)
                plan = dict(
                    operations=[write],
                    expected_revision={ref: rev},
                    atomic=True,
                    validate_links=True,
                    idempotency_key=f"rule-{rev}",
                    return_undo=True,
                )
                first = engine.batch(**plan)
                self.assertTrue(first["committed"] and first["undo"])
                repeated = retry.batch(**plan)
                self.assertEqual(repeated["items"], first["items"])
                self.assertTrue(repeated["replayed"])
                self.assertNotIn("undo", repeated)
                self.assertEqual(new.read(ref)["revision"], rev + 1)
            with self.assertRaisesRegex(ValueError, "Stale"):
                new.search(**opts, cursor=search["next_cursor"])
            with self.assertRaisesRegex(ValueError, "Stale"):
                new.read(ref, cursor=part["next_cursor"])

    def test_atomic_check_is_visible_to_new_host_and_rolls_back_on_old(self):
        with TemporaryDirectory() as tmp, parent("v0.5.0") as original:
            old, new = original(Path(tmp), "local"), WikiNotes(Path(tmp), "local")
            source = old.request("create", kind="source", text="approved")["ref"]
            target = old.request("create", text="open")["ref"]
            ops = [
                dict(op="edit", ref=target, before="open", after="closed"),
                dict(op="check_revision", ref=source, expected_revision=1),
            ]
            failed = old.batch(ops, atomic=True)
            self.assertFalse(failed["committed"])
            self.assertIn("Unknown operation", failed["items"][1]["error"])
            self.assertEqual(new.read(target)["text"], "open")
            saved = new.batch(ops, return_undo=True)
            self.assertTrue(saved["committed"])
            self.assertEqual(old.read(target)["text"], "closed")
            self.assertTrue(old.batch(**saved["undo"])["committed"])
            self.assertEqual(new.read(target)["text"], "open")
