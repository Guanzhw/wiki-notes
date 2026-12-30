"""A shared text budget applies after selection, without credit for unseen data."""

from itertools import product
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from integrations.mcp_server import call_tool
from plugin import WikiNotes
from plugin.ranges import shares
from plugin.store import Project, project_digest


def rotate(demands, budget):
    out = [0] * len(demands)
    for _ in range(max(demands, default=0)):
        for i, n in enumerate(demands):
            if budget and out[i] < n:
                out[i] += 1
                budget -= 1
    return out


class Budget(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, WIKI_NOTES_STORE=str(self.root), WIKI_NOTES_PROJECT="lab"))
        self.wiki = WikiNotes(self.root, "lab")

    def test_all_small_vectors_match_round_robin(self):
        for length in range(6):
            for sizes in product(range(5), repeat=length):
                for total in range(sum(sizes) + 2):
                    self.assertEqual(shares(sizes, total), rotate(sizes, total), (sizes, total))
        self.assertEqual(shares([10**30, 1, 10**20], 10**14), [5 * 10**13, 1, 5 * 10**13 - 1])

    def test_resume_changing_budgets_reordering_partial_and_deferred_windows(self):
        a = self.wiki.request("create", text="# 核验\r\n第🍏一\r\n第🌲二\n# end")["ref"]
        b = WikiNotes(self.root, "second").request("create", kind="source", text="d\r\ne\nf")["ref"]
        refs = [dict(ref=a, section="核验"), dict(ref=b, max_chars=2), a + "#L2", b, "INDEX.md"]
        for total in range(1, 26):
            todo = list(enumerate(refs))
            texts = [""] * len(todo)
            while todo:
                children = [item for _, item in todo]
                rows = self.wiki.read(
                    refs=children + ["unknown", {"ref": a, "section": "x"}],
                    total_chars=total,
                    format="report",
                )["items"]
                self.assertFalse(any(row["ok"] for row in rows[-2:]))
                self.assertTrue(all(row["ok"] for row in rows[:-2]))
                self.assertLessEqual(sum(len(row["text"]) for row in rows[:-2]), total)
                later = []
                for (i, _), row in zip(todo, rows[:-2], strict=True):
                    if i == 1:
                        self.assertLessEqual(len(row["text"]), 2)
                    if row.get("deferred"):
                        self.assertIsNone(row["line_range"])
                    texts[i] += row["text"]
                    self.assertEqual(row["has_more"], bool(row["next_cursor"]))
                    if row["has_more"]:
                        later.append((i, dict(ref=row["ref"], cursor=row["next_cursor"])))
                self.assertTrue(not later or any(r["text"] for r in rows[:-2]))
                todo = later[::-1]
            self.assertEqual(texts, ["# 核验\n第🍏一\n第🌲二", "d\r\ne\nf", "第🍏一", "d\r\ne\nf", ""])

    def test_no_observation_or_link_when_deferred_and_no_stale_resume(self):
        w = self.wiki
        evidence = w.request("create", text="original")["ref"]
        text = f"[[{evidence}]]"
        a, b = [w.request("create", text=text)["ref"] for _ in range(2)]
        reply = call_tool(
            self.root,
            "wiki_read",
            dict(refs=[a, b], total_chars=1, linked_chars=100, session="test", format="report"),
        )
        first, last = reply["structuredContent"]["items"]
        self.assertEqual([r["ref"] for r in reply["_meta"]["wiki-notes"]], [a])
        self.assertEqual(first["text"], "[")
        self.assertTrue(last["deferred"])
        self.assertEqual(last["linked"], [])
        db = Project(self.root, "lab")
        with db.transaction() as tx:
            refs = [db.ref(r[0]) for r in tx.execute("SELECT id FROM observations WHERE session='test'")]
            self.assertEqual(refs, [a])
        resumed = w.read(b, cursor=last["next_cursor"])
        self.assertEqual(resumed["text"], text)
        self.assertEqual(resumed["linked"][0]["text"], "original")
        for row in first, last:
            w.request("edit", ref=row["ref"], before=text, after="updated")
            with self.assertRaisesRegex(ValueError, "Stale"):
                w.read(row["ref"], cursor=row["next_cursor"], total_chars=1)

    def test_aliases_share_one_snapshot_and_remainders_follow_request_order(self):
        w = self.wiki
        a = w.request("create", text="long text")["ref"]
        b = a.replace("wiki://lab/", "wiki://repo-" + project_digest("lab") + "/")
        for refs in ([a, b], [b, a]):
            rows = w.read(refs=refs, total_chars=5, session="alias")
            self.assertEqual([r["text"] for r in rows], ["lon", "lo"])
        for invalid in (0, -1, False, 1.5, "2", None):
            with self.assertRaisesRegex(ValueError, "total_chars"):
                w.read(a, total_chars=invalid)

    def test_report_budgets_text_separately_from_native_media(self):
        image = self.wiki.request("create", attachment=dict(filename="test.png", base64="AA=="))["ref"]
        source = self.wiki.request("create", kind="source", text="original")["ref"]
        result = call_tool(self.root, "wiki_read", dict(refs=[image, source], total_chars=3, format="report"))
        self.assertEqual(result["structuredContent"]["items"][1]["text"], "ori")
        self.assertEqual(result["content"][1]["data"], "AA==")
        single = call_tool(self.root, "wiki_read", dict(ref=source, total_chars=3))
        self.assertIn("next_cursor", single["content"][0]["text"])
        self.assertEqual(single["structuredContent"]["items"][0]["text"], "ori")
