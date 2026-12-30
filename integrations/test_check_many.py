"""Shared scans must agree with separate checks on all available starting points."""

from collections import Counter
import os
from pathlib import Path
import random
import tempfile
import unittest
from unittest.mock import patch

from integrations.mcp_server import call_tool
from plugin import WikiNotes
from plugin.store import Project
from plugin.wiki_notes import GARDENER_REF, resolve


class CheckMany(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, WIKI_NOTES_STORE=str(self.root), WIKI_NOTES_PROJECT="lab"))
        self.w = WikiNotes(self.root, "lab")

    def create(self, text, **props):
        return self.w.request("create", text=text, **props)["ref"]

    def check(self, refs, **opts):
        return self.w.request("check", refs=refs, **opts)["items"]

    def test_projection_of_all_three_reports_and_mixed_input(self):
        a = self.create("source\nbody", kind="source")
        b = self.create("source\nbody")
        duplicate = self.create("source\nbody")
        c = self.create(f"[[{a}#L1]] [[{a}#L1]]\n[[{b}]]\n[[wiki://other/note]]\n[[missing]]\n[[bad]")
        self.w.request("edit", ref=a, before="source", after="edited")
        self.w.request("edit", ref="INDEX", before="", after=f"see [[{c}]]")
        rel = resolve(b, "lab")[1]
        refs = [a, b, duplicate, c, "INDEX", b, f"[[{rel}#L1|label]]"]
        for opts in ({}, {"backlinks_only": True}, {"impact_depth": 3}):
            rows = self.check(refs, **opts)
            self.assertEqual(rows[1], rows[-1])
            self.assertEqual(rows[1], rows[-2])
            for ref, row in zip(refs, rows, strict=True):
                self.assertTrue(row.pop("ok"))
                self.assertEqual(row.pop("revision"), self.w.read(row["ref"], structured=True)["revision"])
                row.pop("ref")
                for edge in row.get("backlinks", row.get("impacted", [])):
                    actual = self.w.read(edge["ref"], structured=True)
                    self.assertEqual(edge["revision"], actual["revision"])
                # Each duplicate can share the same immutable result.
                filtered = {**row}
                field = "backlinks" if "backlinks" in row else "impacted"
                filtered[field] = [
                    {k: v for k, v in edge.items() if k != "revision"} for edge in row[field]
                ]
                self.assertEqual(filtered, self.w.request("check", ref=ref, **opts))

    def test_shortest_distances_for_generated_graphs_and_deleted_roots(self):
        rng = random.Random(579)
        for size in (3, 6, 11, 17):
            refs = [self.create(f"start {i}") for i in range(size)]
            graph = {}
            for i, ref in enumerate(refs):
                targets = [refs[(i + 1) % size], ref, refs[(i + 1) % size]]
                targets.extend(rng.choices(refs, k=rng.randrange(size)))
                graph[ref] = targets
                self.w.request(
                    "edit", ref=ref, before=f"start {i}", after="\n".join(f"[[{t}]]" for t in targets)
                )
            deleted = refs.pop(rng.randrange(size))
            self.w.delete(deleted)
            del graph[deleted]
            queries = [*refs, deleted, deleted]
            for limit in (1, 2, 3, size + 1):
                results = self.check(queries, impact_depth=limit)
                self.assertEqual(len(results), len(queries))
                for root, row in zip(queries, results, strict=True):
                    self.assertEqual((row["ref"], row["ok"]), (root, root != deleted))
                    if root == deleted:
                        self.assertEqual((row["error"], row["revision"]), ("missing_target", None))
                    dist = {root: 0}
                    for step in range(1, limit + 1):
                        before = set(dist)
                        for ref in refs:
                            if before.intersection(graph[ref]):
                                dist.setdefault(ref, step)
                    edges = row["impacted"]
                    self.assertEqual(len(edges), len(dist) - 1)
                    self.assertEqual(
                        {e["ref"]: e["depth"] for e in edges}, {k: v for k, v in dist.items() if k != root}
                    )
                    for edge in edges:
                        self.assertEqual(edge["revision"], 2)
                        self.assertEqual(dist[edge["via"]], edge["depth"] - 1)
                        self.assertEqual(graph[edge["ref"]][edge["line"] - 1], edge["via"])
                        self.assertEqual(edge["snippet"], f"[[{edge['via']}]]")
            for ref in refs:
                self.w.delete(ref)

    def test_missing_root_reports_live_edges_without_following_external_references(self):
        root = self.create("removed")
        a = self.create(f"[[{root}]] [[{root}#L1]]")
        b = self.create(f"[[{a}]]\n[[wiki://other/ghost]]\n```\n[[{root}]]\n```")
        self.w.delete(root)
        with self.assertRaises(ValueError):
            self.w.request("check", ref=root)
        local = self.check([root, a])
        self.assertEqual([e["ref"] for e in local[0]["backlinks"]], [a, a])
        self.assertEqual(len(local[1]["broken_links"]), 2)
        refs = [root, "wiki://other/ghost", a, "../up", GARDENER_REF, "source-archive/catalog.md", root]
        reply = call_tool(self.root, "wiki_check", dict(refs=refs, impact_depth=3))
        self.assertFalse(reply["isError"])
        rows = reply["structuredContent"]["items"]
        self.assertEqual([r["ok"] for r in rows], [False, False, True, False, False, False, False])
        self.assertEqual([e["ref"] for e in rows[0]["impacted"]], [a, b])
        self.assertEqual(rows[0], rows[-1])
        for index in (1, 3, 4, 5):
            self.assertNotIn("impacted", rows[index])
        self.w.request("edit", ref=a, before=f"[[{root}]] [[{root}#L1]]", after="resolved")
        self.assertEqual(self.check([root], impact_depth=2)[0]["impacted"], [])

    def test_one_scan_per_snapshot_without_media(self):
        root = self.create("a")
        second = self.create("b")
        a = self.create(f"[[{root}]] [[{second}]]")
        self.create(f"[[{a}]]")
        media = self.w.request("create", attachment=dict(filename="x.pdf", base64="AA=="))["ref"]
        before = Project.body
        calls = Counter()

        def counted(project, row):
            self.assertFalse(row["media_type"])
            calls[row["id"]] += 1
            return before(project, row)

        with patch.object(Project, "body", counted):
            for opts in (dict(backlinks_only=True), dict(impact_depth=3)):
                calls.clear()
                self.check([root, second, a, media, *[root] * 8], **opts)
                self.assertEqual(list(calls.values()), [1] * 5)

    def test_input_and_selected_project(self):
        other = WikiNotes(self.root, "other")
        ref = other.request("create", text="elsewhere")["ref"]
        self.assertFalse(self.check([ref])[0]["ok"])
        self.assertTrue(self.check([ref], project="other")[0]["ok"])
        for invalid in (None, "one", [], [False], [{}], [None]):
            with self.assertRaises(ValueError):
                self.check(invalid)
        with self.assertRaises(ValueError):
            self.check([ref], ref=ref)
