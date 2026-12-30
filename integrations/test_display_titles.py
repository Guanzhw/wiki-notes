"""Display limits apply only to titles. All selection and storage operate on complete strings."""

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from integrations.bridge import run_request
from integrations.doctor import status
from integrations.mcp_server import call_tool
from plugin import WikiNotes


class TitleDisplay(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, WIKI_NOTES_STORE=str(self.base), WIKI_NOTES_PROJECT="lab"))
        self.project = self.base / "project"
        self.project.mkdir()
        self.w = WikiNotes(self.base, "lab")
        self.title = "🍎e\u0301限额" * 4 + "marker"
        self.body = "prefix\nshipping qualifications\nnot hidden"
        self.ref = self.w.request("create", title=self.title, text=self.body)["ref"]

    def test_every_title_length_preserves_full_filter_ranking_hits_and_cursor(self):
        for i in range(5):
            self.w.request("create", title=self.title, text=f"{self.body} {i}")
        for cap in range(len(self.title) + 2):
            opts = dict(max_title_chars=cap)
            args = dict(query="shipping", format="passages", title=self.title, limit=2)
            first = self.w.search(**args)["groups"][0]
            shortened = self.w.search(**args, **opts)["groups"][0]
            self.assertEqual(shortened["next_cursor"], first["next_cursor"])
            resumed = self.w.search(**args, cursor=first["next_cursor"], **opts)["groups"][0]
            self.assertEqual(len(resumed["hits"]), 2)
            for row in shortened["hits"] + resumed["hits"]:
                clipped = 0 < cap < len(self.title)
                self.assertEqual(row["title"], self.title[: cap - 1] + "…" if clipped else self.title)
                self.assertEqual(row.get("title_truncated", False), clipped)
                self.assertEqual(row["snippet"], "shipping qualifications")
            self.assertEqual(self.w.search(**args)["groups"][0], first)
        self.assertEqual(self.w.read(self.ref)["title"], self.title)

    def test_preview_shared_projects_and_live_changes_use_config_but_manual_index_is_exact(self):
        (self.base / "config.json").write_text(json.dumps(dict(max_title_chars=6, focus_chars=0)))
        local = self.project / ".wiki-notes.json"
        linked = {"shared_projects": {"peer": {"description": "remote", "mode": "index"}}}
        local.write_text(json.dumps(linked))
        title = "Shared introductory title"
        WikiNotes(self.base, "peer").request("create", kind="source", text=title)
        index = "# " + "Manual" * 20 + f"\n[[{self.ref}|Keep this label exactly]]"
        self.w.request("edit", ref="INDEX", before="", after=index)
        self.w.read(self.ref, session="s", max_title_chars=2)
        self.w.request("edit", ref=self.ref, before="prefix", after="new prefix")
        for cap in (None, 0, 4, 1, 30):
            config = linked | ({} if cap is None else {"max_title_chars": cap})
            local.write_text(json.dumps(config))
            row = run_request(self.project, dict(op="prepare", session="s"))
            limit = cap if cap is not None else 6
            self.assertEqual(status(self.project)["project"]["max_title_chars"], limit)
            self.assertEqual(row["editable_index"]["text"], index)
            self.assertIn(index, row["index"])
            for text in (title, self.title):
                self.assertIn(text[: limit - 1] + "…" if 0 < limit < len(text) else text, row["index"])
            ctx = run_request(self.project, dict(op="context", session="s"))
            self.assertEqual(row["editable_index"]["changes"], ctx["changes"])
            self.assertEqual(ctx["changes"][0]["revision"], 2)
            self.assertEqual(
                ctx["changes"][0]["title"],
                self.title[: limit - 1] + "…" if 0 < limit < len(self.title) else self.title,
            )
        local.write_text('{"max_title_chars":4,"focus_chars":300}')
        focused = run_request(self.project, dict(op="prepare", prompt="shipping"))
        self.assertIn("shipping qualifications", focused["index"])
        self.assertIn(self.title[:3] + "…", focused["index"])
        self.assertNotIn(self.title, focused["index"])

    def test_nested_titles_media_links_and_old_preview(self):
        target = self.w.request("create", kind="source", text="once " + "x" * 1024)["ref"]
        body = f"link [[{target}]]"
        page = self.w.request("create", text=body, title="Backlink title")["ref"]
        opts = dict(max_title_chars=3)
        (edge,) = self.w.request("check", refs=[target], impact_depth=3, **opts)["items"][0]["impacted"]
        self.assertEqual((edge["title"], edge["snippet"]), ("Ba…", body))
        root = self.w.read(page, linked_chars=6, max_link_chars=4, **opts)
        preview = root["linked"][0]
        self.assertEqual((preview["title"], preview["text"]), ("on…", "once"))
        self.assertTrue(preview["title_truncated"])
        rest = self.w.read(target, cursor=preview["next_cursor"], **opts)
        self.assertEqual(rest["text"], " xxx")
        self.assertTrue(all(len(s) <= 3 for s in self.w.read("INDEX", **opts)["preview"]))
        media = self.w.request("create", attachment=dict(filename="raw.bin", base64="AQ=="))["ref"]
        result = self.w.read(media, **opts)
        self.assertEqual((result["data"], result["title"], result["filename"]), ("AQ==", "ra…", "raw.bin"))
        self.assertEqual(self.w.read(target, max_chars=1)["title"], "once " + "x" * 1024)

    def test_mcp_schema_and_options_on_all_read_only_tools(self):
        for op, args in dict(
            read={"ref": self.ref}, search={"query": "shipping"}, list={}, check={"refs": [self.ref]}
        ).items():
            short = call_tool(self.project, "wiki_" + op, {**args, "max_title_chars": 3})
            self.assertFalse(short["isError"])
            self.assertNotIn(self.title, json.dumps(short["structuredContent"], ensure_ascii=False))
            for invalid in ("0", -5, True, None, 0.1):
                with self.assertRaisesRegex(ValueError, "max_title_chars"):
                    self.w.request(op, **args, max_title_chars=invalid)
