"""Generated citations through the same tool contract as a real host."""
import os
from pathlib import Path
import random
import tempfile
import unittest
from unittest.mock import patch

from integrations.mcp_server import call_tool


class Connections(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, WIKI_NOTES_STORE=str(self.root), WIKI_NOTES_PROJECT="lab"))

    def tool(self, op, **kwargs):
        reply = call_tool(self.root, "wiki_" + op, kwargs)
        self.assertFalse(reply["isError"], reply)
        return reply["structuredContent"]

    def note(self, text, **kwargs):
        return self.tool("create", text=text, **kwargs)["ref"]

    def read(self, ref, **kwargs):
        return self.tool("read", ref=ref, **kwargs)["items"][0]

    def test_labeled_citation_round_trips_and_tracks_current_original(self):
        rng = random.Random(202)
        for n in range(1, 10):
            label = f"编号 {n}"
            evidence = f"复核 {rng.randrange(10000)}"
            lines = ["other"] * (n - 1) + [evidence, "after"]
            ref = self.note("\r\n".join(lines), title=label, kind="source")
            citation = f"[[{ref}#L{n}|{label}]]"
            page = self.note("依据 " + citation)
            self.assertIn(page, self.tool("search", query=label, format="refs")["items"])
            self.assertEqual(self.read(citation)["text"], evidence)
            self.tool("edit", ref=ref, before=evidence, after="已撤回")
            self.assertEqual(self.read(citation)["text"], "已撤回")
            self.assertEqual(self.tool("check", ref=ref)["backlinks"][0]["ref"], page)
            self.tool("delete", ref=ref)
            self.assertEqual(self.tool("check", ref=page)["broken_links"][0]["target"], f"{ref}#L{n}")

    def test_link_budget_per_root_deduplicates_and_respects_selection(self):
        a = self.note("未选\n证据🍎\n其他", kind="source")
        b = self.note("第 2 页")
        root = self.note(f"[[{b}]]\n[[{a}#L2|原文]] [[{a}#L2]] [[{b}]]\n[[absent]]")
        self.assertNotIn("linked", self.read(root))
        for n in range(1, 11):
            rows = self.tool("read", refs=[root, root], start_line=2, end_line=2, linked_chars=n)["items"]
            self.assertEqual(*rows)
            payload = "".join(x["text"] for x in rows[0]["linked"])
            self.assertEqual(payload, "证据🍎第 2 页"[:n])
            self.assertEqual(rows[0]["links_truncated"], n < len("证据🍎第 2 页"))
        away = self.note("私有", project="elsewhere")
        item = self.note(f"[[{away}]] [[{a}#L42]] [[absent]] [[{b}]]")
        rows = self.read(item, linked_chars=20)["linked"]
        self.assertEqual([r.get("text") for r in rows], [None, None, "第 2 页"])
        self.assertTrue(all("error" in r for r in rows[:2]))
        reply = call_tool(self.root, "wiki_read", {"ref": root, "linked_chars": 50})
        self.assertEqual({r["ref"] for r in reply["_meta"]["wiki-notes"]}, {a, b, root})
        for bad in [0, -1, False, "1"]:
            self.assertTrue(call_tool(self.root, "wiki_read", {"ref": root, "linked_chars": bad})["isError"])
