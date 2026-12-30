"""Search and direct reads agree on paths and freshness under the same per-group budget."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from integrations.mcp_server import call_tool
from plugin import WikiNotes


class SearchDepth(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(
            patch.dict(os.environ, WIKI_NOTES_STORE=str(self.folder), WIKI_NOTES_PROJECT="lab")
        )
        self.w = WikiNotes(self.folder, "lab")

    def add(self, text, **opts):
        return self.w.request("create", text=text, **opts)["ref"]

    def hits(self, ref, **args):
        result = self.w.search("transfer", ref=ref, **{"format": "passages", **args})
        return result["groups"][0]["hits"]

    def test_read_and_search_traverse_same_paths_under_variable_limits(self):
        first = self.add("body\nevidence 1", kind="source")
        transcribed = self.w.request(
            "create", attachment={"filename": "note.bin", "base64": "AQ=="}, search_text="transcript"
        )["ref"]
        shared = self.add(f"[[{first}#L2]] [[{transcribed}#search_text=L1]]")
        a = self.add(f"key [[{shared}]]")
        b = self.add(f"[[{shared}]] [[wiki://peer/a]]")
        root = self.add(f"transfer [[{a}]] [[{b}]]\n[[{first}]]")
        self.w.request("edit", ref=b, before="[[wiki://peer/a]]", after=f"[[{root}]] [[wiki://peer/a]]")
        for mode in ("literal", "terms"):
            for depth in range(1, 6):
                for budget in (1, len(f"key [[{shared}]]") - 1, 119, 239, 560, 1200):
                    opts = dict(linked_chars=budget, link_depth=depth)
                    (hit,) = self.hits(root, match=mode, snippet_chars=4, **opts)
                    expected = self.w.read(root + "#L1", **opts)
                    self.assertEqual(hit["linked"], expected["linked"])
                    self.assertEqual(hit["links_truncated"], expected["links_truncated"])
                    self.assertLessEqual(sum(len(r.get("text", "")) for r in hit["linked"]), budget)
                    if budget == 1200 and depth >= 3:
                        self.assertEqual(
                            [r["ref"] for r in hit["linked"]],
                            [a, b, shared, first + "#L2", transcribed + "#search_text=L1"],
                        )
                        self.assertEqual(hit["linked"][-1]["text"], "transcript")
                    if budget < len(f"key [[{shared}]]"):
                        self.assertEqual([r["ref"] for r in hit["linked"]], [a])

    def test_independent_query_budgets_pagination_and_depth_invalidation(self):
        source = self.add("important datum")
        branch = self.add(f"see [[{source}]]")
        body = f"transfer market [[{branch}]]\n" * 4
        parent = self.add(body)
        for fmt in ("grouped", "passages"):
            for mode in ("literal", "terms"):
                args = dict(match=mode, format=fmt, ref=parent, linked_chars=100, link_depth=2, limit=2)
                queries = ["transfer", "market", "transfer"]
                for i in range(2):
                    groups = self.w.search(queries=queries, **args)["groups"]
                    self.assertEqual(groups[0], groups[2])
                    for group in groups:
                        self.assertEqual(group["has_more"], i == 0)
                        self.assertEqual(len(group["hits"]), 2)
                        self.assertEqual(
                            sum(len(r["text"]) for h in group["hits"] for r in h["linked"]), 100
                        )
                        self.assertEqual(group["hits"][0]["linked"][-1]["text"], "important datum")
                    if i == 0:
                        cursor = self.w.search(queries=queries, **args)["next_cursor"]
                        with self.assertRaisesRegex(ValueError, "mismatched"):
                            self.w.search(queries=queries, **{**args, "link_depth": 1, "cursor": cursor})
                        args["cursor"] = cursor

    def test_changed_citation_is_not_delivered_as_current_but_another_valid_path_works(self):
        source = self.add("before", kind="source")
        early = self.add(f"[[{source}#L1]] [[{source}#L1]]")
        self.w.request("edit", ref=source, before="before", after="newer")
        late = self.add(f"[[{source}#L1]]")
        for parents in ((early, late), (late, early), (early,)):
            root = self.add("transfer " + " ".join(f"[[{p}]]" for p in parents))
            reply = call_tool(
                self.folder,
                "wiki_search",
                dict(ref=root, query="transfer", linked_chars=600, link_depth=2, format="passages"),
            )
            self.assertFalse(reply["isError"])
            (hit,) = reply["structuredContent"]["groups"][0]["hits"]
            self.assertEqual([r["via"] for r in hit["linked"] if "error" in r], [early])
            targets = [r for r in hit["linked"] if r["depth"] == 2 and "text" in r]
            self.assertEqual([r["text"] for r in targets], ["newer"] if late in parents else [])
            self.assertEqual(
                [r["ref"] for r in reply["_meta"]["wiki-notes"]],
                list(parents) + ([source] if late in parents else []),
            )

    def test_depth_needs_explicit_group_budget(self):
        root = self.add("transfer")
        for depth in (None, 0, True, -2, "2", 2.2):
            with self.assertRaisesRegex(ValueError, "link_depth"):
                self.hits(root, linked_chars=200, link_depth=depth)
        with self.assertRaisesRegex(ValueError, "linked_chars"):
            self.hits(root, link_depth=2)
        with self.assertRaisesRegex(ValueError, "grouped"):
            self.w.search("transfer", linked_chars=200, link_depth=2)
