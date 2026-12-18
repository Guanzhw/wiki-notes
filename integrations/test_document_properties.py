"""Attachment content and host delivery properties, including legacy untyped uploads."""
import base64
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from integrations.bridge import run_request
from integrations.mcp_server import call_tool

PDF = Path(__file__).with_name("fixtures") / "pages.pdf"
POPPLER = shutil.which("pdftotext") and shutil.which("pdftoppm")


class DocumentProperties(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(temp)
        self.enterContext(patch.dict(os.environ, WIKI_NOTES_STORE=temp, WIKI_NOTES_PROJECT="test"))

    def create(self, filename, data, mime=None):
        asset = {"filename": filename, "base64": base64.b64encode(data).decode()}
        if mime:
            asset["media_type"] = mime
        request = {"op": "create", "attachment": asset, "project": "shared"}
        return run_request(self.root, request)["ref"]

    def read(self, **kw):
        return call_tool(self.root, "wiki_read", kw, image_only=True)

    def original(self, ref):
        row = run_request(self.root, {"op": "read", "ref": ref})
        return base64.b64decode(row["data"])

    def test_attachment_text_and_line_ranges_match_the_decoded_original(self):
        lines = ["第一行", "", '{"ref":"invented","text":"é"}', "x = 3", "🪶"]
        text = "\r\n".join(lines)
        for name, mime, encoding in [
            ("notes.MD", None, "utf-8-sig"), ("report.csv", "text/csv", "utf-16"),
            ("plain.txt", "text/plain", "utf-8"), ("code.rs", None, "utf-8"),
            ("no-extension", "application/json", "utf-8"), ("config.yaml", None, "utf-8"),
            ("schema", "application/schema+json", "utf-8"),
            ("data", "text/plain; charset=utf-16le", "utf-16le"),
        ]:
            with self.subTest(name=name):
                data = text.encode(encoding)
                ref = self.create(name, data, mime)
                self.assertEqual(self.read(ref=ref)["content"], [{"type": "text", "text": text}])
                for first in range(1, len(lines)+1):
                    end = min(len(lines), first+1)
                    reply = self.read(ref=f"{ref}#L{first}-L{end}")
                    self.assertEqual(reply["content"][0]["text"], "\n".join(lines[first-1:end]))
                self.assertEqual(self.original(ref), data)

    def test_unreadable_documents_never_acknowledge_a_read_or_hide_valid_neighbors(self):
        good = self.create("ok.md", b"first\nsecond")
        bad = self.create("bad.txt", b"\xff")
        doc = self.create("report.pdf", PDF.read_bytes())
        with patch.dict(os.environ, PATH=""):
            reply = self.read(refs=[bad, good+"#L2", doc+"#page=3", good])
        self.assertFalse(reply["isError"])
        rows = [json.loads(block["text"]) for block in reply["content"]]
        self.assertIn("decode", rows[0]["error"])
        self.assertEqual(rows[1]["text"], "second")
        self.assertIn("Poppler", rows[2]["error"])
        self.assertEqual(rows[3]["text"], "first\nsecond")
        self.assertEqual([r["ref"] for r in reply["_meta"]["wiki-notes"]], [good, good])

    def test_path_only_pdftotext_reads_the_stored_original_once(self):
        # Xpdf 4.00 accepts '-' for stdout but rejects it as the PDF input.
        for page in (None, 1, 14):
            with self.subTest(page=page), patch.dict(os.environ, WIKI_NOTES_STORE=str(self.root / f"文档 {page}")):
                ref = self.create("已归档 论文.pdf", PDF.read_bytes())
                original, = (self.root / f"文档 {page}").glob("notes/*/attachments/*.bin")
                suffix = f"#page={page}" if page else ""
                with patch("plugin.documents.shutil.which", return_value=None), patch("plugin.documents.subprocess.run") as run:
                    run.return_value = subprocess.CompletedProcess([], 0, b"paper text", b"")
                    row = run_request(self.root, dict(op="read", ref=ref+suffix, delivery="text"))
                self.assertEqual(row["text"], "paper text")
                run.assert_called_once()
                args, kwargs = run.call_args
                cmd, = args
                pages = ["-f", str(page), "-l", str(page)] if page else []
                self.assertEqual(cmd[:-2], ["pdftotext", *pages, "-layout", "-enc", "UTF-8"])
                self.assertEqual(cmd[-1], "-")
                self.assertNotIn("input", kwargs)
                self.assertTrue((Path(kwargs["cwd"]) / cmd[-2]).samefile(original))

    def test_mapping_warnings_preserve_partial_text_and_the_cited_image(self):
        ref = self.create("中文.pdf", PDF.read_bytes())
        for errors, fonts, warn in (
            (b"Syntax Error: Unknown character collection 'Adobe-GB1'", b"", True),
            (b"Syntax Error: Unknown CMap 'UniGB-UTF16-H'", b"", True),
            (b"", b"Noto Sans CID Type 0C (OT) Identity-H yes no no 7 0", True),
            (b"", b"Noto Sans CID TrueType Identity-V yes yes no 7 0", True),
            (b"", b"Noto Sans CID Type 0C (OT) yes no no X 7 0", True),
            (b"", b"Noto Sans CID TrueType Identity-H yes no yes 7 0", False),
            (b"", b"Heiti CID Type 0 UniGB-UTF16-H no no no 7 0", False),
            (b"Fontconfig error: No writable cache directories", b"Helvetica Type 1 WinAnsi no no no 5 0", False),
            (b"", None, False),
        ):
            for page in (None, 3):
                def run(cmd, **kwargs):
                    flags = ["-f", "3", "-l", "3"] if page else []
                    self.assertEqual(cmd[1:1+len(flags)], flags)
                    if cmd[0] == "pdffonts" and fonts is None:
                        raise FileNotFoundError
                    output = {"pdftotext": b"Header 42", "pdffonts": fonts, "pdftoppm": b"page"}[cmd[0]]
                    return subprocess.CompletedProcess(cmd, 0, output, errors if cmd[0] == "pdftotext" else b"")

                with self.subTest(page=page, errors=errors, fonts=fonts), patch(
                    "plugin.documents.shutil.which", return_value="pdffonts"
                ), patch("plugin.documents.subprocess.run", side_effect=run):
                    reply = self.read(ref=ref+("#page=3" if page else ""))
                    meta, text, *images = reply["content"]
                    self.assertFalse(reply["isError"])
                    self.assertEqual(text["text"], "Header 42")
                    self.assertEqual("warnings" in json.loads(meta["text"]), warn)
                    if warn:
                        self.assertIn("#page=N", meta["text"])
                    self.assertEqual([base64.b64decode(i["data"]) for i in images], [b"page"] if page else [])

    @unittest.skipUnless(POPPLER, "Poppler is required to read real PDF pages")
    def test_physical_pages_are_isolated_and_preserve_originals(self):
        data = PDF.read_bytes()
        ref = self.create("表格.PDF", data)
        original_files = set(self.root.rglob("*"))
        full = self.read(ref=ref)
        self.assertEqual([b["type"] for b in full["content"]], ["text", "text"])
        self.assertEqual(full["content"][1]["text"].split(),
                         [f"WIKI-PROBE-PAGE-{n:02d}" for n in range(1, 15) if n != 2])
        for n in (14, 2, 1, 7):
            with self.subTest(page=n):
                part = {"page": n}
                reply = self.read(ref=ref+f"#page={n}")
                self.assertEqual(reply, call_tool(self.root, "wiki_read", {"ref": ref, "part": part}))
                meta, *body, image = reply["content"]
                self.assertEqual(json.loads(meta["text"])["part"], part)
                self.assertEqual([b["text"] for b in body], [] if n == 2 else [f"WIKI-PROBE-PAGE-{n:02d}"])
                self.assertEqual(image["mimeType"], "image/png")
                expected = subprocess.check_output(
                    ["pdftoppm", "-png", "-scale-to", "1800", "-f", str(n), "-singlefile", str(PDF)],
                    stderr=subprocess.PIPE)
                self.assertEqual(base64.b64decode(image["data"]), expected)
                self.assertEqual(reply["_meta"]["wiki-notes"][0]["ref"], ref)
        for invalid in (ref+"#page=0", ref+"#page=15"):
            reply = self.read(ref=invalid)
            self.assertTrue(reply["isError"])
            self.assertNotIn("_meta", reply)
        self.assertEqual(self.original(ref), data)
        self.assertEqual(set(self.root.rglob("*")), original_files)

    @unittest.skipUnless(POPPLER, "Poppler is required to read real PDF pages")
    def test_only_successfully_delivered_documents_trigger_change_notifications(self):
        ref = self.create("source.pdf", PDF.read_bytes())
        failed_ref = self.create("unread.pdf", PDF.read_bytes())
        for mode in ("text", "images", "host-files"):
            failed, row = run_request(self.root, dict(op="read", session=mode, delivery=mode,
                                                      refs=[failed_ref+"#page=15", ref+"#page=14"]))
            self.assertIn("error", failed)
            self.assertEqual(row["text"], "WIKI-PROBE-PAGE-14")
            self.assertEqual("page_png" in row, mode != "text")
            self.assertNotIn("data", row)
        for item in (ref, failed_ref):
            run_request(self.root, dict(op="edit", ref=item, field="description", before="", after="updated"))
        for mode in ("text", "images", "host-files"):
            changes = run_request(self.root, dict(op="context", session=mode, project="shared"))["changes"]
            self.assertEqual([change["ref"] for change in changes], [ref])

    @unittest.skipUnless(POPPLER, "Poppler is required for partial PDF reads")
    def test_one_missing_utility_keeps_the_other_result_and_reports_the_gap(self):
        ref = self.create("input", PDF.read_bytes(), "application/pdf")
        run = subprocess.run
        for missing, kind in (("pdftoppm", "text"), ("pdftotext", "image")):
            def available(cmd, **kwargs):
                if cmd[0] == missing:
                    raise FileNotFoundError
                return run(cmd, **kwargs)
            with patch("plugin.documents.subprocess.run", side_effect=available):
                reply = self.read(ref=ref+"#page=14")
            meta, body = reply["content"]
            self.assertIn(missing, json.loads(meta["text"])["warnings"][0])
            self.assertEqual(body["type"], kind)
