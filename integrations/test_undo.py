"""A caller-held edit inverse must never overwrite a later change."""
from pathlib import Path
import os
import tempfile
import unittest
from unittest.mock import patch

from integrations.mcp_server import call_tool
from plugin import WikiNotes
from plugin.store import Project


class Undo(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, WIKI_NOTES_STORE=str(self.root), WIKI_NOTES_PROJECT="lab"))
        self.w = WikiNotes(self.root, "lab")

    def create(self, text):
        return self.w.request("create", text=text)["ref"]

    def test_recover_before_first_of_multiple_edits_and_no_retained_history(self):
        for n, original in enumerate(("", "aa", "old {{ref:literal}}", "# Before\n🍎\r\n")):
            ref = self.create(original)
            edits = [dict(op="edit", ref=ref, before=original, after="# Interim"),
                     dict(op="edit", ref=ref, field="title", before="Interim", after="fixed"),
                     dict(op="edit", ref=ref, before="# Interim", after="end"),
                     dict(op="edit", ref=ref, field="description", before="", after="updated"),
                     dict(op="edit", ref=ref, field="arxiv", before="", after="2410.16682")]
            args = dict(return_undo=True, reason="test reason", idempotency_key=str(n))
            first = self.w.batch(edits, dry_run=True, **args)
            self.assertFalse(first["committed"])
            changed = self.w.batch(edits, **args)
            self.assertEqual(changed["reason"], args["reason"])
            self.assertTrue(changed["committed"])
            replay = self.w.batch(edits, **args)
            self.assertTrue(replay["replayed"])
            self.assertNotIn("undo", replay)
            with Project(self.root, "lab").transaction() as db:
                for row in db.execute("SELECT result FROM retries"):
                    for s in ("test reason", "old {{ref:literal}}", "# Before", "undo"):
                        self.assertNotIn(s, row[0])
            plan = changed["undo"]
            self.assertEqual(len(plan["operations"]), 1)
            preview = self.w.batch(**plan, dry_run=True)
            self.assertIn("-end", preview["items"][0]["diff"])
            self.assertEqual(self.w.read(ref)["text"], "end")
            restored = self.w.batch(**plan)
            self.assertTrue(restored["committed"])
            row = self.w.read(ref)
            self.assertEqual((row["text"], row["description"], row["arxiv"]), (original, "", None))
            self.assertEqual(row["revision"], 7)
            self.assertFalse(self.w.batch(**plan)["ok"])
            self.w.request("edit", ref=ref, before=original, after="# Next")
            self.assertEqual(self.w.read(ref)["title"], "Next")

    def test_stale_at_every_position_rolls_everything_back(self):
        for stale in range(4):
            refs = [self.create("old") for _ in range(4)]
            result = self.w.batch([dict(op="edit", ref=ref, before="old", after="new") for ref in refs],
                                  return_undo=True)
            self.w.request("edit", ref=refs[stale], before="new", after="other writer")
            undo = self.w.batch(**result["undo"])
            self.assertFalse(undo["committed"])
            self.assertTrue(undo["items"][stale]["conflict"])
            self.assertEqual([r["text"] for r in self.w.read(refs=refs)],
                             ["other writer" if i == stale else "new" for i in range(4)])

    def test_undo_never_confirms_a_changed_source(self):
        source = self.create("first")
        original = f"[[{source}#L1]]"
        ref = self.create(original)
        request = dict(return_undo=True, operations=[dict(op="edit", ref=ref, before=original, after="gone")])
        report = call_tool(self.root, "wiki_batch", request)["structuredContent"]
        self.w.request("edit", ref=source, before="first", after="other")
        self.assertFalse(self.w.batch(**report["undo"], validate_links=True)["ok"])
        self.assertTrue(self.w.batch(**report["undo"])["committed"])
        link, = self.w.read(ref, linked_chars=40)["linked"]
        self.assertEqual(link["reason"], "unverified_citation")
        self.assertNotIn("text", link)

    def test_no_empty_or_partial_restore_promises(self):
        ref = self.create("old")
        edit = dict(op="edit", ref=ref, before="old", after="new")
        for opts in (dict(operations=[edit], atomic=False),
                     dict(operations=[edit, dict(op="delete", ref=ref)])):
            with self.assertRaises(ValueError):
                self.w.batch(**opts, return_undo=True)
        for e in ({**edit, "before":"absent"}, {**edit, "after":"old"}):
            self.assertNotIn("undo", self.w.batch([e], return_undo=True))
        self.assertEqual(self.w.read(ref)["text"], "old")
