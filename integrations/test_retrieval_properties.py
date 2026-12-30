"""Selections, grouped search and attachment status at the public tool boundary."""
import base64
import json
import os
from pathlib import Path
import random
import shutil
import tempfile
import unittest
from unittest.mock import patch

from integrations.bridge import run_request
from integrations.mcp_server import call_tool, TOOLS

PDF = Path(__file__).resolve().parent / "fixtures/pages.pdf"


class RetrievalProperties(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, WIKI_NOTES_STORE=str(self.root), WIKI_NOTES_PROJECT="lab"))

    def tool(self, name, **kwargs):
        reply = call_tool(self.root, "wiki_" + name, kwargs)
        self.assertFalse(reply["isError"], reply)
        return reply["structuredContent"]

    def read(self, ref, **kwargs):
        row, = self.tool("read", ref=ref, **kwargs)["items"]
        return row

    def chunks(self, ref, expected, size, **options):
        row = self.read(ref, max_chars=size, **options)
        parts = []
        while True:
            self.assertLessEqual(len(row["text"]), size)
            parts.append(row["text"])
            self.assertEqual(row["has_more"], row["next_cursor"] is not None)
            if not row["has_more"]:
                break
            self.assertTrue(row["text"])
            row = self.read(ref, cursor=row["next_cursor"])
        self.assertEqual("".join(parts), expected)

    def test_short_titles_do_not_reappear_in_mcp_content_or_receipts(self):
        for n in (64, 901, 20000):
            text = "needle " + "🍎" * n
            ref = self.tool("create", kind="source", text=text)["ref"]
            for op, opts in (("read", dict(ref=ref, format="report", max_chars=10)),
                             ("search", dict(ref=ref, query="needle", format="passages", snippet_chars=10)),
                             ("list", dict(format="report"))):
                reply = call_tool(self.root, "wiki_" + op, dict(max_title_chars=8, **opts))
                self.assertFalse(reply["isError"])
                encoded = json.dumps(reply, ensure_ascii=False)
                self.assertIn("needle …", encoded)
                self.assertNotIn("🍎" * 12, encoded)
            self.assertEqual(self.read(ref, max_chars=1)["title"], text)

    def test_character_windows_reassemble_exact_unicode_crlf_and_long_lines(self):
        rng = random.Random(101)
        for seed in range(10):
            eol = "\r\n" if seed % 2 else "\n"
            lines = ["".join(rng.choices("甲éß 😃", k=rng.randint(1, 18))) for _ in range(5)]
            body = eol.join(lines) + eol
            (self.root/"paper.md").write_bytes(body.encode())
            for source in (dict(text=body), dict(kind="source", text=body), dict(attachment_path="paper.md")):
                ref = self.tool("create", **source)["ref"]
                self.chunks(ref, body, seed+1)
                self.chunks(ref, "\n".join(lines[1:4]), seed+1, start_line=3, end_line=3, context_lines=1)
                self.chunks(ref+"#L1-L3", "\n".join(lines[:3]), seed+1)
                self.assertEqual(self.read(ref, start_line=2, end_line=4)["line_range"], [2, 4])
                row = self.read(ref, max_chars=1)
                self.tool("edit", ref=ref, field="description", before="", after="v2")
                stale = call_tool(self.root, "wiki_read", {"ref": ref, "cursor": row["next_cursor"]})
                self.assertTrue(stale["isError"])

    def test_reported_line_bounds_cover_empty_lines_and_split_crlf(self):
        for eol in ("\r\n", "\r", "\n"):
            ref = self.tool("create", text="a" + eol + eol + "b")["ref"]
            self.assertEqual(self.read(ref, start_line=1, end_line=2)["line_range"], [1, 2])
            self.assertIsNone(self.read(ref, start_line=4)["line_range"])
            row = self.read(ref, max_chars=1)
            positions = []
            while True:
                positions.append(row["line_range"][0])
                if not row["has_more"]:
                    break
                row = self.read(ref, cursor=row["next_cursor"])
            self.assertEqual(positions, [1] + [1]*len(eol) + [2]*len(eol) + [3])
            self.assertTrue(call_tool(self.root, "wiki_read", {"ref": ref, "part": {}})["isError"])

    def test_sections_skip_fences_include_children_and_bound_paragraphs(self):
        lines = ["# Guide", "~~~", "## 原始材料档案", "~~~", "## 原始材料档案", "一", "二", "", "三",
                 "### Detail", "四", "## Next", "五"]
        refs = [self.tool("create", kind=kind, text="\n".join(lines))["ref"] for kind in ("page", "source")]
        for ref in refs:
            self.chunks(ref, "\n".join(lines[4:11]), 4, section="原始材料档案")
            self.assertEqual(self.read(ref, section="原始材料档案", paragraph=1)["text"], "一\n二")
            self.assertEqual(self.read(ref, section="原始材料档案", start_line=9)["line_range"], [9, 11])
            for invalid in ({"start_line": 0}, {"max_chars": False}, {"section": "absent"},
                            {"start_line": 3, "end_line": 2}, {"context_lines": -1},
                            {"cursor": "bad"}, {"physical_page": 1}):
                self.assertTrue(call_tool(self.root, "wiki_read", {"ref": ref, **invalid})["isError"])
        one, err, two = self.tool("read", refs=[refs[0], "objects/missing", refs[1]], max_chars=3)["items"]
        self.assertEqual(one["text"], two["text"])
        self.assertIn("error", err)
        self.assertTrue(call_tool(self.root, "wiki_read", {"ref": refs[1], "cursor": one["next_cursor"]})["isError"])

    def test_group_limits_and_independent_continuations_cover_every_matching_line_once(self):
        terms = ["STRASSE", "药", "absent", "aaa", "STRASSE"]
        for kind in ("page", "source"):
            ref = self.tool("create", title="manual", kind=kind,
                            text="Straße Straße\n药\naaaa\nstraße\n药 药\n药\n药\n药")["ref"]
            args = dict(format="grouped", kind=kind, context_lines=1)
            expected = self.tool("search", queries=terms, **args)
            groups = expected["groups"]
            self.assertEqual([g["query"] for g in groups], terms)
            self.assertEqual([len(g["hits"]) for g in groups], [2, 5, 0, 1, 2])
            first = groups[0]["hits"][0]
            self.assertEqual(first["columns"], [1, 8])
            self.assertEqual(first["context"], "Straße Straße\n药")
            self.assertEqual(groups[3]["hits"][0]["columns"], [1, 2])
            for size in (1, 2, 4, 9):
                page = self.tool("search", queries=terms, limit=size, **args)
                for partial, full in zip(page["groups"], groups):
                    hits = partial["hits"][:]
                    self.assertEqual(hits, full["hits"][:size])
                    while partial["has_more"]:
                        partial, = self.tool("search", query=partial["query"], cursor=partial["next_cursor"],
                                             limit=size, **args)["groups"]
                        hits.extend(partial["hits"])
                    self.assertEqual(hits, full["hits"])
                seen = [[] for _ in terms]
                while True:
                    for acc, group in zip(seen, page["groups"]):
                        acc.extend(group["hits"])
                    if not page["has_more"]:
                        break
                    page = self.tool("search", queries=terms, limit=size, cursor=page["next_cursor"], **args)
                self.assertEqual(seen, [g["hits"] for g in groups])
            for group in groups:
                for hit in group["hits"]:
                    self.assertEqual(hit["ref"], ref)
                    self.assertEqual(self.read(hit["match_ref"])["text"], hit["snippet"])

    def test_multiline_matches_are_citable_across_source_page_and_attachment(self):
        for eol in ("\n", "\r\n"):
            text = eol.join(["top", "first", "last", "first", "last", "end"])
            (self.root/"sample.txt").write_bytes(text.encode())
            for args in (dict(kind="source", text=text), dict(text=text), dict(attachment_path="sample.txt")):
                ref = self.tool("create", **args)["ref"]
                for query in ("first\nlast", "first\r\nlast"):
                    hits = self.tool("search", ref=ref, query=query, format="grouped")["groups"][0]["hits"]
                    self.assertEqual([h["line_range"] for h in hits], [[2, 3], [4, 5]])
                    for hit in hits:
                        self.assertEqual(self.read(hit["match_ref"])["text"], "first\nlast")
                    self.assertEqual(self.tool("search", ref=ref, query=query, format="refs")["items"], [ref])

    def test_filters_rank_metadata_and_read_after_write_consistency(self):
        citation = self.tool("create", title="citation", text="2410.16682")
        paper = self.tool("create", kind="source", title="Study", arxiv="2410.16682",
                          text="## Evidence\nterm\nterm\n## End\nterm")
        opts = dict(format="grouped", query="2410.16682")
        best = self.tool("search", **opts, limit=1)
        self.assertEqual(best["groups"][0]["hits"][0]["ref"], paper["ref"])
        self.assertEqual(best["index_status"], "current")
        for filters in ({"arxiv": "arXiv:2410.16682"}, {"title": "STUDY"}, {"kind": "source"},
                        {"updated_after": paper["updated"], "updated_before": paper["updated"]}):
            self.assertEqual(self.tool("search", format="refs", **filters)["items"], [paper["ref"]])
        for n in range(1, 6):
            result = self.tool("search", query="term", ref=paper["ref"], section="Evidence",
                               start_line=n, end_line=n, format="grouped")
            self.assertEqual([h["line_range"] for h in result["groups"][0]["hits"]],
                             [[n, n]] if n in (2, 3) else [])
        args = dict(query="2410.16682", format="report", limit=1)
        first = self.tool("search", **args)
        self.assertEqual(self.tool("search", cursor=first["next_cursor"], **args)["items"][0]["ref"], citation["ref"])
        self.tool("edit", ref=paper["ref"], before="## End", after="## Supplement")
        self.assertEqual(self.tool("search", query="Supplement", format="refs")["items"], [paper["ref"]])
        self.assertEqual(self.tool("search", query="## End")["items"], [])
        for params in ({**opts, "cursor": best["next_cursor"]}, {**args, "cursor": first["next_cursor"]}):
            self.assertTrue(call_tool(self.root, "wiki_search", params)["isError"])

    def test_pdf_failure_and_explicit_search_transcript_keep_one_original(self):
        for n in (1, 3):
            ref = self.tool("create", attachment_path=str(PDF))["ref"]
            with patch.dict(os.environ, PATH=""):
                failed = call_tool(self.root, "wiki_read", {"ref": ref, "physical_page": n})
                self.assertTrue(failed["isError"])
                self.assertEqual(failed["structuredContent"]["items"][0]["extraction_status"], "failed")
                self.assertNotIn("_meta", failed)
                report = self.tool("search", query="no match", format="grouped", ref=ref)
                self.assertEqual(report["warnings"][0]["extraction_status"], "failed")
                self.assertEqual(report["index_status"], "partial")
                self.tool("delete", ref=ref)
                source = self.tool("create", attachment_path=str(PDF), search_text="title\n"+("derived\n"*n))
                report = self.tool("search", query="derived", format="grouped")
                hits = report["groups"][0]["hits"]
                self.assertEqual(len(hits), n)
                self.assertEqual(self.read(hits[-1]["match_ref"])["text"], "derived")
                self.assertEqual(self.tool("list", structured=True)["items"][1]["ref"], source["ref"])
                row = run_request(self.root, dict(op="read", ref=source["ref"]))
                self.assertEqual(base64.b64decode(row["data"]), PDF.read_bytes())
                self.tool("delete", ref=source["ref"])
                self.assertFalse(self.tool("search", query="derived")["items"])

    @unittest.skipUnless(shutil.which("pdftotext"), "Requires Poppler or Xpdf")
    def test_pdf_physical_filters_and_cursors_never_treat_page_numbers_as_lines(self):
        source = self.tool("create", attachment_path=str(PDF))
        self.assertEqual(source["extraction_status"], "pending")
        for n in (1, 3, 14):
            args = dict(ref=source["ref"], physical_page=n)
            result = self.tool("search", query="PROBE", format="grouped", **args)
            hit, = result["groups"][0]["hits"]
            self.assertEqual(hit["physical_page"], n)
            self.assertEqual(hit["match_ref"], source["ref"]+f"#page={n}")
            row = run_request(self.root, dict(op="read", delivery="text", **args, max_chars=5))
            self.assertEqual(row["physical_page"], n)
            self.assertEqual(row["extraction_status"], "ready")
            self.assertNotIn("line_range", row)
            following = run_request(self.root, dict(op="read", delivery="text", ref=source["ref"],
                                                    cursor=row["next_cursor"], max_chars=100))
            self.assertEqual(row["text"]+following["text"], hit["snippet"])
            self.assertNotIn("page_png", following)
            self.assertTrue(call_tool(self.root, "wiki_read", {**args, "start_line": 1})["isError"])

    def test_links_duplicates_and_structured_paging_follow_the_current_collection(self):
        page = self.tool("create", text="identical")
        source = self.tool("create", kind="source", text="identical")
        self.tool("edit", ref="INDEX.md", before="", after=(
            "[["+source["source_path"][:-3]+"#L1|proof]] [[objects/missing]] [[wiki://peer/INDEX.md]]"))
        for size in (1, 3, 25):
            result = self.tool("list", limit=size)
            self.assertEqual(set(result), {"items", "has_more", "next_cursor"})
            self.assertEqual(self.tool("list", structured=True, limit=size), result)
        self.assertEqual(set(self.tool("list")), {"items", "has_more", "next_cursor"})
        report = self.tool("check")
        self.assertEqual(report["orphans"], [page["ref"]])
        self.assertEqual(report["duplicates"], [[page["ref"], source["ref"]]])
        self.assertEqual(len(report["external_links"]), 1)
        self.assertEqual(len(report["broken_links"]), 1)
        self.assertEqual(self.tool("check", ref=source["ref"])["backlinks"][0]["line"], 1)
        self.tool("delete", ref=source["ref"])
        self.assertEqual(len(self.tool("check")["broken_links"]), 2)
        self.assertFalse(self.tool("check")["duplicates"])
        for key in ("physical_page", "max_chars", "start_line", "end_line", "section", "cursor"):
            self.assertIn(key, TOOLS["wiki_read"]["inputSchema"]["properties"])
