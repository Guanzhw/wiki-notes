"""A short snippet must give exactly the visible original columns of a full scan."""

from itertools import product
import re
import unittest
from unittest.mock import patch

from plugin.search import excerpt


def exhaustive(text, term, whole):
    lower = text.casefold()
    owners = [i for i, letter in enumerate(text, 1) for _ in letter.casefold()]
    if whole and not all(c in "京茶𠀋あ" for c in term):
        separated = re.sub("[京茶𠀋あ]", " ", lower)
        offsets = [m.start() for m in re.finditer(r"[^\W_]+", separated) if m[0] == term]
    else:
        offsets = [i for i in range(len(lower)) if lower.startswith(term, i)]
    return sorted(set(owners[i] for i in offsets))


class ColumnWindows(unittest.TestCase):
    def test_bounded_equals_unbounded_at_every_visible_original_position(self):
        words = ["s", "ss", "sss", "f", "ff", "i", "京", "京京", "茶𠀋", "あ", "ab", "é", "e", "x"]
        samples = ["ß", "sß", "S", "İ", "ﬀ", "京京京", "𠀋", "ab", "茶", "あ", "é", "e\u0301", "!", " x "]
        for a, b in product(samples, repeat=2):
            text = a + b + "_" + b + a
            for whole, term in product((False, True), words):
                self.check_entry(text, term, whole)
        for term in ["s\ns", "ss\nss", "s\nss", "s\n", "\n", "s\nss\ns"]:
            self.check_entry("ß\nß\nß\nß", term, False)

    def check_entry(self, text, term, whole):
        context = "σ\n" + text + "\nß"
        entry = dict(snippet=text, context=context, _prefix=2)
        if whole:
            entry["anchor"] = term
        full = exhaustive(text, term, whole)
        self.assertEqual(excerpt(entry, term, None)["columns"], full, (text, term))
        if not full:
            return
        for limit in range(1, len(text) + 4):
            hit = excerpt(entry, term, limit)
            left = full[0] - 1 - max(0, limit - len(term)) // 2
            start = max(0, min(len(text) - limit, left))
            first = max(0, min(len(context) - limit, left + 2))
            self.assertEqual(hit["columns"], [i for i in full if start < i <= start + limit])
            self.assertEqual(hit["snippet_offset"], start)
            self.assertEqual(hit["snippet"], text[start : start + limit])
            self.assertEqual(hit["context"], context[first : first + limit])
            self.assertEqual(hit["truncated"], limit < len(context))
        self.assertEqual(entry["_prefix"], 2)

    def test_dense_tail_not_consumed_for_budget(self):
        for char, term in (("s", "s"), ("ß", "s"), ("ﬀ", "f"), ("京", "京")):
            text = char * 512
            for budget in (1, 2, 3, 5, 30, 160):

                def starts(*_):
                    yield from range(budget * len(char.casefold()))
                    self.fail("enumerated positions beyond the display budget")

                with patch("plugin.search.anchor_starts", starts):
                    hit = excerpt(dict(context=text, snippet=text), term, budget)
                self.assertEqual(hit["columns"], list(range(1, budget + 1)))
