"""Independent selections in one request, with stable text and native media."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from integrations.mcp_server import TOOLS, call_tool
from plugin import WikiNotes


class ReadReports(unittest.TestCase):
    def setUp(self):
        self.store = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, WIKI_NOTES_STORE=str(self.store), WIKI_NOTES_PROJECT="lab"))
        self.wiki = WikiNotes(self.store, "lab")
        self.body = "# rules\n铅笔 🍏 cost\n\nsecond\n# next\nother"
        self.page = self.wiki.request("create", text=self.body)["ref"]
        self.source = self.wiki.request("create", text="alpha\nbeta\ngamma", kind="source")["ref"]

    def test_heterogeneous_order_and_continuations(self):
        for budget in (1, 2, 5, 13):
            entries = [{"ref": self.page, "section": "rules", "paragraph": 1},
                       {"ref": self.source, "start_line": 2, "end_line": 3},
                       {"ref": self.page, "start_line": 2, "end_line": 2}, self.page + "#L1"]
            expected = ["铅笔 🍏 cost", "beta\ngamma", "铅笔 🍏 cost", "# rules"]
            actual = [""] * len(entries)
            todo = list(enumerate(entries))
            while todo:
                rows = self.wiki.read(refs=[e for _, e in todo], max_chars=budget, format="report")["items"]
                pending = []
                for j, ((i, _), row) in enumerate(zip(todo, rows, strict=True)):
                    self.assertEqual((j, True, None), (row["index"], row["ok"], row["error"]))
                    self.assertLessEqual(len(row["text"]), budget)
                    actual[i] += row["text"]
                    if row["has_more"]:
                        pending.append((i, {"ref": row["ref"], "cursor": row["next_cursor"]}))
                todo = pending[::-1]
            self.assertEqual(actual, expected)

    def test_stale_foreign_missing_and_invalid_are_local(self):
        cursor = self.wiki.read(self.source, max_chars=1)["next_cursor"]
        self.wiki.request("edit", ref=self.source, before="beta", after="new")
        peer = WikiNotes(self.store, "other").request("create", text="elsewhere")["ref"]
        refs = [{"ref": self.source, "cursor": cursor}, {"ref": peer, "max_chars": 2},
                {"ref": self.page, "fake": 42}, "objects/missing", {"ref": self.page, "section": "next"}]
        for offset in range(len(refs)):
            rotated = refs[offset:] + refs[:offset]
            rows = self.wiki.read(refs=rotated, format="report")["items"]
            rows = rows[-offset:] + rows[:-offset]
            self.assertEqual([r["ok"] for r in rows], [False, True, False, False, True])
            self.assertEqual([r.get("text") for r in rows], [None, "el", None, None, "# next\nother"])
        self.assertIsInstance(self.wiki.read(self.source), str)
        self.assertIsInstance(self.wiki.read(refs=[self.page, self.source]), list)
        self.assertTrue(self.wiki.read(self.page, format="report")["items"][0]["ok"])
        self.assertFalse(self.wiki.read("objects/missing", format="report")["items"][0]["ok"])

    def test_shape_and_mcp_delivery(self):
        self.assertIn("report", TOOLS["wiki_read"]["inputSchema"]["properties"]["format"]["enum"])
        for n in (1, 25, 27):
            if n == 27:
                self.wiki.batch([dict(op="create", text=str(i)) for i in range(25)])
            page = self.wiki.request("list", format="report")
            self.assertEqual(page["has_more"], bool(page["next_cursor"]))
            self.assertIsInstance(page["items"][0], dict)
        media = self.wiki.request("create", attachment=dict(filename="test.png", base64="AA=="))["ref"]
        for refs in ([self.page], [media, self.source, "missing"], ["missing"]):
            r = call_tool(self.store, "wiki_read", dict(format="report", refs=refs))
            self.assertEqual(r["isError"], refs == ["missing"])
            self.assertEqual(json.loads(r["content"][0]["text"]), r["structuredContent"])
            self.assertEqual(len(r["structuredContent"]["items"]), len(refs))
            self.assertNotIn("AA==", r["content"][0]["text"])
            self.assertEqual([b["data"] for b in r["content"] if b["type"] == "image"],
                             ["AA=="] if media in refs else [])

    def test_inline_attachments_and_paths_infer_the_same_type(self):
        for name in ("a.png", "a.jpeg", "a.txt", "a.pdf", "a.unknown"):
            path = self.store / name
            path.write_bytes(b"a")
            direct = self.wiki.request("create", attachment=dict(filename=name, base64="YQ=="))
            host = self.wiki.request("create", attachment_path=str(path))
            self.assertEqual(direct["media_type"], host["media_type"])
        forced = self.wiki.request("create", attachment=dict(filename="a.png", base64="YQ==",
                                                               media_type="application/octet-stream"))
        self.assertEqual(forced["media_type"], "application/octet-stream")
