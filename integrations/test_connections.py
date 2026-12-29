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
