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
