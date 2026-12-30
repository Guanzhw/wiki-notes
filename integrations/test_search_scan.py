"""A short circuit in a single term must match exhaustive multi-term scanning."""

from itertools import product
from pathlib import Path
import tempfile
import unittest

from plugin import WikiNotes


class LiteralScan(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.w = WikiNotes(self.root, "proj 🍏/#")
        self.ascii = self.w.request("create", text="old\n" + "same queue\n" * 50)["ref"]
        for title in ("other", "same queue"):
            self.w.request(
                "create",
                title=title,
                kind="source",
                text="# Beginning\r\n" + ("same queue β\nStraße\nßß\n" * 7) + "\n# end\nsame queue\r" + title,
            )
        self.last = self.w.request("create", title="same", text="same queue\nßß\n")["ref"]

    def test_limits_and_aliases_match_full_scan(self):
        for term, limit, mode, opts in product(
            ("same", "queue", "STRASSE", "ße\nß", "β", "S", "no match"),
            (1, 7),
            ("passages", "grouped"),
            ({}, {"section": "Beginning"}, {"line_contains": "β"}, {"start_line": 3, "end_line": 14}),
        ):
            options = dict(opts, limit=limit, format=mode, context_lines=2, snippet_chars=11)
            single = self.w.search(term, **options)
            exhaustive = self.w.search(queries=[term, "absent-extra-needle"], **options)
            self.assertEqual(single["groups"][0], exhaustive["groups"][0])
            if single["next_cursor"]:
                again = self.w.search(term, cursor=single["next_cursor"], **options)
                full = self.w.search(
                    queries=[term, "absent-extra-needle"], cursor=exhaustive["next_cursor"], **options
                )
                self.assertEqual(again["groups"][0], full["groups"][0])

    def test_paging_sees_later_high_ranked_refs_and_immediate_changes(self):
        def pages():
            rows = []
            args = dict(format="grouped", limit=7)
            while True:
                result = self.w.search("same", **args)
                rows.extend((hit["ref"], hit["line_range"]) for hit in result["groups"][0]["hits"])
                if not result["has_more"]:
                    return rows
                args["cursor"] = result["next_cursor"]

        rows = pages()
        self.assertEqual(rows[0], (self.last, [1, 1]))
        self.assertEqual(
            [bounds for ref, bounds in rows if ref == self.ascii], [[i, i] for i in range(2, 52)]
        )
        self.w.request("edit", ref=self.ascii, before="same queue\n" * 50, after="new page 🐳")
        self.assertFalse(any(ref == self.ascii for ref, _ in pages()))
        self.assertEqual(self.w.search("new page", format="refs"), [self.ascii])
        self.w.request("delete", ref=self.ascii)
        self.assertEqual(self.w.search("new page", format="refs"), [])
