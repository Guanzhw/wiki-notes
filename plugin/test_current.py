"""Properties of the current collection, independent of historical experiment formats."""

import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from plugin import WikiNotes


class CurrentNotes(TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.notes = WikiNotes(self.root, "lab")
        self.op = self.notes.request

    def test_one_search_per_ref_and_limit_only_slices_matches(self):
        page = self.op("create", text="alpha\nalpha")
        original = self.op("create", kind="source", text="alpha\nalpha", title="alpha")
        self.op("edit", ref="INDEX.md", before="", after="alpha")
        for query in ("ALPHA", original["source_path"], original["source_path"].split("/")[-1], "absent"):
            for filters in ({}, {"kind": "source"}, {"kind": "page"}):
                single = self.op("search", query=query, **filters)
                self.assertEqual(single, self.op("search", queries=[query], **filters))
                refs = [h["ref"] for h in single]
                self.assertEqual(len(refs), len(set(refs)))
                self.assertEqual(refs, self.op("search", query=query, format="refs", **filters))
                for n in (1, 2, 20):
                    self.assertEqual(single[:n], self.op("search", queries=[query], limit=n, **filters))
                    self.assertEqual(
                        refs[:n],
                        [h["ref"] for h in self.op("search", query=query, format="details", limit=n, **filters)],
                    )
        self.assertIn(page["ref"], self.op("search", query="alpha", format="refs"))
        self.assertEqual(
            self.op("search", query=original["source_path"], format="refs", limit=20), [original["ref"]]
        )

    def test_index_fragments_always_refer_to_the_editable_text(self):
        previous = ""
        for n in range(1, 9):
            self.notes.ingest(f"evidence {n}")
            text = "\n".join(f"line {i} — {n}" for i in range(n))
            self.op("edit", ref="INDEX.md", before=previous, after=text)
            previous = text
            for alias in ("INDEX.md", "objects/index", "10-Projects/evaluation/INDEX.md", "wiki://lab/INDEX.md"):
                full = self.notes.read(alias)
                self.assertNotIn("directory", full)
                self.assertEqual(full["text"], text)
                for start in (1, n):
                    expected = text.splitlines()[start - 1]
                    self.assertEqual(self.notes.read(f"{alias}#L{start}"), expected)
                    (hit,) = self.op("read", refs=[f"[[{alias}#L{start}|proof]]"])
                    self.assertEqual(hit["text"], expected)
            self.assertEqual(len(self.op("list", format="details")), n + 1)

    def test_same_session_reads_only_current_data_and_delete_never_revives_a_file(self):
        for args in (
            {"text": "X"},
            {"kind": "source", "text": "X"},
            {"attachment": {"base64": "AA==", "filename": "doc.pdf"}},
        ):
            ref = self.op("create", title="old", **args)["ref"]
            self.notes.prepare("A")
            self.notes.read(ref, session="A")
            self.op("edit", ref=ref, field="title", before="old", after="new")
            self.assertEqual(self.notes.search("old", session="A"), [])
            self.assertEqual(self.notes.search("new", session="A")[0]["ref"], ref)
            updated = self.op("context", session="A")["changes"]
            self.assertEqual([(c["change"], c["ref"]) for c in updated], [("updated", ref)])
            self.op("ack", session="A", changes=updated)
            self.notes.delete(ref)
            self.assertEqual(self.op("context", session="A")["changes"][0]["change"], "deleted")
            with self.assertRaises(ValueError):
                self.notes.read(ref + "?view=old", session="A")
            deleted = self.op("context", session="A")["changes"]
            self.op("ack", session="A", changes=deleted)
            self.assertFalse(self.op("context", session="A")["changes"])
        self.assertFalse(list(self.root.rglob("generations")))
        self.assertFalse(list(self.root.rglob("*.md")))
        self.assertFalse(list(self.root.rglob("*.bin")))

    def test_batch_uses_one_connection_per_project_and_preserves_order_and_errors(self):
        refs = [
            self.op("create", text=str(i), project=("lab" if i % 2 == 0 else "peer"))["ref"] for i in range(100)
        ]
        for count in (1, 4, 100):
            for batch in (refs[:count], refs[::2][:count]):
                mixed = [*batch, "objects/missing", batch[0]]
                with patch("sqlite3.connect", wraps=sqlite3.connect) as connect:
                    hits = self.op("read", refs=mixed, session="A")
                self.assertEqual(connect.call_count, len({r.split("/")[2] for r in batch}))
                self.assertEqual([r["ref"] for r in hits], mixed)
                self.assertIn("error", hits[-2])
                self.assertEqual(hits[0], hits[-1])

    def test_source_dedupe_follows_the_current_text_without_old_versions(self):
        for i in range(10):
            before, after = f"old {i}", f"new report {i}"
            ref = self.notes.ingest(before)["ref"]
            self.op("edit", ref=ref, before=before, after=after)
            self.assertEqual(self.notes.ingest(after)["ref"], ref)
            self.assertFalse(self.notes.search(before))
        self.assertEqual(len(list(self.root.rglob("*.md"))), 10)
        for kind in ("source", "page"):
            ref = self.op("create", kind=kind, title="Explicit", text="# alpha")["ref"]
            self.op("edit", ref=ref, before="alpha", after="beta")
            self.assertIn(ref, self.op("search", query="Explicit", format="refs"))
            self.assertEqual(self.notes.search("alpha"), [])

    def test_host_batch_receipts_use_one_transaction_and_only_subscribe_to_local_notes(self):
        for count in (1, 3, 50):
            session = f"codex:{count}"
            refs = [self.op("create", text=str(i))["ref"] for i in range(count)]
            peer = self.op("create", text="elsewhere", project="peer")["ref"]
            receipts = self.op("read", refs=[*refs, peer])
            with patch("sqlite3.connect", wraps=sqlite3.connect) as connect:
                self.assertFalse(self.op("context", session=session, delivered=receipts)["changes"])
                self.assertEqual(connect.call_count, 1)
            for i, ref in enumerate(refs):
                self.op("edit", ref=ref, before=str(i), after="edited")
            changes = self.op("context", session=session)["changes"]
            self.assertEqual({c["ref"] for c in changes}, set(refs))
