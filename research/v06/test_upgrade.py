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

    def test_originals_transcripts_and_mixed_anchors_survive_projection(self):
        from base64 import b64encode
        from itertools import product
        from plugin.store import Project

        with TemporaryDirectory() as tmp, parent("v0.5.19") as original:
            root = Path(tmp)
            old, new = original(root, "local"), WikiNotes(root, "local")

            def compare(op, **args):
                before = old.request(op, **args)
                self.assertEqual(new.request(op, **args), before)
                return before

            files = []
            for suffix, phrase, creator in product(
                ("txt", "bin"), (None, "βeta\nneedle\n原文"), (old, new)
            ):
                asset = dict(filename="notes." + suffix, base64=b64encode(b"line\n2").decode())
                opt = {"search_text": phrase} if phrase else {}
                source = creator.request("create", attachment=asset, **opt)
                self.assertEqual(
                    source["extraction_status"],
                    "ready" if phrase else ("pending" if suffix == "txt" else "unsupported"),
                )
                ref = source["ref"]
                files.append(ref)
                compare("read", ref=ref)
                first, second = ref + "#L2", ref + "#search_text=L2"
                owner = creator.request("create", text=f"[[{first}]] [[{second}]]")["ref"]
                for cap in (1, 3, 10):
                    compare("read", refs=[first, second], total_chars=cap, format="report")
                    compare("read", ref=owner, linked_chars=20, max_link_chars=cap)
                    compare("read", refs=[dict(ref=ref, view="search_text", expected_revision=2)])
                compare("check", ref=owner)
                new.request("edit", ref=ref, field="title", before=asset["filename"], after="renamed")
                compare("read", ref=owner, linked_chars=40)
                compare("check", ref=owner)
                if phrase:
                    args = dict(ref=ref, view="search_text", max_chars=2)
                    item = compare("read", **args)
                    while item.get("next_cursor"):
                        item = compare("read", ref=ref, cursor=item["next_cursor"])
                    check = dict(
                        op="confirm_citation",
                        ref=owner,
                        target=second,
                        expected_revision=1,
                        target_revision=2,
                    )
                    compare("batch", operations=[check], return_undo=False, dry_run=True)
            queries = dict(refs=files, format="grouped", queries=["line", "needle"], limit=1)
            for kind in ("literal", "terms"):
                item = compare("search", match=kind, **queries)
                while item["has_more"]:
                    item = compare("search", match=kind, cursor=item["next_cursor"], **queries)
            with Project(root, "local").transaction(write=True) as db:
                db.execute("DROP TABLE note_metadata")
            compare("read", refs=files + [r + "#search_text=L2" for r in files])
            compare("search", **queries)
            compare("check")
