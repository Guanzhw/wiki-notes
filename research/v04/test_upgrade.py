"""A real 0.3.0 store, first write on 0.4 and later edits by a previous host."""
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest

from plugin import WikiNotes
from .report import ROOT
from .study import git


@unittest.skipUnless((ROOT / ".git").exists(), "requires Git history")
class Upgrade(unittest.TestCase):
    def test_old_citations_are_bound_before_first_edit_and_old_writes_invalidate_digest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with tarfile.open(fileobj=io.BytesIO(git("archive", "v0.3.0", "plugin"))) as src:
                src.extractall(root, filter="data")
            store = root / "notes"

            def old(op, **fields):
                cmd = [sys.executable, "-IB", root / "plugin/wiki_notes.py", "--store", store, "--project", "lab"]
                result = json.loads(subprocess.check_output(cmd, cwd=root, text=True,
                                    input=json.dumps(dict(op=op, **fields))+"\n"))
                self.assertTrue(result["ok"], result)
                return result["result"]

            source = old("create", kind="source", text="A\nB")["ref"]
            page = old("create", text=f"[[{source}#L2]]")["ref"]
            notes = WikiNotes(store, "lab")
            notes.request("edit", ref=source, before="A", after="zero\nA")
            moved, = notes.read(page, linked_chars=100)["linked"]
            self.assertEqual(moved["suggested_ref"], source+"#L3")
            for n, before in enumerate(("zero", "1", "2"), 1):
                body = before+"\nA\nB"
                self.assertEqual(notes.request("create", kind="source", text=body)["ref"], source)
                old("edit", ref=source, before=before, after=str(n))
                self.assertTrue(notes.request("create", kind="source", text=body)["created"])
                self.assertEqual(notes.request("create", kind="source", text=f"{n}\nA\nB")["ref"], source)
            old("delete", ref=source)
            self.assertTrue(notes.request("create", kind="source", text="3\nA\nB")["created"])

    def test_old_client_link_created_after_upgrade_never_delivers_the_wrong_region(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with tarfile.open(fileobj=io.BytesIO(git("archive", "v0.3.0", "plugin"))) as src:
                src.extractall(root, filter="data")
            store = root / "notes"
            notes = WikiNotes(store, "lab")
            cmd = [sys.executable, "-IB", root / "plugin/wiki_notes.py", "--store", store, "--project", "lab"]
            for n in (1, 2, 4):
                raw = notes.request("create", kind="source", text=f"header\nAlpha {n}")["ref"]
                req = dict(op="create", text=f"Alpha [[{raw}#L2]]")
                row = json.loads(subprocess.check_output(cmd, cwd=root, text=True, input=json.dumps(req)+"\n"))
                owner = row["result"]["ref"]
                self.assertEqual(notes.read(owner, linked_chars=40)["linked"][0]["text"], f"Alpha {n}")
                notes.request("edit", ref=raw, before="header", after="header\n"+"Beta 422\n"*n+"more")
                for label in ("Alpha", "renamed"):
                    if label != "Alpha":
                        notes.request("edit", ref=owner, before="Alpha", after=label)
                    preview = notes.read(owner, linked_chars=40)["linked"][0]
                    self.assertIn(preview.get("reason"), ("unverified_citation", "moved"))
                    self.assertNotIn("text", preview)
                    self.assertEqual(notes.request("check", ref=owner)["broken_links"][0]["reason"], preview["reason"])
