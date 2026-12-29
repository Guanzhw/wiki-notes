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

    def test_breadth_first_deduplicates_shared_targets_and_stops_on_cycles(self):
        source = self.note("第一条\n第二条", kind="source")
        left = self.note(f"[[{source}#L1]]")
        right = self.note(f"[[{source}#L1]] [[{source}#L2]]")
        root = self.note(f"[[{left}]] [[{right}]]")
        self.tool("edit", ref=left, before="]]", after=f"]] [[{root}]]")
        expected = [left, right, source + "#L1", source + "#L2"]
        for depth in (1, 2, 3, 20, 5000):
            links = self.read(root, linked_chars=500, link_depth=depth)["linked"]
            self.assertEqual([r["ref"] for r in links], expected[:2] if depth == 1 else expected)
            if depth > 1:
                self.assertEqual([r["via"] for r in links], [root, root, left, right])
                self.assertEqual([r["depth"] for r in links], [1, 1, 2, 2])
        for n in range(1, 260, 17):
            links = self.read(root, linked_chars=n, link_depth=10)["linked"]
            self.assertLessEqual(sum(len(r["text"]) for r in links), n)
            self.assertEqual([r["ref"] for r in links], expected[:len(links)])
        for opts in [dict(link_depth=2), dict(link_depth=0, linked_chars=30)]:
            self.assertTrue(call_tool(self.root, "wiki_read", {"ref": root, **opts})["isError"])

    def test_examples_do_not_create_edges_in_whole_sliced_or_resumed_reads(self):
        for i, fence in enumerate(["```", "~~~~", "`"]):
            example, rule = self.note(f"sample-{i}"), self.note(f"rule-{i}")
            sample = f"[[{example}|code]]"
            if i < 2:
                lines = [fence + "md", sample, fence]
            else:
                lines = ["Example", f"`{sample}`", "End"]
            text = "\r\n".join([*lines, f"[[{rule}]]"])
            root = self.note(text)
            with self.subTest(fence=fence, op="check"):
                self.assertFalse(self.tool("check", ref=example)["backlinks"])
                self.assertEqual(self.tool("check", ref=rule)["backlinks"],
                                 [{"ref": root, "line": 4, "target": rule}])
            with self.subTest(fence=fence, op="whole"):
                result = self.read(root, linked_chars=1000)
                self.assertEqual([r["ref"] for r in result["linked"]], [rule])
            with self.subTest(fence=fence, op="line"):
                self.assertFalse(self.read(root + "#L2", linked_chars=1000)["linked"])
            with self.subTest(fence=fence, op="cursor"):
                start = self.read(root, max_chars=text.index(sample), linked_chars=1000)
                part = self.read(root, max_chars=len(sample), cursor=start["next_cursor"])
                self.assertEqual(part["text"], sample)
                self.assertFalse(part["linked"])

    def test_full_extent_of_text_citations_must_exist_after_shrinking(self):
        for n in [1, 3, 7]:
            body = "\n".join(str(i) for i in range(n)) + "\n"
            (self.root / "a.txt").write_text(body)
            items = [(self.note(body), ""), (self.note(body, kind="source"), "")]
            for transcript in (False, True):
                opts = {"search_text": body} if transcript else {}
                ref = self.tool("create", attachment_path="a.txt", **opts)["ref"]
                items.append((ref, "search_text=" if transcript else ""))
            for ref, prefix in items:
                with self.subTest(size=n, ref=ref, prefix=prefix):
                    refs = [f"{ref}#{prefix}{part}" for part in (f"L{n}", f"L1-L{n+1}", f"L{n+1}", "L0")]
                    root = self.note("\n".join(f"[[{link}]]" for link in refs))
                    bad = self.tool("check", ref=root)["broken_links"]
                    self.assertEqual([r["target"] for r in bad], refs[1:])
                    self.assertEqual([r["reason"] for r in bad], ["out_of_range", "out_of_range", "invalid_locator"])
                    results = self.read(root, linked_chars=100)["linked"]
                    self.assertEqual([r.get("text") for r in results], [str(n-1), None, None, None])
                    self.assertTrue(all("error" in r for r in results[1:]))
            page = items[0][0]
            root = self.note(f"[[{page}#L1-L{n}]]")
            self.assertFalse(self.tool("check", ref=root)["broken_links"])
            self.tool("edit", ref=page, before=body, after="")
            self.assertEqual(self.tool("check", ref=root)["broken_links"][0]["reason"], "out_of_range")

    def test_backlink_lookup_matches_full_graph_and_skips_binaries(self):
        from plugin.store import Project
        import hashlib

        (self.root / "large.zip").write_bytes(bytes(4 * 1024 * 1024))
        dest = self.tool("create", attachment_path="large.zip")["ref"]
        pages = [self.note("\n" * i + f"用途 {i} [[{dest}|批注]] [[{dest}]]", title=f"页面 {i}")
                 for i in range(1, 7)]
        self.tool("edit", ref=pages[-1], field="title", before="页面 6", after="修订")
        self.tool("delete", ref=pages[0])
        full = self.tool("check", ref=dest)["backlinks"]
        original = Project.body

        def only_text(project, row):
            self.assertFalse(row["media_type"])
            return original(project, row)

        with patch.object(Project, "body", only_text), patch.object(hashlib, "file_digest", side_effect=AssertionError):
            report = self.tool("check", ref=dest, backlinks_only=True)
        self.assertEqual(set(report), {"backlinks"})
        fast = report["backlinks"]
        self.assertEqual(len(fast), 10)
        self.assertEqual([{k: x[k] for k in ("ref", "line", "target")} for x in fast], full)
        self.assertEqual(fast[-1]["title"], "修订")
        for edge in fast:
            self.assertEqual(self.read(edge["match_ref"])["text"], edge["snippet"])

    def test_bounded_hits_preserve_paging_original_offsets_and_citations(self):
        rng = random.Random(180)
        for size in (1, 4, 8, 20, 900):
            lines = ["序言", "", *["🍀" * rng.randrange(80) + "Straße" * 8 + "字" * rng.randrange(80)
                                  for _ in range(3)], "尾行"]
            ref = self.note("\r\n".join(lines))
            args = dict(ref=ref, format="grouped", queries=["STRASSE", "STRASSE"], context_lines=2, limit=1)
            full = self.tool("search", **{**args, "limit": 10})["groups"][0]["hits"]
            page = self.tool("search", **args, snippet_chars=size)
            for i, original in enumerate(full):
                a, b = page["groups"]
                self.assertEqual(a, b)
                hit, = a["hits"]
                self.assertEqual(hit["match_ref"], original["match_ref"])
                for field in ("snippet", "context"):
                    self.assertLessEqual(len(hit[field]), size)
                    self.assertIn(hit[field], original[field])
                    self.assertIn("Straße" if size >= 6 else "S", hit[field])
                start = hit["snippet_offset"]
                self.assertEqual(hit["snippet"], self.read(hit["match_ref"])["text"][start:start+size])
                self.assertEqual(hit["columns"], [x for x in original["columns"] if start < x <= start + size])
                if page["has_more"]:
                    page = self.tool("search", **args, snippet_chars=size, cursor=page["next_cursor"])
            self.assertFalse(page["has_more"])
        for bad in [dict(snippet_chars=0, format="grouped"), dict(snippet_chars=25)]:
            self.assertTrue(call_tool(self.root, "wiki_search", {"query": "x", **bad})["isError"])

    def test_scoped_search_matches_unscoped_filtering_and_skips_other_metadata(self):
        from plugin.store import Project
        rng = random.Random(903)
        refs = [self.note(("匹配\n" * rng.randrange(1, 4)) + str(i), title="手册 " + str(i)) for i in range(15)]
        (self.root / "a.txt").write_text("匹配")
        refs.append(self.tool("create", attachment_path="a.txt")["ref"])
        for query in ["匹配", "手册", "没有"]:
            hits = self.tool("search", query=query, format="grouped", limit=100)["groups"][0]["hits"]
            for ref in refs + ["objects/missing"]:
                visited = []
                original = Project.search_rows

                def observe(db, key, **kwargs):
                    for row in original(db, key, **kwargs):
                        visited.append(row["id"])
                        yield row

                with patch.object(Project, "search_rows", staticmethod(observe)):
                    page = self.tool("search", ref=ref, query=query, format="grouped")
                self.assertTrue(all(ref.endswith("/" + key) for key in visited))
                self.assertEqual(page["groups"][0]["hits"], [x for x in hits if x["ref"] == ref])
