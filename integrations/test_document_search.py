"""Cross-session properties of Unicode recovery, citations and derived PDF text."""
from importlib.util import find_spec
from contextlib import closing
import base64
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from integrations.bridge import run_request
from integrations.mcp_server import call_tool
from plugin.pdf_unicode import glyph_map, recover

FIXTURES = Path(__file__).with_name("fixtures").resolve()
ZH = "退款重试必须复用同一个幂等键"


class AttachmentSearch(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, WIKI_NOTES_STORE=str(self.root), WIKI_NOTES_PROJECT="lab"))

    def call(self, op, **kw):
        return run_request(self.root, {"op": op, **kw})

    def add(self, name, **kw):
        return self.call("create", attachment_path=str(FIXTURES/name), **kw)["ref"]

    def test_repeated_and_overlapping_queries_preserve_literal_line_citations(self):
        for i, name in enumerate(("a.MD", "b.csv", "c.py", "d.json")):
            body = ("\r\n"*i + "Straße，中文缓存\n中文缓存\n").encode("utf-16" if i % 2 else "utf-8")
            (self.root/name).write_bytes(body)
            ref = self.add(self.root/name, project=name, title="BF16")
            (self.root/name).unlink()
            args = dict(project=name, queries=["STRASSE", "缓存", "BF16", "缓存", "no-match"])
            hit, = self.call("search", **args)
            self.assertEqual(hit["matched_queries"], ["STRASSE", "缓存", "BF16"])
            self.assertEqual(hit["match_ref"], ref+f"#L{i+1}")
            self.assertEqual(self.call("read", ref=hit["match_ref"], delivery="images"), "Straße，中文缓存")
            self.assertEqual(self.call("search", **args, format="refs"), [ref])
            self.assertEqual(self.call("search", query="缓存", project=name, attachments="metadata"), [])
            self.assertEqual(self.call("search", query="缓存"), [])
            self.call("delete", ref=ref)
            self.assertEqual(self.call("search", **args), [])

    @unittest.skipUnless(find_spec("pymupdf"), "Optional Unicode recovery requires PyMuPDF")
    def test_existing_cmap_and_embedded_font_recover_exact_text_for_any_cited_page(self):
        path = FIXTURES/"cjk.pdf"
        full, method = recover(path, None, "\f".join(f"Project {i:02} - 2026.12.18" for i in range(1, 11)))
        self.assertEqual(method, "CMap")
        self.assertEqual(full.count(ZH), 10)
        for n in range(1, 11):
            page, _ = recover(path, n, f"Project {n:02} - 2026.12.18")
            self.assertEqual(page, full.split("\f")[n-1])
        # This small fixture embeds a subset of Noto Sans CJK SC with no ToUnicode.
        broken = FIXTURES/"missing-tounicode.pdf"
        for n in (None, 1):
            text, method = recover(broken, n, "Project 01 - 2026.12.18\n鴙堐")
            self.assertEqual(method, "embedded font")
            self.assertEqual(text.splitlines(), ["Project 01 - 2026.12.18", ZH])

    def test_conflicting_characters_are_not_guessed(self):
        class Font:
            def valid_codepoints(self):
                return map(ord, "幂彤⽤用键")
            def has_glyph(self, cp):
                return {"幂": 1, "彤": 1, "⽤": 2, "用": 2, "键": 3}[chr(cp)]
        self.assertEqual(glyph_map(Font()), {2: "用", 3: "键"})

    @unittest.skipUnless(find_spec("pymupdf"), "Optional Unicode recovery requires PyMuPDF")
    def test_unmapped_cid_12_does_not_shift_subsequent_page_citations(self):
        import pymupdf
        path = self.root / "mixed.pdf"
        with pymupdf.open() as doc:
            for name in ("missing-tounicode.pdf", "pages.pdf", "missing-tounicode.pdf"):
                with pymupdf.open(FIXTURES / name) as source:
                    doc.insert_pdf(source)
            doc.save(path)
        ref = self.add(path)
        # Xpdf 4.00 emits this glyph as U+000C, also its page separator.
        bad = "Header\n\x14\f\x16"
        raw = "\f".join([bad] + [""] * 14 + [bad])
        with patch("plugin.document_search.extract_pdf", return_value=(raw, None)):
            hit, = self.call("search", query=ZH, format="details")
            self.assertEqual(hit["pages"], [1, 16])
            for n in range(1, 15):
                hits = self.call("search", query=f"WIKI-PROBE-PAGE-{n:02}")
                self.assertEqual([h["match_ref"] for h in hits], [] if n == 2 else [ref+f"#page={n+1}"])

    def test_silent_corruption_without_recovery_reports_affected_file(self):
        ref = self.add("missing-tounicode.pdf")
        for char in ("\x14", "\ufffd", "\x01"):
            with patch("plugin.document_search.extract_pdf", return_value=("Header\n" + char, None)), \
                    patch.dict("sys.modules", pymupdf=None):
                report = self.call("search", query=ZH, format="report", attachments="refresh")
                self.assertEqual(report["items"], [])
                warning, = report["warnings"]
                self.assertEqual(warning["ref"], ref)
                self.assertIn("PyMuPDF", " ".join(warning["warnings"]))

    @unittest.skipUnless(find_spec("pymupdf") and shutil.which("pdftotext"), "PDF and recovery tools required")
    def test_mcp_search_then_read_returns_the_same_recovered_evidence(self):
        for filename, expected in [("cjk.pdf", list(range(1, 11))), ("missing-tounicode.pdf", [1])]:
            ref = self.add(filename, project=filename)
            result = call_tool(self.root, "wiki_search", {"project": filename, "query": "幂等键", "format": "details"})
            hit, = json.loads(result["content"][0]["text"])
            self.assertEqual(hit["pages"], expected)
            self.assertIn(ZH, hit["snippet"])
            self.assertEqual(hit["match_ref"], ref+"#page=1")
            read = call_tool(self.root, "wiki_read", {"ref": hit["match_ref"]}, image_only=True)
            self.assertIn(ZH, read["content"][1]["text"])
            self.assertEqual((FIXTURES/filename).read_bytes(), base64.b64decode(self.call("read", ref=ref)["data"]))

    def test_cache_is_lazy_resumable_and_never_a_note_or_a_read(self):
        ref = self.add("pages.pdf")
        before = self.call("list", format="details")
        db = self.enterContext(closing(sqlite3.connect(next(self.root.glob("notes/*/*.sqlite3")))))
        version = db.execute("SELECT version FROM state").fetchone()
        args = dict(queries=["aBc", "abc", "图"], kind="source", session="test")
        with patch("plugin.document_search.extract_pdf", return_value=("ABC\f\f图 ABC", None)) as extract:
            self.call("search", kind="source")
            self.call("search", **args, attachments="metadata")
            self.call("search", **args, media_type="image/*")
            extract.assert_not_called()
            hit, = self.call("search", **args, format="details")
            self.assertEqual(hit["pages"], [1, 3])
            self.assertEqual(hit["matched_queries"], args["queries"])
            self.assertEqual(self.call("search", query="图")[0]["match_ref"], ref+"#page=3")
            self.assertEqual(self.call("list", format="details"), before)
            self.assertEqual(db.execute("SELECT version FROM state").fetchone(), version)
            self.call("edit", ref=ref, field="title", before="pages.pdf", after="revised")
            self.assertEqual(self.call("context", session="test")["changes"], [])
            self.assertEqual(self.call("search", **args)[0]["title"], "revised")
            extract.assert_called_once()
            extract.return_value = ("repaired", None)
            self.assertEqual(self.call("search", **args, attachments="refresh"), [])
            self.assertEqual(self.call("search", query="repaired", format="refs"), [ref])
            self.assertEqual(extract.call_count, 2)
            extract.return_value = ("replaced", None)
            next(self.root.glob("notes/*/attachments/*")).write_bytes(b"changed")
            self.assertEqual(self.call("search", query="repaired"), [])
            self.assertEqual(extract.call_count, 3)
            self.call("delete", ref=ref)
            self.assertEqual(self.call("search", query="replaced"), [])
            self.assertEqual(db.execute("SELECT count(*) FROM pdf_text").fetchone(), (0,))

    def test_failed_or_partial_extraction_preserves_metadata_and_reports_misses(self):
        ref = self.add("pages.pdf")
        with patch("plugin.document_search.extract_pdf", side_effect=ValueError("No PDF text")):
            report = self.call("search", query="absent", format="report")
            self.assertEqual(report["items"], [])
            self.assertEqual(report["warnings"][0]["ref"], ref)
            self.assertEqual(self.call("search", query="pages.pdf", format="refs"), [ref])
        with patch("plugin.document_search.extract_pdf", return_value=("header", "verify")):
            row, = self.call("search", query="header", attachments="refresh")
            self.assertIn("verify", row["warnings"][0])
            self.assertEqual(self.call("search", query="header"), [row])

    def test_delete_during_extraction_discards_the_result(self):
        ref = self.add("pages.pdf")
        def extract(path):
            self.call("delete", ref=ref)
            return "stale", None
        with patch("plugin.document_search.extract_pdf", side_effect=extract):
            self.assertEqual(self.call("search", query="stale"), [])
        with closing(sqlite3.connect(next(self.root.glob("notes/*/*.sqlite3")))) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM pdf_text").fetchone(), (0,))
