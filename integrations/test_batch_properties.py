"""Properties of a manifest shared by MCP, the JSONL bridge and independent writers."""
import base64
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from integrations.bridge import run_request
from integrations.mcp_server import call_tool
from plugin.store import Project

HERE = Path(__file__).parent.resolve()


class BatchProperties(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = self.root / "store"
        self.enterContext(patch.dict(os.environ, WIKI_NOTES_STORE=str(self.store), WIKI_NOTES_PROJECT="lab"))

    def call(self, op, **kwargs):
        return run_request(self.root, {"op": op, **kwargs})

    def batch(self, operations, **kwargs):
        reply = call_tool(self.root, "wiki_batch", dict(operations=operations, **kwargs))
        self.assertFalse(reply["isError"], reply)
        report = reply["structuredContent"]
        self.assertEqual(json.loads(reply["content"][0]["text"]), report)
        self.assertEqual([r["index"] for r in report["items"]], list(range(len(operations))))
        for item in report["items"]:
            self.assertTrue({"ok", "ref", "revision", "error", "conflict"} <= item.keys())
        return report

    def snapshot(self):
        with Project(self.store, "lab").transaction() as db:
            records = [list(map(tuple, db.execute(f"SELECT * FROM {table} ORDER BY rowid")))
                       for table in ("objects", "observations", "state", "note_metadata")]
        return records, {p: p.read_bytes() for p in self.store.rglob("*") if p.suffix in (".bin", ".md")}

    def worker(self, payload):
        process = subprocess.run([sys.executable, "-B", str(HERE / "bridge.py")], input=json.dumps(payload)+"\n",
                                 cwd=self.root, capture_output=True, text=True, check=True, timeout=30)
        response = json.loads(process.stdout)
        self.assertTrue(response["ok"], response)
        return response["result"]

    def test_read_only_guards_do_not_change_or_cache_a_revision(self):
        item = self.call("create", text="body")
        ref = item["ref"]
        check = dict(op="check_revision", ref=ref+"#L1", expected_revision=1)
        original = self.snapshot()
        for dry in (True, False, False):
            result = self.batch([check], dry_run=dry, idempotency_key="probe")
            self.assertTrue(result["ok"])
            self.assertFalse(result["committed"] or result["replayed"])
            self.assertEqual(result["items"][0]["revision"], 1)
            self.assertEqual(result["items"][0]["ref"], ref)
            self.assertEqual(self.snapshot(), original)
        edit = dict(op="edit", ref=ref, before="body", after="next")
        good = self.batch([check, edit, {**check, "expected_revision": 2}],
                          expected_revision={ref: 1}, idempotency_key="probe", return_undo=True)
        self.assertEqual([i["revision"] for i in good["items"]], [1, 2, 2])
        self.assertEqual(len(good["undo"]["operations"]), 1)
        self.assertTrue(self.batch(**good["undo"])["committed"])
        self.assertEqual(self.call("read", ref=ref)["revision"], 3)
        replayed = self.batch([check, edit, {**check, "expected_revision": 2}],
                              expected_revision={ref: 1}, idempotency_key="probe")
        self.assertTrue(replayed["replayed"])
        self.assertNotIn("undo", replayed)
        self.assertEqual(self.call("read", ref=ref)["text"], "body")

    def test_evidence_guard_never_decodes_or_fetches_attachment_transcripts(self):
        source = self.call("create", attachment={"filename":"data.bin", "base64":"MTIz"},
                           title="Spec", search_text="evidence "*300)["ref"]
        before = self.snapshot()
        with patch.object(Project, "select_objects", side_effect=AssertionError("fetched transcript")), \
             patch.object(Project, "body", side_effect=AssertionError("fetched source")):
            for version in (1, 2):
                for guards in ({}, {source: version}):
                    check = dict(op="check_revision", ref=source, expected_revision=version)
                    item, = self.batch([check], expected_revision=guards)["items"]
                    self.assertEqual(item["ok"], version == 1)
                    self.assertEqual(item["revision"], 1)
                    self.assertEqual(item["conflict"], version != 1)
        self.assertEqual(before, self.snapshot())
        stale = self.call("edit", ref=source, field="title", before="Spec", after="Doc", expected_revision=99)
        self.assertEqual(stale["title"], "Spec")

    def test_bad_evidence_cannot_partially_publish_even_after_other_edits(self):
        ref = self.call("create", text="body")["ref"]
        change = dict(op="edit", ref=ref, before="body", after="next")
        first = self.snapshot()
        for slot in range(3):
            for fields in ({}, {"expected_revision": 0}, {"expected_revision": True},
                           {"expected_revision": "1"}, {"expected_revision": 9},
                           {"expected_revision": 1, "ref": "wiki://else/INDEX.md"},
                           {"expected_revision": 1, "ref": "missing.md"},
                           {"expected_revision": 1, "before": "body"}):
                ops = [dict(op="create", text="fresh"), change]
                ops.insert(slot, {"op": "check_revision", "ref": ref, **fields})
                result = self.call("batch", operations=ops)
                self.assertFalse(result["committed"])
                self.assertTrue(all(not x["ok"] for x in result["items"]))
                self.assertEqual(self.snapshot(), first)
        check = dict(op="check_revision", ref=ref, expected_revision=2)
        with self.assertRaisesRegex(ValueError, "atomic"):
            self.call("batch", operations=[change, check], atomic=False)
        bad = self.batch([{**change, "after": "[[missing]]"}, check], validate_links=True)
        self.assertEqual([i["error"] for i in bad["items"]], ["invalid_link", "rolled_back"])
        self.assertEqual(self.snapshot(), first)

    def test_concurrent_evidence_changes_block_the_write_or_invalidate_its_binding(self):
        with ThreadPoolExecutor(2) as pool:
            for order in ("change_first", "link_first", *range(6)):
                source = self.call("create", kind="source", text=f"old value {order}")["ref"]
                page = self.call("create", text="pending")["ref"]
                check = dict(op="check_revision", ref=source, expected_revision=1)
                patch_text = f"old [[{source}#L1]]"
                edit = dict(op="edit", ref=page, expected_revision=1, before="pending", after=patch_text)
                publish = dict(op="batch", validate_links=True, operations=[check, edit])
                change = dict(op="edit", ref=source, before="old", after="new", expected_revision=1)
                self.assertTrue(self.batch([check, edit], validate_links=True, dry_run=True)["ok"])
                if order == "change_first":
                    updated, commit = self.worker(change), self.worker(publish)
                    self.assertFalse(commit["committed"])
                elif order == "link_first":
                    commit, updated = self.worker(publish), self.worker(change)
                    self.assertTrue(commit["committed"])
                else:
                    updated, commit = pool.map(self.worker, [change, publish])
                self.assertEqual(updated["revision"], 2)
                actual = self.call("read", ref=page, linked_chars=100)
                if commit["committed"]:
                    self.assertEqual(actual["text"], patch_text)
                    self.assertEqual(actual["linked"][0]["reason"], "changed_citation")
                else:
                    self.assertTrue(commit["items"][0]["conflict"])
                    self.assertEqual(commit["items"][0]["revision"], 2)
                    self.assertEqual(actual["text"], "pending")
                    self.assertEqual(actual["revision"], 1)

    def test_preview_atomic_backfill_replay_and_alias_links(self):
        for count in (1, 3, 8):
            project = f"共享 {count}"
            refs = [self.call("create", project=project, text=f"Topic {i}\nSource: ?")["ref"] for i in range(count)]
            original = dict(op="create", alias="doc", kind="source", text="report")
            operations = [original] + [dict(op="edit", ref=ref, edits=[
                dict(before="?", after="[[{{ref:doc}}]]"), dict(before="Topic", after="Guide")]) for ref in refs]
            operations += [dict(op="edit", ref="INDEX.md", before="", after="[[{{ref:doc}}|doc]]")]
            options = dict(project=project, expected_revision={ref: 1 for ref in [*refs, "objects/index"]},
                           idempotency_key="backfill")
            preview = self.batch(operations, dry_run=True, **options)
            self.assertTrue(preview["ok"])
            self.assertFalse(preview["committed"])
            self.assertIn("+Guide", preview["items"][1]["diff"])
            self.assertTrue(all(r["revision"] == 1 for r in self.call("read", refs=refs)))
            self.assertEqual(self.call("search", project=project, query="report"), [])
            committed = self.batch(operations, **options)
            self.assertTrue(committed["committed"])
            source = committed["items"][0]["ref"]
            self.assertEqual(self.batch(operations, **options), {**committed, "replayed": True})
            self.assertEqual([r["text"] for r in self.call("read", refs=refs)],
                             [f"Guide {i}\nSource: [[{source}]]" for i in range(count)])
            self.assertEqual(len(self.call("check", ref=source)["backlinks"]), count+1)
            with self.assertRaisesRegex(ValueError, "idempotency_key"):
                self.call("batch", operations=operations[::-1], **options)

    def test_failures_in_every_slot_roll_back_files_versions_and_notifications(self):
        ref = self.call("create", text="original")["ref"]
        media = self.call("create", attachment={"filename": "f", "base64": "YQ=="})["ref"]
        self.call("read", refs=[ref, media], session="reader")
        changes = [
            dict(op="delete", ref=media), dict(op="create", text="new"),
            dict(op="edit", ref=ref, before="original", after="replacement"),
            dict(op="create", attachment={"filename": "file.zip", "base64": "AA=="}),
        ]
        before = self.snapshot()
        for failure in (dict(op="edit", ref=ref, before="missing", after="x"),
                        dict(op="delete", ref=ref, expected_revision=99),
                        dict(op="create", attachment_path="missing.pdf"),
                        dict(op="delete", ref="wiki://peer/INDEX.md"),
                        dict(op="create", text="[[{{ref:undefined}}]]"),
                        dict(op="create", attachment={"filename": "bad", "base64": "!"})):
            for i in range(len(changes)+1):
                result = self.batch([*changes[:i], failure, *changes[i:]])
                self.assertFalse(result["ok"] or result["committed"])
                self.assertTrue(all(not r["ok"] and r["error"] for r in result["items"]))
                self.assertNotEqual(result["items"][i]["error"], "rolled_back")
                self.assertEqual(self.snapshot(), before)
        self.assertTrue(self.batch(changes, dry_run=True)["ok"])
        self.assertEqual(self.snapshot(), before)
        with patch("plugin.writes.Writer.update", side_effect=sqlite3.OperationalError("injected")):
            with self.assertRaises(sqlite3.OperationalError):
                self.call("batch", operations=changes, atomic=False)
        self.assertEqual(self.snapshot(), before)
        self.assertTrue(self.batch(changes)["committed"])
        self.assertEqual({c["change"] for c in self.call("context", session="reader")["changes"]},
                         {"updated", "deleted"})
        self.assertEqual(len(self.snapshot()[1]), 3)

    def test_one_manifest_for_35_sources_and_isolated_partial_failures(self):
        files = []
        for ext, count in (("pdf", 12), ("html", 7), ("zip", 4)):
            for i in range(count):
                path = self.root / f"样本-{i}.{ext}"
                path.write_bytes((HERE/"fixtures/pages.pdf").read_bytes() if ext == "pdf" else path.name.encode())
                files.append(path)
        operations = [dict(op="create", attachment_path=p.name) for p in files]
        operations += [dict(op="create", kind="source", text=f"extracted {i}") for i in range(12)]
        with patch("plugin.document_search.extract_pdf") as extract:
            result = self.batch(operations, idempotency_key="manifest")
            extract.assert_not_called()
        self.assertTrue(result["ok"])
        self.assertEqual(len({item["ref"] for item in result["items"]}), 35)
        for row, path in zip(result["items"], files):
            self.assertEqual(base64.b64decode(self.call("read", ref=row["ref"])["data"]), path.read_bytes())
            path.unlink()
        self.assertTrue(self.batch(operations, idempotency_key="manifest")["replayed"])
        for i in (0, 1, 2):
            partial = [dict(op="create", text="new"), dict(op="create", kind="source", text="extracted 3")]
            partial.insert(i, operations[i])
            result = self.batch(partial, atomic=False, idempotency_key=str(i))
            self.assertFalse(result["ok"])
            self.assertTrue(result["committed"])
            self.assertEqual([row["ok"] for row in result["items"]], [j != i for j in range(3)])
            self.assertFalse(result["items"][1 if i == 2 else 2]["created"])
            self.assertTrue(self.batch(partial, atomic=False, idempotency_key=str(i))["replayed"])

    def test_independent_writers_cannot_overwrite_the_same_revision_or_duplicate_a_retry(self):
        with ThreadPoolExecutor(4) as pool:
            for n in (2, 4):
                create = dict(op="batch", operations=[dict(op="create", text="abcd")], idempotency_key=str(n))
                results = list(pool.map(self.worker, [create]*n))
                self.assertEqual(sum(not r["replayed"] for r in results), 1)
                ref, = {r["items"][0]["ref"] for r in results}
                # Passages do not overlap. Only the version guard can reject a stale writer.
                writes = [dict(op="batch", operations=[
                    dict(op="create", text="winner"), dict(op="edit", ref=ref, expected_revision=1,
                                                           before=letter, after=letter.upper())])
                          for letter in "abcd"[:n]]
                answers = list(pool.map(self.worker, writes))
                self.assertEqual(sum(a["committed"] for a in answers), 1)
                losers = [a["items"][1] for a in answers if not a["committed"]]
                self.assertTrue(all(r["conflict"] and r["revision"] == 2 for r in losers))
                self.assertEqual(self.call("read", ref=ref)["revision"], 2)
                for op, fields in (("edit", dict(before="b", after="2")), ("delete", {})):
                    stale = self.call(op, ref=ref, expected_revision=1, **fields)
                    self.assertEqual(stale["reason"], "revision")
                self.assertTrue(self.call("delete", ref=ref, expected_revision=2)["deleted"])
                self.assertTrue(self.call("delete", ref=ref, expected_revision=2)["conflict"])
        self.assertEqual(len(self.call("search", query="winner")), 2)

    def test_metadata_survives_new_edits_without_changing_the_previous_hosts_insert_shape(self):
        project = Project(self.store, "lab")
        for i in range(3):
            key = f"objects/old-{i}"
            ref = project.ref(key)
            with project.transaction(write=True) as db:
                db.execute("INSERT INTO objects VALUES(?,?,?,?,1,?,?,?,?)",
                           (key, "page", "old", "", "", "", "", 0))
            self.assertIsNone(self.call("read", ref=ref)["updated"])
            changed = self.call("edit", ref=ref, field="arxiv", before="", after="2410.16682")
            self.assertIsNotNone(changed["updated"])
            with project.transaction(write=True) as db:
                db.execute("UPDATE objects SET revision=revision+1,title='renamed' WHERE id=?", (key,))
            self.assertIsNone(self.call("read", ref=ref)["updated"])
            self.assertEqual(self.call("search", arxiv="2410.16682", format="refs"), [ref])
            self.call("delete", ref=ref)
            with project.transaction() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM note_metadata").fetchone()[0], 0)

    def test_map_guards_use_the_input_snapshot_and_step_guards_use_current_state(self):
        page = self.call("create", title="original", text="before")
        ref = page["ref"]
        operations = [dict(op="edit", ref=ref, field="title", before="original", after="title"),
                      dict(op="edit", ref=ref, before="before", after="after", expected_revision=2)]
        for stale in (2, 3, 42):
            self.assertFalse(self.batch(operations, expected_revision={ref: stale})["committed"])
            self.assertEqual(self.call("read", ref=ref)["revision"], 1)
        result = self.batch(operations, expected_revision={ref: 1})
        self.assertEqual([r["revision"] for r in result["items"]], [2, 3])
        self.assertEqual(len(self.snapshot()[1]), 1)
