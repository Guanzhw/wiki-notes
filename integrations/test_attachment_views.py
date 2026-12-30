"""Treat an original file and a supplied transcript as independent views of the same source."""

from base64 import b64encode
from contextlib import contextmanager
from itertools import product
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest

from plugin import WikiNotes
from plugin.store import Project


class AttachmentViews(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.wiki = WikiNotes(self.root, "lab")

    def attach(self, name, body, **fields):
        file = dict(filename=name, base64=b64encode(body.encode()).decode())
        return self.wiki.request("create", attachment=file, **fields)

    def test_original_reads_and_evidence_never_fetch_the_other_view(self):
        transaction = Project.transaction
        requests = []

        def track(code, table, column, *_):
            if code == sqlite3.SQLITE_READ and (table, column) == ("note_metadata", "search_text"):
                requests.append(column)
            return sqlite3.SQLITE_OK

        @contextmanager
        def inspect(project, *args, **kwargs):
            with transaction(project, *args, **kwargs) as db:
                db.set_authorizer(track)
                yield db

        with patch.object(Project, "transaction", inspect):
            for extension, cap in product(("txt", "bin"), (1, 7, 80)):
                with self.subTest(extension=extension, cap=cap):
                    requests.clear()
                    item = self.attach(f"memo.{extension}", "原始\ntext", search_text="copy\nindexed")
                    self.assertEqual(item["extraction_status"], "ready")
                    ref = item["ref"]
                    self.assertTrue(
                        self.wiki.read(ref, view="search_text", expected_revision=2)["conflict"]
                    )
                    self.assertEqual(self.wiki.read(ref)["representation"], "original")
                    target = ref + ("#L2" if extension == "txt" else "")
                    body = f"[[{target}]]"
                    page = self.wiki.request("create", text=body)["ref"]
                    if extension == "txt":
                        self.assertEqual(self.wiki.read(target, max_chars=cap)["text"], "text"[:cap])
                    linked = self.wiki.read(page, linked_chars=cap)["linked"]
                    self.assertEqual(
                        [r["text"] for r in linked], ["text"[:cap]] if extension == "txt" else []
                    )
                    ops = [dict(op="edit", ref=page, before=body, after="updated " + body)]
                    for dry in (True, False):
                        receipt = self.wiki.batch(ops, dry_run=dry, validate_links=True)
                        self.assertTrue(receipt["ok"])
                    self.assertEqual(self.wiki.request("check", ref=page)["broken_links"], [])
                    self.assertEqual(requests, [])
                    self.assertEqual(self.wiki.read(ref + "#search_text=L2")["text"], "indexed")
                    self.assertTrue(requests)

    def test_mixed_views_in_both_orders_after_title_edit(self):
        for size, reverse in product((1, 4, 40), (True, False)):
            with self.subTest(size=size, reverse=reverse):
                ref = self.attach("notes.txt", "名\nroot", search_text="different\n尚未\n🪶 copy")["ref"]
                pairs = [(ref + "#L2", "root"), (ref + "#search_text=L3", "🪶 copy")]
                if reverse:
                    pairs.reverse()
                page = self.wiki.request("create", text="\n".join(f"[[{r}]]" for r, _ in pairs))["ref"]
                self.wiki.request("edit", ref=ref, field="title", before="notes.txt", after="header")
                links = self.wiki.read(page, linked_chars=100, max_link_chars=size)["linked"]
                self.assertEqual(len(links), 2)
                self.assertEqual(self.wiki.request("check", ref=page)["broken_links"], [])
                for item, (address, full) in zip(links, pairs, strict=True):
                    self.assertEqual(item["ref"], address)
                    text = item["text"]
                    self.assertEqual(text, full[:size])
                    while item.get("next_cursor"):
                        item = self.wiki.read(address, cursor=item["next_cursor"], max_chars=size)
                        text += item["text"]
                    self.assertEqual(text, full)
                hits = self.wiki.search("copy", refs=[ref], format="grouped")["groups"][0]["hits"]
                self.assertEqual([r["match_ref"] for r in hits], [ref + "#search_text=L3"])

    def test_absent_metadata_cannot_substitute_original_as_transcript(self):
        ref = self.attach("notes.txt", "first\noriginal")["ref"]
        for legacy in (False, True):
            if legacy:
                with Project(self.root, "lab").transaction(write=True) as db:
                    db.execute("DROP TABLE note_metadata")
            result = self.wiki.read(refs=[ref + "#L2", ref + "#search_text=L2"], format="report")
            plain, copy = result["items"]
            self.assertTrue(plain["ok"])
            self.assertEqual(plain["text"], "original")
            self.assertFalse(copy["ok"])
            self.assertIn("no supplied search_text", copy["error"])
            hits = self.wiki.search("original", format="grouped")["groups"][0]["hits"]
            self.assertEqual([r["match_ref"] for r in hits], [ref + "#L2"])

    def test_search_loads_transcripts_only_for_included_attachment_bodies(self):
        calls = []
        transaction = Project.transaction

        @contextmanager
        def watch(project, *args, **kwargs):
            with transaction(project, *args, **kwargs) as db:

                def convert(value):
                    text = value.decode()
                    if text.startswith("copy:"):
                        calls.append(text)
                    return text

                db.text_factory = convert
                yield db

        files = {}
        for i, suffix in enumerate(("txt", "bin", "pdf")):
            text = f"copy:{i} searchable"
            files[suffix] = (
                self.attach("memo." + suffix, "original", title="report " + suffix, search_text=text)[
                    "ref"
                ],
                text,
            )
        self.wiki.request("create", text="simple")
        with patch.object(Project, "transaction", watch):
            self.wiki.prepare("entry", "simple", focus_chars=800)
            for mode in ("literal", "terms"):
                for criteria in (
                    {"attachments": "metadata"},
                    {"kind": "page"},
                    {"title": "absent"},
                    {"arxiv": "2410.16682"},
                    {"media_type": "image/*"},
                    {"updated_before": "2010-01-01"},
                    {"updated_after": "2099-01-01"},
                    {"physical_page": 2},
                ):
                    self.wiki.search("report", match=mode, format="grouped", **criteria)
                    self.assertEqual(calls, [])
                for suffix, (ref, value) in files.items():
                    for criteria in (
                        {"title": "report " + suffix},
                        {"refs": [ref]},
                        {"ref": ref, "start_line": 1},
                    ):
                        result = self.wiki.search("searchable", match=mode, format="grouped", **criteria)
                        self.assertEqual(calls, [value])
                        calls.clear()
                        (hit,) = result["groups"][0]["hits"]
                        self.assertEqual(hit["match_ref"], ref + "#search_text=L1")

                with patch.object(Project, "transcript", side_effect=AssertionError("extra query")):
                    all_hits = self.wiki.search("searchable", match=mode, format="grouped")
                self.assertEqual(len(all_hits["groups"][0]["hits"]), len(files))
                self.assertEqual(calls, [v for _, v in files.values()])
                calls.clear()

    def test_large_ref_fallback_reads_only_requested_transcripts(self):
        sources = [self.attach("raw.bin", "raw", search_text=f"t{i} word") for i in range(10)]
        refs = [s["ref"] for s in sources[::2]]
        expected = self.wiki.search("word", refs=refs, format="grouped")
        read, transaction = Project.transcript, Project.transaction

        @contextmanager
        def limit(project, *args, **kwargs):
            with transaction(project, *args, **kwargs) as db:
                db.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 3)
                yield db

        with (
            patch.object(Project, "transaction", limit),
            patch.object(Project, "transcript", wraps=read) as get,
        ):
            actual = self.wiki.search("word", refs=refs, format="grouped")
            self.assertEqual(actual, expected)
            self.assertEqual(["wiki://lab/" + c.args[1] for c in get.call_args_list], refs)

    def test_previews_use_the_same_target_row_that_was_checked(self):
        ref = self.attach("record.txt", "first\nsecond", search_text="transcript\nverified")["ref"]
        get = Project.get
        keys = []

        def observe(db, key, **kwargs):
            keys.append(key)
            return get(db, key, **kwargs)

        for fragment, line in (("#L2", "second"), ("#search_text=L2", "verified")):
            owner = self.wiki.request("create", text=f"[[{ref}{fragment}]]")["ref"]
            for cap in (1, len(line), 90):
                keys.clear()
                with patch.object(Project, "get", staticmethod(observe)):
                    row = self.wiki.read(owner, linked_chars=cap)
                self.assertEqual([owner, ref], ["wiki://lab/" + key for key in keys])
                self.assertEqual(row["linked"][0]["text"], line[:cap])
