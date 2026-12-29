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
