"""Current evidence must be safe across writes, routes and API entry points."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from integrations.mcp_server import call_tool
from plugin import WikiNotes


class CitationConsistency(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, WIKI_NOTES_STORE=str(self.root), WIKI_NOTES_PROJECT="lab"))
        self.w = WikiNotes(self.root, "lab")

    def note(self, text, kind="page"):
        return self.w.request("create", text=text, kind=kind)["ref"]

    def edit(self, ref, before, after):
        result = self.w.request("edit", ref=ref, before=before, after=after)
        self.assertFalse(result.get("conflict"))
        return result["revision"]

    def preview(self, owner):
        return self.w.read(owner, linked_chars=1000)["linked"][0]

    def test_late_lines_bind_when_whole_passage_first_exists(self):
        for n in (1, 2, 5):
            for prefix in ("other", "other\nnew"):
                with self.subTest(n=n, prefix=prefix):
                    raw = self.note(f"{n} {prefix!r}", "source")
                    evidence = "\n".join("fact " + str(i) for i in range(n))
                    dest = raw+f"#L2-L{1+n}"
                    owner = self.note(f"rule [[{dest}]]")
                    self.assertIn("error", self.preview(owner))
                    old = self.w.read(raw)
                    self.edit(raw, old, old+"\n"+evidence)
                    self.assertEqual(self.preview(owner)["text"], evidence)
                    self.edit(raw, old, old+"\n"+prefix)
                    self.assertEqual(self.w.read(raw+"#L2"), "other")
                    check, = self.w.request("check", ref=owner)["broken_links"]
                    hit = self.w.search("rule", format="grouped", ref=owner, linked_chars=50)
                    for entry in (check, self.preview(owner), hit["groups"][0]["hits"][0]["linked"][0]):
                        self.assertNotIn("text", entry)
                        self.assertEqual(entry["reason"], "moved")
                        self.assertEqual(self.w.read(entry["suggested_ref"]), evidence)

    def test_shared_target_checks_each_edge_before_deduplicating_bytes(self):
        for i in range(3):
            raw = self.note(f"header\nold {i}", "source")
            target = raw+"#L2"
            stale = [self.note(f"old {k} [[{target}]]") for k in range(2)]
            self.edit(raw, f"old {i}", f"verified {i}")
            live = [self.note(f"new {k} [[{target}]]") for k in range(2)]
            for order in (live+stale, stale+live, [stale[1], live[1], stale[0], live[0]]):
                root = self.note(" ".join(f"[[{ref}]]" for ref in order))
                result = self.w.read(root, linked_chars=2000, link_depth=3)
                rows = [row for row in result["linked"] if row["ref"] == target]
                self.assertEqual([r["text"] for r in rows if "text" in r], [f"verified {i}"])
                self.assertCountEqual([r["via"] for r in rows if r.get("reason") == "changed_citation"], stale)
                self.assertFalse(result["links_truncated"])

    def test_same_resolved_range_cannot_be_accepted_by_changing_spelling(self):
        for i, (old, new) in enumerate((("#L2", "#L2-L2"), ("#L2-3", "#L2-L3"), ("#L2", "#L2"))):
            raw = self.note(f"{i}\nold\ntail", "source")
            full = raw + old
            relative = raw.split("/", 3)[3].removesuffix(".md") + new
            owner = self.note(f"claim [[{full}]]")
            self.edit(raw, "old", "new")
            rename = dict(op="edit", ref=owner, before=full, after=relative)
            for dry in (True, False):
                result = self.w.batch([rename], validate_links=True, dry_run=dry)
                self.assertFalse(result["ok"])
                self.assertEqual(result["items"][0]["error"], "invalid_link")
                self.assertEqual(self.preview(owner)["reason"], "changed_citation")
            self.edit(owner, full, relative)
            self.assertEqual(self.preview(owner)["reason"], "changed_citation")
            self.assertEqual(self.w.request("check", ref=owner)["broken_links"][0]["reason"], "changed_citation")
            confirm = dict(op="confirm_citation", ref=owner, target=full, expected_revision=2, target_revision=2)
            self.assertTrue(self.w.batch([confirm], validate_links=True)["committed"])
            self.assertEqual(self.preview(owner)["text"], self.w.read(full))
            self.assertFalse(self.w.request("check", ref=owner)["broken_links"])

    def test_repeated_spellings_share_evidence_without_losing_occurrences(self):
        for i, fragment in enumerate(("#L2", "#L2-2", "#L2-L2")):
            raw = self.note(f"header {i}\nold", "source")
            ref = raw+"#L2"
            other = raw.split("/", 3)[3]+fragment
            page = self.note(f"rule [[{ref}]]\n[[{other}]]")
            live, = self.w.read(page, linked_chars=1000)["linked"]
            self.assertEqual(live["text"], "old")
            self.edit(raw, "old", "new")
            warn, = self.w.read(page, linked_chars=1000)["linked"]
            self.assertEqual(warn["reason"], "changed_citation")
            self.assertEqual(len(self.w.request("check", ref=raw, backlinks_only=True)["backlinks"]), 2)
            self.edit(page, f"[[{ref}]]", f"[[{raw.removesuffix('.md')}#L2]]")
            only, = self.w.read(page, linked_chars=1000)["linked"]
            self.assertEqual(only["reason"], "changed_citation")
            self.edit(page, other, raw+"#L1")
            self.assertEqual(self.w.read(page, linked_chars=1000)["linked"][1]["text"], f"header {i}")

    def test_confirmation_guards_both_ends_and_only_changes_the_selected_binding(self):
        for i in range(3):
            raw = self.note(f"old {i}\nsecond", "source")
            target = raw+"#L1"
            owner = self.note(f"rule [[{target}]] [[{raw}#L2]]")
            self.edit(raw, self.w.read(raw), f"rechecked {i}\nother")
            self.edit(owner, "rule", "verified")
            op = dict(op="confirm_citation", ref=owner, target=target,
                      expected_revision=2, target_revision=2)
            for field in ("target_revision", "expected_revision"):
                conflict, = self.w.batch([{**op, field: 1}])["items"]
                self.assertTrue(conflict["conflict"])
                self.assertEqual(conflict["ref"], raw if field == "target_revision" else owner)
                self.assertFalse(self.w.batch([{k: v for k, v in op.items() if k != field}])["ok"])
            for bad in (raw, raw+"#L3", raw+"#L1-L2", owner+"#L1", "wiki://elsewhere/INDEX.md#L1"):
                self.assertFalse(self.w.batch([{**op, "target": bad}])["ok"])
            before = self.w.read(owner)
            key = f"confirm-{i}"
            self.assertTrue(self.w.batch([op], dry_run=True, idempotency_key=key)["ok"])
            self.assertFalse(self.w.batch([op, dict(op="delete", ref="missing")])["committed"])
            self.assertEqual(self.w.read(owner), before)
            self.assertNotIn("text", self.preview(owner))
            result = self.w.batch([op], idempotency_key=key)
            self.assertTrue(result["committed"], result)
            self.assertTrue(self.w.batch([op], idempotency_key=key)["replayed"])
            self.assertEqual(self.w.read(owner)["text"], before["text"])
            self.assertEqual(self.w.read(owner)["revision"], 3)
            first, second = self.w.read(owner, linked_chars=100)["linked"]
            self.assertEqual(first["text"], f"rechecked {i}")
            self.assertEqual(second["reason"], "changed_citation")
            self.edit(raw, "rechecked", "changed")
            self.assertNotIn("text", self.preview(owner))

    def test_bare_target_requires_an_explicit_line_even_with_a_single_citation(self):
        for refs in (1, 2):
            raw = self.note(f"limit {refs}\nother", "source")
            owner = self.note(" ".join(f"[[{raw}#L{n+1}]]" for n in range(refs)))
            self.edit(raw, "limit", "revised")
            op = dict(op="confirm_citation", ref=owner, target=raw, expected_revision=1, target_revision=2)
            before = self.w.read(owner)
            for dry in (True, False):
                result = self.w.batch([op], dry_run=dry)
                self.assertFalse(result["committed"])
                item, = result["items"]
                self.assertFalse(item["ok"])
                self.assertIn("target", item["error"])
                self.assertIn("#L", item["error"])
                self.assertEqual(self.w.read(owner), before)
                self.assertEqual(self.preview(owner)["reason"], "changed_citation")
            self.assertTrue(self.w.batch([{**op, "target": raw+"#L1"}])["committed"])

    def test_same_line_repair_in_one_strict_transaction(self):
        raw = self.note("limit 125", "source")
        target = raw+"#L1"
        owner = self.note(f"125 per day [[{target}|signed]]")
        self.edit(raw, "125", "160")
        ops = [dict(op="edit", ref=owner, before="125 per day", after="160 per day"),
               dict(op="confirm_citation", ref=owner, target=target, expected_revision=2, target_revision=2)]
        for dry in (True, False):
            result = self.w.batch(ops, validate_links=True, dry_run=dry, expected_revision={owner: 1, raw: 2})
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["committed"], not dry)
            self.assertEqual("text" in self.preview(owner), not dry)
        self.assertEqual(self.preview(owner)["text"], "limit 160")
        self.assertFalse(self.w.request("check", ref=owner)["broken_links"])
        self.assertEqual(self.w.read(owner)["text"], f"160 per day [[{target}|signed]]")

    def test_short_values_can_also_occur_in_the_opaque_citation_address(self):
        raw = self.note("reference", "source")
        # A UUID can contain the entire replacement needle. Generate real collisions.
        for length in (1, 3, 8, 24):
            needle = raw.rsplit("/", 1)[-1][:length]
            old = f"{needle} per day"
            owner = self.note(f"{old} [[{raw}#L1]]")
            before = self.w.read(owner)
            for dry in (True, False):
                op = dict(op="edit", ref=owner, before=needle, after="new")
                reply = self.w.batch([op], dry_run=dry, validate_links=True)
                self.assertFalse(reply["committed"])
                self.assertEqual(reply["items"][0]["reason"], "ambiguous")
                self.assertEqual(self.w.read(owner), before)
            self.edit(owner, old, "new per day")
            self.assertEqual(self.w.read(owner)["text"], f"new per day [[{raw}#L1]]")

    def test_read_search_and_codex_hook_notice_only_delivered_sources(self):
        a, b = [self.note(x, "source") for x in ("proof", "hidden")]
        page = self.note(f"claim [[{a}#L1]] [[{b}]]")
        opts = dict(query="claim", format="grouped", ref=page, linked_chars=5)
        direct = self.w.read(page, session="read", linked_chars=5)["linked"]
        self.assertEqual(self.w.search(**opts, session="search")["groups"][0]["hits"][0]["linked"], direct)
        self.w.request("search", **opts, default_session="cli")
        result = call_tool(self.root, "wiki_search", opts)
        self.assertEqual([r["ref"] for r in result["_meta"]["wiki-notes"]], [a])
        hook = Path(__file__).parent / "codex/session_start.py"
        event = dict(hook_event_name="PostToolUse", session_id="check", cwd=str(self.root),
                     tool_name="mcp__wiki_notes__wiki_search", tool_response=result)
        subprocess.run([sys.executable, "-B", hook], input=json.dumps(event), capture_output=True,
                       text=True, check=True)
        for ref in (a, b, page):
            self.edit(ref, self.w.read(ref, structured=True)["text"], "revised")
        for session in ("read", "search", "cli", "codex:check"):
            changes = self.w.request("context", session=session)["changes"]
            self.assertEqual({r["ref"] for r in changes}, {a, page} if session == "read" else {a})

    def test_no_notification_for_other_project_or_undelivered_text(self):
        external = WikiNotes(self.root, "peer")
        ref = external.request("create", text="value")["ref"]
        for w in (self.w, external):
            w.request("create", text=f"entry [[{ref}]]")
        self.w.request("search", query="entry", project="peer", default_session="cli",
                       format="grouped", linked_chars=10)
        self.w.request("search", query="entry", session="cli", format="grouped", linked_chars=10)
        external.request("edit", ref=ref, before="value", after="updated")
        for w in (self.w, external):
            self.assertEqual(w.request("context", session="cli")["changes"], [])

    def test_repeat_confirmation_does_not_change_an_already_current_binding(self):
        raw = self.note("one", "source")
        owner = self.note(f"see [[{raw}#L1]]")
        confirm = dict(op="confirm_citation", ref=owner, target=raw+"#L1", expected_revision=1, target_revision=1)
        for _ in range(3):
            result = self.w.batch([confirm], validate_links=True)
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["items"][0]["revision"], 1)
        self.edit(raw, "one", "two")
        confirm["target_revision"] = 2
        later = dict(op="edit", ref=raw, before="two", after="three")
        for dry in (True, False):
            result = self.w.batch([confirm, later], dry_run=dry, validate_links=True)
            self.assertFalse(result["ok"], result)
            self.assertEqual(self.w.read(raw), "two")
            self.assertEqual(self.preview(owner)["reason"], "changed_citation")
