"""One cap per visible citation, inside the root or query budget."""

from itertools import product
from pathlib import Path
import tempfile
import unittest

from plugin import WikiNotes


class Preview(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.wiki = WikiNotes(self.root, "lab")

    def note(self, text):
        return self.wiki.request("create", text=text)["ref"]

    def test_selected_text_and_search_text_resume_under_every_split(self):
        original = "航程🪶\nText\r\n里程"
        title = "document\r\n"
        content = title + original + "\nEND"
        ref = self.note(content) + "#L2-L4"
        trans = (
            self.wiki.request(
                "create", attachment=dict(filename="raw.bin", base64="AA=="), search_text=content
            )["ref"]
            + "#search_text=L2-L4"
        )
        page = self.note(f"[[{ref}]] [[{ref}]] [[{trans}]]")
        expected = original.replace("\r\n", "\n")
        for n in range(1, len(expected) + 2):
            batch = self.wiki.read(
                refs=[dict(ref=page, linked_chars=100, max_link_chars=n), dict(ref=page, linked_chars=100)]
            )
            plain = batch[1]["linked"]
            self.assertEqual([r["text"] for r in plain], [expected] * 2)
            self.assertFalse(any("next_cursor" in r for r in plain))
            links = batch[0]["linked"]
            self.assertEqual([r["ref"] for r in links], [ref, trans])
            for item in links:
                self.assertEqual(item["text"], expected[:n])
                self.assertEqual(item["has_more"], "next_cursor" in item)
                text, row = item["text"], item
                while row.get("next_cursor"):
                    row = self.wiki.read(item["ref"], cursor=row["next_cursor"])
                    text += row["text"]
                self.assertEqual(text, expected)

    def test_budget_is_shared_by_hits_but_independent_between_queries(self):
        refs = [self.note(str(i) * 24) for i in range(3)]
        for query in ("X1", "X2"):
            self.note("\n".join(f"{query} [[{ref}]]" for ref in refs))
        for cap, budget, output in product((1, 5, 24, 25), (1, 4, 11, 18, 80), ("grouped", "passages")):
            groups = self.wiki.search(
                queries=["X1", "X2"], format=output, linked_chars=budget, max_link_chars=cap
            )["groups"]
            target = "".join((str(i) * 24)[:cap] for i in range(3))[:budget]
            for group in groups:
                rows = [item for hit in group["hits"] for item in hit["linked"]]
                self.assertEqual("".join(r["text"] for r in rows), target)
                for row in rows:
                    if row["has_more"]:
                        tail = self.wiki.read(row["ref"], cursor=row["next_cursor"], max_chars=24)
                        self.assertEqual(row["text"] + tail["text"], self.wiki.read(row["ref"])["text"])

    def test_hidden_edges_are_not_expanded_and_changed_lines_are_not_resumed(self):
        source = self.note("preface\ninitial\ntrailer")
        fragment = source + "#L2"
        middle = self.note("prefix " + f"[[{fragment}]]")
        page = self.note(f"[[{middle}]] [[{fragment}]]")
        opts = dict(linked_chars=500, link_depth=2, max_link_chars=2)
        a, b = self.wiki.read(page, **opts)["linked"]
        self.assertEqual([(r["depth"], r["via"]) for r in (a, b)], [(1, page)] * 2)
        self.assertEqual(len(self.wiki.read(self.note(f"[[{middle}]]"), **opts)["linked"]), 1)
        self.wiki.request("edit", ref=source, before="initial", after="new text")
        with self.assertRaisesRegex(ValueError, "Stale"):
            self.wiki.read(b["ref"], cursor=b["next_cursor"])
        warning = self.wiki.read(page, **opts)["linked"][1]
        self.assertEqual(warning["reason"], "changed_citation")
        self.assertFalse({"text", "next_cursor"} & warning.keys())

    def test_only_the_automatic_display_title_is_abbreviated(self):
        body = "长🍏" * 50
        src = self.wiki.request("create", kind="source", text=body)["ref"]
        page = self.note(f"[[{src}]]")
        for n in (1, 5, 99, 100, 150):
            row = self.wiki.read(page, linked_chars=150, max_link_chars=n)["linked"][0]
            self.assertEqual(row["title"], body[:n])
            self.assertEqual(row.get("title_truncated", False), n < len(body))
            self.assertEqual(self.wiki.read(page, linked_chars=5)["linked"][0]["title"], body)
            self.assertEqual(self.wiki.read(src, structured=True)["title"], body)
        self.wiki.request("edit", ref=src, field="title", before=body, after="手写标题")
        row = self.wiki.read(page, linked_chars=50, max_link_chars=1)["linked"][0]
        self.assertEqual(row["title"], "手写标题")
        self.assertNotIn("title_truncated", row)

    def test_invalid_caps(self):
        for opts in [
            dict(max_link_chars=1),
            *(dict(max_link_chars=x, linked_chars=1) for x in (None, False, 0, -1, "1")),
        ]:
            with self.assertRaises(ValueError):
                self.wiki.read("INDEX.md", **opts)
            with self.assertRaises(ValueError):
                self.wiki.search("x", format="passages", **opts)
