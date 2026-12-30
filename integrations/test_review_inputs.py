"""A review acknowledges exactly the revisions seen at launch, never an operation log."""

from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from integrations.gardener import review
from integrations.mcp_server import call_tool
from plugin import WikiNotes
from plugin.review import baseline, checkpoint_path
from plugin.store import Project


class ReviewInputs(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, WIKI_NOTES_STORE=str(self.base), WIKI_NOTES_PROJECT="lab"))
        self.w = WikiNotes(self.base, "lab")
        self.p = Project(self.base, "lab")
        self.file = checkpoint_path(self.p)

    def add(self, text):
        return self.w.request("create", text=text, title=f"title {text}")["ref"]

    def diff(self, **args):
        return self.w.request("list", format="changes", **args)

    def checkpoint(self, visit=None):
        with patch("integrations.gardener.run_host", side_effect=visit):
            return review(self.base, ["fixture"])

    def test_reassembled_changes_with_any_page_size_and_no_file_access(self):
        base = [self.add(f"secret-marker-{i}") for i in range(8)]
        self.assertFalse(self.file.exists())
        new = self.diff()
        self.assertIsNone(new["review_version"])
        self.assertEqual(["unreviewed"] * 9, [r["change"] for r in new["items"]])
        self.assertFalse(self.file.exists())
        self.assertEqual(self.checkpoint(), "review completed")
        self.assertEqual(self.diff()["items"], [])
        for j in range(3):
            self.w.request("edit", ref=base[2], field="title", before=str(j + 2), after=str(j + 3))
        self.w.request("edit", ref="INDEX", before="", after="current")
        for i in (6, 0, 3):
            self.w.delete(base[i])
        added = [self.add(f"new {n}") for n in range(3)]
        self.w.delete(self.add("never visible at a checkpoint"))
        for size in range(1, 12):
            with patch.object(Project, "body", side_effect=AssertionError("opened body")):
                row = self.diff(limit=size)
                found = []
                while True:
                    self.assertEqual(row["has_more"], row["next_cursor"] is not None)
                    found.extend(row["items"])
                    if not row["has_more"]:
                        break
                    self.assertEqual(len(row["items"]), size)
                    row = self.diff(limit=size, cursor=row["next_cursor"])
            self.assertEqual(
                [x["ref"] for x in found],
                [new["items"][0]["ref"], base[2], *added, base[0], base[3], base[6]],
            )
            self.assertEqual(
                [x["change"] for x in found], ["updated"] * 2 + ["added"] * 3 + ["missing"] * 3
            )
            self.assertEqual([x["revision"] for x in found], [2, 4, 1, 1, 1, None, None, None])
            for missing in found[-3:]:
                self.assertEqual(set(missing), {"ref", "revision", "change"})
        response = call_tool(self.base, "wiki_list", dict(format="changes", max_title_chars=3))
        self.assertFalse(response["isError"])
        self.assertTrue(response["structuredContent"]["items"][1]["title_truncated"])
        self.assertEqual(self.checkpoint(), "review completed")
        self.assertEqual(self.checkpoint(), "unchanged")
        self.assertEqual(self.diff()["items"], [])
        self.assertNotIn(b"secret-marker", self.file.read_bytes())
        with closing(sqlite3.connect(self.file)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM review_inputs").fetchone()[0], 1)
        _, current = baseline(self.p)
        self.assertEqual({self.p.ref(key) for key in current}, set(self.w.request("list", format="refs", project="lab")))
        self.assertTrue(all(type(v) is int for v in current.values()))

    def test_retry_and_real_concurrent_writer_keep_intervening_versions_visible(self):
        ref = self.add("rule")
        self.checkpoint()
        self.w.request("edit", ref=ref, before="rule", after="change")
        start = self.diff()
        call = {"op": "edit", "ref": ref, "before": "change", "after": "concurrent"}

        def visit(*_):
            self.assertEqual(self.diff(), start)
            self.assertEqual(self.checkpoint(), "already running")
            reply = subprocess.run(
                [sys.executable, "-B", "-m", "integrations.bridge", "--project-dir", str(self.base)],
                input=json.dumps(call) + "\n",
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertTrue(json.loads(reply.stdout)["ok"])

        self.assertEqual(self.checkpoint(visit), "review completed")
        after = self.diff()
        self.assertEqual(after["review_version"], start["version"])
        self.assertEqual([(r["ref"], r["revision"]) for r in after["items"]], [(ref, 3)])
        with self.assertRaises(ValueError):
            self.checkpoint(ValueError("unresolved write"))
        self.assertEqual(self.diff(), after)
        self.assertEqual(self.checkpoint(), "review completed")
        self.assertFalse(self.diff()["items"])

    def test_legacy_or_displaced_checkpoint_is_explicitly_unknown(self):
        ref = self.add("one")
        with closing(sqlite3.connect(self.file)) as db, db:
            db.execute("CREATE TABLE checkpoint(id INTEGER PRIMARY KEY, version INTEGER NOT NULL)")
            db.execute("INSERT INTO checkpoint VALUES(1,1)")
        self.assertIsNone(self.diff()["review_version"])
        self.assertEqual(self.checkpoint(), "unchanged")
        self.w.request("edit", ref=ref, before="one", after="two")
        self.assertEqual(self.checkpoint(), "review completed")
        self.assertFalse(self.diff()["items"])
        self.w.request("edit", ref=ref, before="two", after="three")
        with closing(sqlite3.connect(self.file)) as db, db:
            db.execute("INSERT OR REPLACE INTO checkpoint VALUES(1,3)")
        self.assertIsNone(self.diff()["review_version"])
        self.assertEqual([r["change"] for r in self.diff()["items"]], ["unreviewed"] * 2)

    def test_cursors_bound_to_both_snapshots_and_project(self):
        self.add("old")
        self.checkpoint()
        self.add("first")
        self.add("second")
        first = self.diff(limit=1)["next_cursor"]
        self.assertTrue(first)
        self.assertEqual(len(self.diff(cursor=first)["items"]), 1)
        self.add("third")
        with self.assertRaisesRegex(ValueError, "Stale"):
            self.diff(cursor=first)
        later = self.diff(limit=1)["next_cursor"]
        self.checkpoint()
        with self.assertRaisesRegex(ValueError, "Stale"):
            self.diff(cursor=later)
        peer = WikiNotes(self.base, "peer")
        self.assertIsNone(peer.request("list", format="changes")["review_version"])
        with self.assertRaisesRegex(ValueError, "Stale"):
            peer.request("list", format="changes", cursor=later)
        with self.assertRaises(ValueError):
            self.w.request("list", cursor=later)
        for bad in ("0", "r1.x", "not-a-cursor", 1, False):
            with self.assertRaises(ValueError):
                self.diff(cursor=bad)
        for invalid in (-1, 0, None, True, "10"):
            with self.assertRaises(ValueError):
                self.diff(limit=invalid)

    def test_undo_and_dry_run_are_classified_by_committed_revision(self):
        ref = self.add("original")
        self.checkpoint()
        edits = [dict(op="edit", ref=ref, before="original", after="different")]
        self.w.batch(edits, dry_run=True)
        self.assertFalse(self.diff()["items"])
        result = self.w.batch(edits, return_undo=True)
        self.assertTrue(self.w.batch(**result["undo"])["committed"])
        self.assertEqual(self.w.read(ref)["text"], "original")
        (item,) = self.diff()["items"]
        self.assertEqual((item["change"], item["revision"]), ("updated", 3))
