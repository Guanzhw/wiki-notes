"""Cross-host handoff through registered JS extensions, the Codex hook, and MCP stdio."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest


HERE = Path(__file__).resolve().parent
FIRST = "交接实测：工作台的振动告警阈值为 48 Hz。"
SECOND = "复核完成：给同一工作台贴上的标记是青铜叶。"
SOURCE_LINK = re.compile(r"\[\[source-archive/originals/[^]\n]+\]\]")


@unittest.skipUnless(shutil.which("node"), "Node is required for the OpenCode and Pi extensions")
class CrossHostHandoff(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.env = dict(os.environ, WIKI_NOTES_PYTHON=sys.executable,
                        WIKI_NOTES_STORE=str(self.root / "shared store"), WIKI_NOTES_PROJECT="")
        self.project = self.root / "工作台 A"
        self.other = self.root / "工作台 B"
        for project in (self.project, self.other):
            subprocess.run(["git", "init", "-q", str(project)], check=True)
        self.subdir = self.project / "one checkout subdirectory"
        self.subdir.mkdir()

    def run_json_lines(self, command, directory, *payloads):
        process = subprocess.run(command, input="\n".join(json.dumps(p) for p in payloads) + "\n",
                                 encoding="utf-8", env=self.env, cwd=directory, capture_output=True,
                                 timeout=30)
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertNotIn(str(self.root), process.stdout)
        return [json.loads(line) for line in process.stdout.splitlines()]

    def extension(self, directory, host, **params):
        return self.run_json_lines(["node", str(HERE / "interop_fixture.mjs")], directory,
                                   {"host": host, **params})[0]

    def codex_hook(self, directory, source):
        status, = self.run_json_lines(
            [sys.executable, "-X", "utf8", "-B", str(HERE / "codex" / "session_start.py"),
             "--project-dir", str(directory)], directory,
            {"hook_event_name": "SessionStart", "source": source, "session_id": "reader", "cwd": str(directory)})
        return status["hookSpecificOutput"]["additionalContext"]

    def mcp(self, directory, tool, **fields):
        def request(number, method, **params):
            return {"jsonrpc": "2.0", "id": number, "method": method, "params": params}

        reply = self.run_json_lines(
            [sys.executable, "-X", "utf8", "-B", str(HERE / "bridge.py"), "mcp", "--project-dir", str(directory)],
            directory, request(1, "initialize", protocolVersion="2025-11-25", capabilities={},
                               clientInfo={"name": "interop-check", "version": "1"}),
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            request(2, "tools/call", name=tool, arguments=fields))
        self.assertEqual(reply[0]["result"]["serverInfo"]["name"], "wiki-notes")
        self.assertFalse(reply[1]["result"]["isError"], reply[1])
        return reply[1]["result"]["content"][0]["text"]

    @unittest.skipUnless(shutil.which("pdftotext") and shutil.which("pdftoppm"), "Poppler required")
    def test_pdf_page_and_text_attachment_reach_both_adapters_in_order(self):
        csv = self.project / "data.csv"
        csv.write_text("header\nsecond,2", encoding="utf-8")
        def create(path):
            return json.loads(self.mcp(self.project, "wiki_create", attachment_path=str(path)))["ref"]

        pdf_ref = create(HERE / "fixtures" / "pages.pdf")
        csv_ref = create(csv)
        csv.unlink()
        for host in ("pi", "opencode"):
            result = self.extension(self.project, host, action="search", args={"query": "PROBE-PAGE-14"})
            hit, = json.loads(result[0]["text"] if host == "pi" else result)
            self.assertEqual(hit["match_ref"], pdf_ref+"#page=14")
            def read(**args):
                return self.extension(self.project, host, action="read", args=args)
            def check_page(meta, image):
                doc = json.loads(meta["text"])
                self.assertEqual(doc["text"], "WIKI-PROBE-PAGE-14")
                self.assertEqual(doc["part"], {"page": 14})
                self.assertNotIn("page_png", doc)
                if host == "pi":
                    self.assertEqual(image["type"], "image")
                    self.assertEqual(image["mimeType"], "image/png")
                    self.assertTrue(image["data"].startswith("iVBOR"))
                else:
                    self.assertEqual(image["type"], "file")
                    self.assertTrue(image["uri"].startswith("data:image/png;base64,iVBOR"))
            check_page(*read(ref=hit["match_ref"]))
            meta, img, text = read(refs=[pdf_ref+"#page=14", csv_ref+"#L2"])
            check_page(meta, img)
            self.assertEqual(json.loads(text["text"])["text"], "second,2")

    def test_opencode_to_codex_to_pi_and_back(self):
        self.extension(self.subdir, "opencode", action="ingest", source=FIRST)
        context = self.codex_hook(self.project, "startup")
        self.assertIn(FIRST, context)
        match = SOURCE_LINK.search(context)
        self.assertIsNotNone(match, context)
        reference = match.group(0)
        self.assertEqual(self.mcp(self.project, "wiki_read", ref=reference, session="codex:reader"), FIRST)

        # Pass the logical link actually seen by Codex to a new Pi session in the same checkout.
        handoff = self.extension(self.subdir, "pi", action="read_and_ingest", ref=reference, source=SECOND)
        self.assertIn(FIRST, handoff["index"])
        self.assertEqual(handoff["original"], FIRST)
        self.assertTrue(handoff["receipt"]["created"])
        fresh = self.extension(self.project, "opencode", action="index", prompt="工作台的新标记是什么？")
        self.assertIn("青铜叶", fresh)
        self.assertTrue(json.loads(self.mcp(self.project, "wiki_search", query="青铜叶", session="codex:reader")))
        self.assertIn("青铜叶", self.codex_hook(self.project, "compact"))
        self.assertTrue(json.loads(self.mcp(self.project, "wiki_search", query="青铜叶", session="codex:reader")))

        unrelated = self.extension(self.other, "opencode", action="index", prompt="工作台标记和告警阈值")
        self.assertNotIn("青铜叶", unrelated)
        self.assertNotIn("48 Hz", unrelated)
        self.assertEqual(json.loads(self.mcp(self.other, "wiki_search", query="青铜叶")), [])


if __name__ == "__main__":
    unittest.main()
