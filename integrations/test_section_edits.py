"""Scoped replacements resolve to original byte ranges before the single write."""

from concurrent.futures import ProcessPoolExecutor
from itertools import permutations, product
import multiprocessing
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from integrations.mcp_server import call_tool
from plugin import WikiNotes
from plugin.ranges import Sections, bounds


def concurrent_edit(root, ref, heading):
    w = WikiNotes(root, "lab")
    return w.request("edit", ref=ref, section=heading, before="pending", after=heading, expected_revision=1)


class SectionEdits(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, WIKI_NOTES_STORE=str(self.root), WIKI_NOTES_PROJECT="lab"))
        self.w = WikiNotes(self.root, "lab")

    def test_mixed_line_endings_and_repeated_blocks_preserve_other_bytes(self):
        words = ["春", "Summer", "Été"]
        for eol, order in product(("\n", "\r\n", "\r", "\v", "\x85", "\u2028"), permutations(words)):
            block = eol.join(["旧🌲", "中", "尾"])
            parts = [f"  ## {word} ###\r\n{block}" for word in words]
            old = "序\n~~~\n## 春\n~~~\r" + "\r\n".join(parts)
            ref = self.w.request("create", text=old)["ref"]
            edits = []
            for word in order:
                got = self.w.read(ref, section=word)["text"]
                edits.append(
                    dict(
                        section=" " + word.swapcase() + " ",
                        before=got.split("\n", 1)[1],
                        after=f"新{word}\n原始",
                    )
                )
            result = self.w.request("edit", ref=ref, edits=edits)
            self.assertEqual(result["revision"], 2)
            expected = old
            for word in words:
                expected = expected.replace(block, f"新{word}\n原始", 1)
            self.assertEqual(self.w.read(ref)["text"], expected)

    def test_ranges_match_read_for_every_heading_depth_pair_and_nested_code(self):
        for first, second, fence in product(range(1, 7), range(1, 7), ("~~~", "\x60\x60\x60")):
            text = f"intro\n{'#' * first} A\r\nα\n{fence}\n# A\n# B\n{fence}\r\n{'#' * second} B\nβ\r# C\n"
            index = Sections(text)
            for name in ("A", "B", "C"):
                a, b = index.spans[name.casefold()]
                lines = text.splitlines()
                i, j = bounds(lines, {"section": name})
                self.assertEqual(index.text[a:b], "\n".join(lines[i:j]))
                self.assertEqual(text[index.original(a) : index.original(b)].splitlines(), lines[i:j])

    def test_ambiguous_absent_overlap_or_cross_boundary_never_partially_applies(self):
        original = "# A\none\n## Inner\nold old\n# B\ntwo\n# C\nthree\n# c\nfour\n"
        ref = self.w.request("create", text=original)["ref"]
        cases = [
            ("missing_section", "missing", "two"),
            ("ambiguous_section", "C", "three"),
            ("missing", "A", "two"),
            ("ambiguous", "A", "old"),
            ("missing", "A", "old\n# B"),
            ("missing", "Inner", "one"),
            ("overlap", "A", "one\n## Inner"),
        ]
        for reason, section, before in cases:
            edits = [
                dict(section="A", before="one", after="done"),
                dict(section=section, before=before, after="new"),
            ]
            for pair in (edits, edits[::-1]):
                bad = self.w.batch(
                    [dict(op="create", text="uncommitted"), dict(op="edit", ref=ref, edits=pair)]
                )
                self.assertFalse(bad["committed"])
                self.assertEqual(bad["items"][1]["reason"], reason)
                self.assertEqual(self.w.read(ref)["text"], original)
                self.assertEqual(self.w.search("uncommitted"), [])
        for section in ("", "  ", 1, None, {}):
            with self.assertRaises(ValueError):
                self.w.request("edit", ref=ref, section=section, before="one", after="new")
        with self.assertRaises(ValueError):
            self.w.request("edit", ref=ref, field="title", section="A", before="A", after="B")
        self.assertEqual(self.w.read(ref)["revision"], 1)

    def test_batch_link_checks_preview_replay_and_recovery(self):
        original = "# A\npending\n# B\npending"
        ref = self.w.request("create", text=original)["ref"]
        source = self.w.request("create", kind="source", text="proof")["ref"]

        def manifest(link):
            return [
                dict(
                    op="edit",
                    ref=ref,
                    section="A",
                    expected_revision=1,
                    edits=[
                        dict(before="pending", after=link),
                        dict(section="B", before="pending", after="skipped"),
                    ],
                )
            ]

        broken = self.w.batch(manifest("[[missing]]"), validate_links=True)
        self.assertFalse(broken["committed"])
        args = dict(
            operations=manifest(f"[[{source}#L1]]"),
            validate_links=True,
            return_undo=True,
            idempotency_key="scoped",
        )
        preview = self.w.batch(**args, dry_run=True)
        self.assertIn("+skipped", preview["items"][0]["diff"])
        self.assertEqual(self.w.read(ref)["text"], original)
        success = self.w.batch(**args)
        self.assertTrue(success["committed"])
        self.assertTrue(self.w.batch(**args)["replayed"])
        result = self.w.read(ref, linked_chars=50)
        self.assertEqual(result["linked"][0]["text"], "proof")
        self.assertEqual(result["revision"], 2)
        self.assertTrue(self.w.batch(**success["undo"])["committed"])
        self.assertEqual(self.w.read(ref)["text"], original)

    def test_mcp_and_independent_competing_writers(self):
        ref = self.w.request("create", text="# A\npending\n# B\npending")["ref"]
        with ProcessPoolExecutor(max_workers=2, mp_context=multiprocessing.get_context("spawn")) as pool:
            jobs = [pool.submit(concurrent_edit, self.root, ref, heading) for heading in ("A", "B")]
            outcomes = [job.result() for job in jobs]
        self.assertEqual(sum(bool(r.get("conflict")) for r in outcomes), 1)
        row = self.w.read(ref)
        self.assertEqual((row["revision"], row["text"].count("pending")), (2, 1))
        heading = "B" if "B\npending" in row["text"] else "A"
        result = call_tool(
            self.root,
            "wiki_edit",
            dict(ref=ref, section=heading, before="pending", after="ok", expected_revision=2),
        )
        self.assertFalse(result["isError"])
        self.assertEqual(self.w.read(ref)["revision"], 3)
