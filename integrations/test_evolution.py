"""Functional properties for the 0.4 series. All projects are temporary."""
import random
import tempfile
import unittest
from pathlib import Path

from plugin import WikiNotes


class Evolution(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.w = WikiNotes(self.root, "lab")

    def create(self, text, **fields):
        return self.w.request("create", text=text, **fields)["ref"]

    def edit(self, ref, old, new):
        result = self.w.request("edit", ref=ref, before=old, after=new)
        self.assertFalse(result.get("conflict"))

    def test_drift_does_not_deliver_changed_evidence_or_guess_an_ambiguous_move(self):
        rng = random.Random(401)
        for n in range(1, 9):
            evidence = "\n".join(f"证据 {n}/{j}" for j in range(n))
            text = f"前言\n{evidence}\n尾声"
            source = self.create(text, kind="source")
            topic = self.create(f"[[{source}#L2-L{n+1}|批文]]")
            def preview():
                return self.w.read(topic, linked_chars=500)["linked"][0]
            self.assertEqual(preview()["text"], evidence)
            offset = rng.randrange(1, 9)
            moved = "干扰\n" * offset + text
            self.edit(source, text, moved)
            self.edit(topic, "批文", "新标签")
            hint = preview()
            self.assertNotIn("text", hint)
            self.assertEqual(hint["reason"], "moved")
            self.assertEqual(self.w.read(hint["suggested_ref"]), evidence)
            self.assertEqual(self.w.request("check", ref=topic)["broken_links"][0]["suggested_ref"],
                             hint["suggested_ref"])
            self.edit(source, moved, moved+"\n"+evidence)
            self.assertEqual(preview()["reason"], "ambiguous_citation")
            self.assertNotIn("suggested_ref", preview())
            self.edit(source, moved+"\n"+evidence, moved.replace("证据", "替换"))
            self.assertEqual(preview()["reason"], "changed_citation")
            self.edit(source, moved.replace("证据", "替换"), text)
            self.assertEqual(preview()["text"], evidence)

    def test_strict_batch_is_atomic_and_checks_final_destinations(self):
        for bad in ("[[{{ref:guide}}]", "[[name]]", "[[{{ref:guide}}#L2]]", "[[]]"):
            manifest = [dict(op="create", alias="guide", text="guide"),
                        dict(op="edit", ref="INDEX.md", before="", after=bad)]
            for dry in (True, False):
                result = self.w.batch(manifest, validate_links=True, dry_run=dry, idempotency_key="retry")
                self.assertFalse(result["committed"])
                self.assertEqual([x["error"] for x in result["items"]], ["rolled_back", "invalid_link"])
                self.assertEqual(len(self.w.list_files()), 1)
                self.assertEqual(self.w.read("INDEX.md")["text"], "")
        manifest[1]["after"] = "`[[bad]]` [[{{ref:guide}}#L1|label]]"
        result = self.w.batch(manifest, validate_links=True, idempotency_key="retry")
        self.assertTrue(result["committed"])
        self.assertTrue(self.w.batch(manifest, validate_links=True, idempotency_key="retry")["replayed"])
        with self.assertRaises(ValueError):
            self.w.batch(manifest, idempotency_key="retry")
        ref = result["items"][0]["ref"]
        delete = dict(op="delete", ref=ref)
        self.assertFalse(self.w.batch([delete], validate_links=True)["committed"])
        self.assertTrue(self.w.batch([delete, dict(op="delete", ref="INDEX.md")], validate_links=True)["ok"])
        self.edit("INDEX.md", "", "[[bad]")
        self.assertEqual(self.w.request("check")["broken_links"][0]["reason"], "malformed")

    def test_a_citation_crossing_a_cursor_is_emitted_on_completion_once(self):
        source = self.create("A\nB\n未选", kind="source")
        first = f"[[{source}#L1|🍀]]"
        second = f"[[{source}#L2]]"
        for eol in ["\r\n", "\n", "\u2028"]:
            full = eol.join(["# 例", f"🍁{first}", "`[[absent]]`", second, "# 后", "尾"])
            root = self.create(full)
            for opts, text in [({}, full), (dict(section="例"), "\n".join(full.splitlines()[:4]))]:
                for n in (1, 2, 17, 24, 40, len(first), len(first)+1, 2000):
                    current = self.w.read(root, max_chars=n, linked_chars=20, **opts)
                    seen, received = [], ""
                    while True:
                        received += current["text"]
                        seen.extend(r["text"] for r in current["linked"])
                        self.assertEqual(seen, [s for s, ref in [("A", first), ("B", second)] if ref in received])
                        if not current["has_more"]:
                            break
                        current = self.w.read(root, cursor=current["next_cursor"], max_chars=max(2, n))
                    self.assertEqual(received, text)

    def test_reverse_breadth_first_uses_current_shortest_paths_in_cycles(self):
        root = self.create("证据", kind="source")
        a, b = [self.create(f"[[{root}]]", title=t) for t in ("first", "second")]
        c = self.create(f"[[{a}]] [[{b}]]")
        d = self.create(f"[[{c}]]")
        e = self.create(f"[[{b}]]")
        self.edit(a, f"[[{root}]]", f"[[{root}]] [[{d}]]")
        for n in range(1, 6):
            before = self.w.read(refs=self.w.list_files())
            report = self.w.request("check", ref=root, impact_depth=n)["impacted"]
            expected = [(a, 1), (b, 1), (c, 2), (e, 2), (d, 3)]
            self.assertEqual([(r["ref"], r["depth"]) for r in report], [x for x in expected if x[1]<=n])
            self.assertEqual(self.w.read(refs=self.w.list_files()), before)
            for r in report:
                self.assertEqual(r["snippet"], self.w.read(r["match_ref"])["text"])
                self.assertIn(r["via"], r["snippet"])
        self.w.delete(b)
        paths = self.w.request("check", ref=root, impact_depth=8)["impacted"]
        self.assertEqual([r["ref"] for r in paths], [a, c, d])
        for opts in (dict(impact_depth=1), dict(ref=a, impact_depth=0), dict(ref=b, impact_depth=2)):
            with self.assertRaises(ValueError):
                self.w.request("check", **opts)

    def test_grouped_link_previews_share_only_their_own_query_budget(self):
        a = self.create("A12345\nignored", kind="source")
        b = self.create("B2345")
        root = self.create(f"量规 [[{a}#L1]]\n量规 [[{b}]]\n```\n量规 [[{a}]]\n```")
        expected = ["A12345", "B2345"]
        args = dict(format="grouped", ref=root, queries=["量规", "量规", "nothing"])
        for n in range(1, 14):
            groups = self.w.search(**args, linked_chars=n)["groups"]
            self.assertEqual(groups[0], groups[1])
            self.assertFalse(groups[2]["hits"])
            values = [c["text"] for hit in groups[0]["hits"] for c in hit["linked"]]
            self.assertEqual("".join(values), "".join(expected)[:n])
            self.assertFalse(groups[0]["hits"][-1]["linked"])
            self.assertNotIn("_links", str(groups))
        self.edit(a, "A12345", "moved\nA12345")
        hit = self.w.search(**args, linked_chars=50)["groups"][0]["hits"][0]
        self.assertEqual(hit["linked"][0]["reason"], "moved")
        self.assertNotIn("text", hit["linked"][0])
        with self.assertRaises(ValueError):
            self.w.search(query="量规", linked_chars=30)

    def test_preview_merge_preserves_labels_locations_examples_and_identity(self):
        for i in range(4):
            payload = f"值 {i}\n二"
            keep, old = [self.create(payload, title=f"副本 {i}/{k}") for k in range(2)]
            live = f"🍎 [[{old}#L2|二]]\r\n[[{old}]]"
            code = f"\n`[[{old}]]`\n~~~\n[[{old}]]\n~~~"
            root = self.create(live+code)
            operation = dict(op="merge", ref=old, into=keep, expected_revision=1, into_revision=1)
            preview = self.w.batch([operation], dry_run=True)
            self.assertTrue(preview["ok"])
            self.assertIn("diff", preview["items"][0]["rewritten"][0])
            result = self.w.batch([operation, dict(op="delete", ref="missing")])
            self.assertFalse(result["committed"])
            self.assertEqual(self.w.read(root)["text"], live+code)
            self.assertFalse(self.w.batch([{**operation, "into_revision": 3}])["committed"])
            self.assertTrue(self.w.batch([operation], idempotency_key=str(i), validate_links=True)["committed"])
            self.assertTrue(self.w.batch([operation], idempotency_key=str(i), validate_links=True)["replayed"])
            self.assertEqual(self.w.read(root)["text"], live.replace(old, keep)+code)
            self.assertNotIn(old, self.w.list_files())
            self.assertEqual(self.w.read(keep)["text"], payload)
            self.assertEqual(self.w.read(root, linked_chars=8)["linked"][0]["text"], "二")

    def test_merge_never_edits_an_original_or_collapses_different_pages(self):
        old = self.create("same")
        keep = self.create("same")
        original = self.create(f"[[{old}]]", kind="source")
        for dest in (keep, original, self.create("different"), old):
            result = self.w.batch([dict(op="merge", ref=old, into=dest)])
            self.assertFalse(result["committed"])
            self.assertEqual(self.w.read(original), f"[[{old}]]")
            self.assertEqual(self.w.read(old)["text"], "same")

    def test_text_dedup_tracks_edits_deletions_and_digest_collisions(self):
        import hashlib
        from unittest.mock import patch
        from plugin.store import Project
        source = lambda text: self.create(text, kind="source")
        for n in range(5):
            old, new = f"行{n}\r\n下", f"行{n}\n下"
            a = source(old)
            b = source(new)
            self.assertNotEqual(a, b)
            self.edit(a, old, new)
            self.assertEqual(source(new), a)
            self.w.delete(a)
            self.assertEqual(source(new), b)
            self.assertNotEqual(source(old), a)
        project = Project(self.root, "lab")
        with project.transaction(write=True) as db:
            db.execute("UPDATE source_digest SET digest=?", (hashlib.sha256(b"new").digest(),))
        with patch.object(Project, "body", autospec=True, side_effect=Project.body) as read:
            fresh = source("new")
            self.assertEqual(source("new"), fresh)
            self.assertGreater(read.call_count, 1)
        self.assertEqual(self.w.read(fresh), "new")
        for dry in (True, False):
            result = self.w.batch([dict(op="create", kind="source", text="other"),
                                   dict(op="delete", ref="missing")], dry_run=dry)
            self.assertFalse(result["committed"])
        self.assertTrue(self.w.request("create", kind="source", text="other")["created"])

    def test_merge_checks_both_input_guards_even_when_the_conflict_names_the_destination(self):
        old, keep = [self.create("same", title=name) for name in ("copy", "keep")]
        op = dict(op="merge", ref=old, into=keep)
        for stale, field in [(old, "expected_revision"), (keep, "into_revision")]:
            for per_op in (False, True):
                guards = {old: 1, keep: 1}
                item = op.copy()
                if per_op:
                    item[field] = 2
                else:
                    guards[stale] = 2
                for dry in (True, False):
                    result = self.w.batch([item], expected_revision=guards, dry_run=dry)
                    self.assertFalse(result["committed"])
                    conflict, = result["items"]
                    self.assertTrue(conflict["conflict"])
                    self.assertEqual((conflict["ref"], conflict["revision"]), (stale, 1))
                    self.assertEqual(len(self.w.list_files()), 3)
        result = self.w.batch([op], expected_revision={old: 1, keep: 1})
        self.assertTrue(result["committed"])

    def test_strict_merge_includes_all_rewritten_pages_in_the_final_check(self):
        for i, error in enumerate(("out_of_range", "missing_target", "malformed")):
            old, keep = [self.create(str(i), title=t) for t in ("copy", "keep")]
            citation = f"[[{old}#L1|note]]"
            bad = [f"[[{old}#L2]]", "[[gone]]", "[[unfinished]"][i]
            text = citation + "\n" + bad
            holder = self.create(text)
            op = dict(op="merge", ref=old, into=keep)
            for dry in (True, False):
                result = self.w.batch([op], validate_links=True, dry_run=dry)
                self.assertFalse(result["ok"])
                item, = result["items"]
                self.assertEqual(item["error"], "invalid_link")
                issue, = item["link_errors"]
                self.assertEqual((issue["ref"], issue["reason"]), (holder, error))
                self.assertEqual(self.w.read(holder)["text"], text)
                self.assertIn(old, self.w.list_files())
            fix = dict(op="edit", ref=holder, before="\n"+bad.replace(old, keep), after="")
            self.assertTrue(self.w.batch([op, fix], validate_links=True)["committed"])
            self.assertEqual(self.w.read(holder)["text"], citation.replace(old, keep))
