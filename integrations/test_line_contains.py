"""A qualifier must match the same passage before ranking, paging or clipping."""
import base64
from pathlib import Path
import tempfile
import unittest

from plugin import WikiNotes


class QualifiedSearch(unittest.TestCase):
    def setUp(self):
        self.store = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.w = WikiNotes(self.store, "lab")

    def test_advice_corrections_and_missing_evidence(self):
        for offset in (0, 3, 10):
            lines = ["# terms", "suggestion: deadline 8", "owner: no deadline yet",
                     "owner: deadline updated to 10", "suggestion: Friday", "owner: " + "x"*offset + " deadline 12"]
            ref = self.w.request("create", text="\n".join(lines), title="owner: Friday")["ref"]
            args = dict(ref=ref, queries=["deadline", "Friday", "DEADLINE"], line_contains="OWNER:",
                        snippet_chars=8, context_lines=1)
            for fmt in ("passages", "grouped"):
                for limit in (1, 2, 6):
                    pages = [[], [], []]
                    cursor = {}
                    while True:
                        r = self.w.search(**args, format=fmt, limit=limit, **cursor)
                        for hits, group in zip(pages, r["groups"], strict=True):
                            hits.extend(h["line_range"][0] for h in group["hits"])
                        if not r["has_more"]:
                            break
                        cursor = {"cursor": r["next_cursor"]}
                        with self.assertRaises(ValueError):
                            self.w.search(**{**args, "line_contains":"suggestion:"}, format=fmt, **cursor)
                    self.assertEqual(pages, [[3, 4, 6], [], [3, 4, 6]])
            self.assertEqual(self.w.search("Friday", ref=ref, line_contains="owner:"), [])
            self.assertTrue(self.w.search("Friday", ref=ref))

    def test_source_attachment_transcript_and_unicode(self):
        raw = "other: 8€\nStraße: 9€\nother: 10€"
        asset = dict(filename="data.bin", base64="YQ==")
        self.w.batch([dict(op="create", kind="source", text=raw),
                      dict(op="create", attachment=asset, search_text=raw),
                      dict(op="create", attachment=dict(filename="x.txt",
                           base64=base64.b64encode(raw.encode()).decode()))])
        for fmt in ("passages", "grouped"):
            hits = self.w.search("€", line_contains="STRASSE", format=fmt)["groups"][0]["hits"]
            self.assertEqual([h["snippet"] for h in hits], ["Straße: 9€"]*3)
            self.assertTrue(all(h["line_range"] == [2,2] for h in hits))
        for bad in ("", None, False, []):
            with self.assertRaises(ValueError):
                self.w.search("€", line_contains=bad)
