"""Only selected objects contribute matches, ranking statistics and PDF extraction."""

from itertools import combinations, permutations
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from integrations.mcp_server import call_tool
from plugin import WikiNotes
from plugin.store import Project


class SearchRefs(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, WIKI_NOTES_STORE=str(self.root), WIKI_NOTES_PROJECT="lab"))
        self.w = WikiNotes(self.root, "lab")

    def add(self, **fields):
        return self.w.request("create", **fields)["ref"]

    def test_subset_is_one_ordered_set_not_independent_or_repeated_searches(self):
        refs = [self.add(title=f"item {i}", text=f"a {i}\r\n中文 a\nß {i} a") for i in range(4)]
        other = self.add(title="a", text="a " * 30)
        for n in range(1, 5):
            for subset in combinations(refs, n):
                for order in permutations(subset):
                    scope = [*order, f"[[{order[0]}#L2|again]]", order[-1].removeprefix("wiki://lab/")]
                    self.assertEqual(self.w.search("a", refs=scope, format="refs"), list(subset))
                args = dict(queries=["a", "ss", "a"], format="passages", limit=2)
                expected = self.w.search(**{**args, "limit": 100}, refs=list(subset))["groups"]
                groups = [[] for _ in expected]
                while True:
                    result = self.w.search(refs=scope, **args)
                    for rows, group in zip(groups, result["groups"], strict=True):
                        rows.extend(group["hits"])
                    if not result["has_more"]:
                        break
                    args["cursor"] = result["next_cursor"]
                    scope = list(reversed(subset))
                self.assertEqual(groups, [g["hits"] for g in expected])
                self.assertEqual(groups[0], groups[2])
                self.assertEqual(len(groups[0]), 3 * n)
                self.assertEqual(len(groups[1]), n)
                self.assertTrue(all(other not in h["match_ref"] for hits in groups for h in hits))
                with self.assertRaisesRegex(ValueError, "mismatched"):
                    self.w.search(**args, refs=[other, *scope])

    def test_terms_ranking_uses_only_selected_documents(self):
        a = self.add(text="red\nred\nblue")
        b = self.add(text="green red\nblue\nred")
        args = dict(query="red blue", format="grouped", match="terms", start_line=1)
        original = self.w.search(**args)["groups"]
        self.assertEqual(original[0]["hits"][0]["snippet"], "blue")
        self.add(text="blue\n" * 500)
        self.assertEqual(self.w.search(**args)["groups"][0]["hits"][0]["snippet"], "red")
        scoped = self.w.search(**args, refs=[b, a, a])["groups"]
        self.assertEqual(scoped, original)
        self.assertEqual(self.w.search(**args, ref=a), self.w.search(**args, refs=[a]))
        after = self.w.search(**args, refs=[a, b], limit=1)["next_cursor"]
        self.w.delete(b)
        with self.assertRaisesRegex(ValueError, "Stale"):
            self.w.search(**args, refs=[a, b], cursor=after)
        self.assertEqual(self.w.search(**args, ref=a), self.w.search(**args, refs=[a, b]))

    def test_filters_and_link_expansion_have_different_scope(self):
        c = self.add(text="other evidence")
        a = self.add(text=f"# start\nhere [[{c}]]\n# end\nhere", title="Target")
        b = self.add(text="here", title="Else")
        result = call_tool(
            self.root,
            "wiki_search",
            dict(
                refs=[b, a],
                query="here",
                title="target",
                section="start",
                format="passages",
                linked_chars=50,
            ),
        )
        self.assertFalse(result["isError"])
        (hit,) = result["structuredContent"]["groups"][0]["hits"]
        self.assertEqual(hit["match_ref"], a + "#L2")
        self.assertEqual(hit["linked"][0]["ref"], c)
        self.assertEqual([r["ref"] for r in result["_meta"]["wiki-notes"]], [c])

    def test_extracts_and_reuses_all_and_only_selected_pdfs(self):
        files = [self.add(attachment=dict(filename=f"{i}.pdf", base64="AA==")) for i in range(4)]
        transcript = self.add(
            attachment=dict(filename="report.bin", base64="AQ=="), search_text="appendix\npear"
        )
        args = dict(query="pear", refs=[files[1], files[3], files[1], transcript], format="grouped")
        with (
            patch("plugin.document_search.extract_pdf", return_value=("apple\fpear", None)) as extract,
            patch("plugin.documents.shutil.which", return_value=None),
            patch("plugin.documents.recover", side_effect=ImportError),
        ):
            hits = self.w.search(**args)["groups"][0]["hits"]
            self.assertEqual(
                [h["match_ref"] for h in hits],
                [files[1] + "#page=2", files[3] + "#page=2", transcript + "#search_text=L2"],
            )
            self.assertEqual(extract.call_count, 2)
            self.assertEqual(self.w.search(**args, physical_page=2)["groups"][0]["hits"], hits[:2])
            self.assertEqual(extract.call_count, 2)
            self.assertEqual(self.w.search(**args, attachments="refresh")["groups"][0]["hits"], hits)
            self.assertEqual(extract.call_count, 4)

    def test_large_sets_keep_order_when_sqlite_limits_parameters(self):
        refs = [self.add(text=f"v {i}") for i in range(10)]
        project = Project(self.root, "lab")
        selected = refs[1::2]
        keys = tuple(ref.split("lab/")[1] for ref in reversed(selected))
        with project.transaction() as db:
            db.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 3)
            self.assertEqual([project.ref(row["id"]) for row in project.search_rows(db, keys)], selected)
            self.assertEqual(list(project.search_rows(db, keys, media=True)), [])

    def test_scope_never_falls_back_to_entire_project(self):
        remote = WikiNotes(self.root, "remote").request("create", text="same")["ref"]
        local = self.add(text="same")
        for invalid in (
            None,
            [],
            "INDEX.md",
            [{}],
            [False],
            [local, None],
            [""],
            [local, remote],
            ["../escape"],
        ):
            with self.assertRaises((ValueError, TypeError)):
                self.w.search("same", refs=invalid)
        with self.assertRaisesRegex(ValueError, "ref or refs"):
            self.w.search("same", refs=[local], ref=local)
        self.assertEqual(self.w.search("same", refs=["absent"]), [])
        self.assertEqual(self.w.search("same", refs=[remote], project="remote", format="refs"), [remote])
