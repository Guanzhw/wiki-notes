"""Reading a text hit is a revision-checked operation on a selected suffix."""

from itertools import product
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from integrations.mcp_server import call_tool
from plugin import WikiNotes
from plugin.store import Project
from plugin.wiki_notes import GARDENER_REF


class HitReads(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, WIKI_NOTES_STORE=str(self.root), WIKI_NOTES_PROJECT="lab"))
        self.w = WikiNotes(self.root, "lab")

    def create(self, text):
        return self.w.request("create", text=text)["ref"]

    def test_every_offset_and_resumption_under_changed_budgets(self):
        body = "intro\r\n# 早\r\n🍏e\u0301ß\r\n单行\n# 晚\nend\n"
        ref = self.create(body)
        for selector in ({}, dict(section="早"), dict(start_line=2, end_line=4, context_lines=1)):
            expected = self.w.read(ref, **selector)["text"]
            for start in range(len(expected)):
                args = dict(selector, char_offset=start, expected_revision=1)
                chunks = []
                while True:
                    row = self.w.read(ref, max_chars=5, total_chars=1 + len(chunks) % 4, **args)
                    self.assertEqual(row["char_offset"], start + sum(map(len, chunks)))
                    self.assertLessEqual(len(row["text"]), 1 + len(chunks) % 4)
                    self.assertEqual(row["has_more"], bool(row["next_cursor"]))
                    chunks.append(row["text"])
                    if not row["next_cursor"]:
                        break
                    args = dict(cursor=row["next_cursor"])
                self.assertEqual("".join(chunks), expected[start:])
            with self.assertRaisesRegex(ValueError, "char_offset"):
                self.w.read(ref, **selector, char_offset=len(expected))

    def test_stale_entry_reports_conflict_before_delivery_or_file_access(self):
        changed = self.create("prefix\nfind this rule")
        valid = self.create("intro\nfind this exception")
        hits = self.w.search("this", format="passages", snippet_chars=5)["groups"][0]["hits"]
        args = [
            dict(ref=hit["match_ref"], expected_revision=hit["revision"], char_offset=hit["snippet_offset"])
            for hit in hits
        ]
        self.w.request("edit", ref=changed, before="prefix", after="extra\nprefix")
        with patch.object(Project, "body", side_effect=AssertionError("opened stale body")):
            conflict = self.w.read(**args[0])
        self.assertTrue(conflict["conflict"])
        self.assertNotIn("text", conflict)
        reply = call_tool(
            self.root, "wiki_read", dict(refs=args, format="report", total_chars=7, session="read")
        )
        self.assertFalse(reply["isError"])
        a, b = reply["structuredContent"]["items"]
        self.assertEqual(
            (a["ok"], a["expected_revision"], a["revision"], a["reason"]), (False, 1, 2, "revision")
        )
        self.assertNotIn("text", a)
        self.assertEqual(b["text"], "this ex")
        self.assertEqual([r["ref"] for r in reply["_meta"]["wiki-notes"]], [valid])
        self.w.request("edit", ref=valid, before="find", after="show")
        self.assertTrue(self.w.read(valid, cursor=b["next_cursor"])["conflict"])
        self.assertTrue(call_tool(self.root, "wiki_read", args[1])["isError"])

    def test_skipping_into_a_citation_never_expands_an_unseen_start(self):
        a, b = self.create("evidence 1"), self.create("evidence 2")
        link = f"[[{a}|first]]"
        ref = self.create(f"intro\r\n{link} ⤷ [[{b}]]")
        for position, step in product((0, 1, 2, 7, len(link) - 1, len(link)), (3, 19, 400)):
            args = dict(char_offset=position, linked_chars=100)
            seen = []
            while True:
                row = self.w.read(ref + "#L2", max_chars=step, **args)
                seen.extend(child["ref"] for child in row["linked"])
                if not row["next_cursor"]:
                    break
                args = dict(cursor=row["next_cursor"])
            self.assertEqual(seen, [a, b] if not position else [b])

    def test_multiline_excerpt_matches_normalized_original(self):
        ref = self.create("start\n" + "🍊" * 900 + "Straße\r\nSecond sentence\r\nend")
        for kind in ("grouped", "passages"):
            (hit,) = self.w.search("STRASSE\nSecond", format=kind, snippet_chars=18)["groups"][0]["hits"]
            got = self.w.read(
                hit["match_ref"], char_offset=hit["snippet_offset"], expected_revision=hit["revision"]
            )
            self.assertTrue(got["text"].startswith(hit["snippet"]))
            self.assertEqual(got["line_range"], [2, 3])
            self.assertEqual(got["ref"], ref)

    def test_guard_alone_preserves_unqualified_original_delivery(self):
        for name, data in (("plain.txt", "YQ=="), ("doc.pdf", "AA=="), ("scan.bin", "AQ==")):
            ref = self.w.request("create", attachment=dict(filename=name, base64=data))["ref"]
            with patch("plugin.store.read_pdf", side_effect=AssertionError("unexpected extraction")):
                original = self.w.read(ref)
                self.assertEqual(original["representation"], "original")
                self.assertEqual(self.w.read(ref, expected_revision=1), original)

    def test_invalid_and_virtual_guards_and_pdf_scope(self):
        ref = self.create("normal body")
        for invalid in (False, "1", -1, 2.5, None):
            for key in ("expected_revision", "char_offset"):
                with self.assertRaises(ValueError):
                    self.w.read(ref, **{key: invalid})
        for virtual in (GARDENER_REF, "source-archive/catalog.md"):
            with self.assertRaises(ValueError):
                self.w.read(virtual, expected_revision=1)
        pdf = self.w.request("create", attachment=dict(filename="report.pdf", base64="AA=="))["ref"]
        with patch("plugin.store.read_pdf", side_effect=AssertionError("unexpected extraction")):
            with self.assertRaisesRegex(ValueError, "physical_page"):
                self.w.read(pdf + "#page=2", char_offset=5)
            self.assertTrue(self.w.read(pdf, expected_revision=2)["conflict"])
