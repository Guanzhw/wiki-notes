"""Retention changes preserve exact selection bytes, CRLF positions and Markdown visibility."""

from itertools import product
from pathlib import Path
import random
import tempfile
import unittest

from plugin import WikiNotes
from plugin.ranges import citations, decode_cursor, fingerprint, selection_fingerprint


class WindowStorage(unittest.TestCase):
    def test_every_json_escape_and_multibyte_boundary_preserves_the_old_signature(self):
        params = ["wiki://lab/🌴", 22, {"part": {"lines": [3, 9]}, "section": '收件 "\\\n'}]
        chars = "".join(map(chr, range(128))) + "\u0085\u2028\u2029中🍊e\u0301"
        for n in (65535, 65536, 65537, 131072, 141211):
            for source in ("abc", chars, "💡", '"\\', "\x00\t\v\r\n"):
                text = (source * (n // len(source) + 1))[:n]
                self.assertEqual(selection_fingerprint(*params, text), fingerprint([*params, text]))
        for c in chars:
            text = "!" * 65535 + c + "\nleaf"
            self.assertEqual(selection_fingerprint(*params, text), fingerprint([*params, text]))

    def test_markdown_before_each_end_matches_whole_line_classification(self):
        quote = chr(96)
        link = "[[a|ok]]"
        examples = [
            "fake " + quote + link + " " + quote + " real " + link,
            "a " + link + " \\" + link + " " + link,
            link + "[[b]]" + link,
            quote * 2 + link + " " + quote + " x" + quote * 2 + " " + link,
            "open " + quote + " " + link,
        ]
        for text in examples:
            found = list(citations(text, with_end=True))
            for end in range(len(text) + 1):
                actual = list(citations(text, end=end))
                expected = [(n, dest) for close, n, dest in found if close <= end]
                self.assertEqual(actual, expected, (text, end))
                self.assertTrue(all(text[close - 2 : close] == "]]" for close, _, _ in found))

    def test_full_and_pooled_at_mixed_line_boundaries_and_resume(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        wiki = WikiNotes(root, "lab")
        rng = random.Random(25)
        target = wiki.request("create", text="leaf")["ref"]
        ref_link = f"[[{target}]]"
        endings = ["\r\n", "\r", "\n", "\v", "\f", "\x1c", "\u0085", "\u2029"]
        for i in range(8):
            head = "# H" + endings[i]
            text = (
                head
                + "".join(rng.choice(("a", "ß🍎", "", ref_link)) + rng.choice(endings) for _ in range(5))
                + "e\r\n\r\n"
            )
            ref = wiki.request("create", text=text)["ref"]
            for selection in ({}, dict(section="H"), dict(start_line=2, end_line=8)):
                whole = wiki.read(ref, **selection)["text"]
                for offset, size in product(
                    (0, 1, len(whole) - 1, rng.randrange(len(whole))), (1, 2, 4, 355)
                ):
                    args = dict(char_offset=offset, max_chars=size, linked_chars=40, **selection)
                    direct = wiki.read(ref, **args)
                    pooled = wiki.read(ref, **args, total_chars=size)
                    self.assertEqual(direct, pooled)
                    if direct["has_more"]:
                        resume = dict(cursor=direct["next_cursor"], max_chars=size + 1)
                        self.assertEqual(
                            wiki.read(ref, **resume), wiki.read(ref, **resume, total_chars=size + 1)
                        )

    def test_long_unicode_source_uses_the_full_snapshot_even_when_deferred(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        w = WikiNotes(root, "lab")
        source = ('字符a🍎\\x\t"|\n' * 6000) + "end"
        source *= 2
        ref = w.request("create", kind="source", text=source, title="large")["ref"]
        for offset in (0, 1, 65535, 65536, len(source) - 1):
            args = dict(ref=ref, char_offset=offset, expected_revision=1)
            _, row = w.read(refs=[ref, args], total_chars=1)
            self.assertTrue(row["deferred"])
            cursor = decode_cursor(row["next_cursor"], "read")
            self.assertEqual(
                cursor["signature"],
                fingerprint([ref, 1, {"char_offset": offset, "expected_revision": 1}, source]),
            )
            got = w.read(ref, cursor=row["next_cursor"], total_chars=17)
            self.assertEqual(got["text"], source[offset : offset + 17])
