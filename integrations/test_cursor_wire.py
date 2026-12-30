"""Wire compatibility for opaque cursors across reading and searching."""

import base64
from itertools import product
import json
from pathlib import Path
import tempfile
import unittest

from plugin import WikiNotes
from plugin.ranges import decode_cursor, encode_cursor, fingerprint


def legacy(fields):
    return base64.urlsafe_b64encode(json.dumps(fields, separators=(",", ":")).encode()).decode()


class CursorWire(unittest.TestCase):
    def test_snapshot_offset_and_selection_round_trip(self):
        options = [
            {},
            {"section": "确认 🥝\nβ", "max_chars": 2},
            {"citation": True, "part": "L1-L5"},
            {"part": {"lines": [5, 8]}, "context_lines": 3},
            {"start_line": 1, "end_line": 5, "max_link_chars": 11, "linked_chars": 19, "link_depth": 2},
        ]
        for offset, kind, choice in product((0, 1, 100, 10**20), ("read", "search"), options):
            fields = dict(kind=kind, signature=fingerprint([offset, choice]), offset=offset)
            if kind == "read":
                fields["options"] = choice
            old, new = legacy(fields), encode_cursor(**fields)
            self.assertLess(len(new), len(old))
            for token in (old, new):
                self.assertEqual(fields, decode_cursor(token, kind))
                with self.assertRaises(ValueError):
                    decode_cursor(token, "search" if kind == "read" else "read")
                with self.assertRaises(ValueError):
                    decode_cursor(token[: len(token) // 2], kind)

    def test_both_formats_bind_read_selection_and_search_snapshot(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        w = WikiNotes(root, "lab")
        ref = w.request("create", text="# 笔记\n甲甲\n乙甲")["ref"]
        other = w.request("create", text="# 笔记\n甲甲\n乙甲")["ref"]
        args = dict(query="甲", format="passages", limit=1)
        read = w.read(ref, section="笔记", max_chars=1)["next_cursor"]
        search = w.search(**args)["next_cursor"]
        cursors = [
            (read, search),
            (legacy(decode_cursor(read, "read")), legacy(decode_cursor(search, "search"))),
        ]
        for r, s in cursors:
            with self.assertRaises(ValueError):
                w.read(other, cursor=r)
            with self.assertRaises(ValueError):
                w.read(ref, section="missing", cursor=r)
            self.assertEqual(w.read(ref, cursor=r)["text"], " ")
            self.assertEqual(w.search(**args, cursor=s)["groups"][0]["hits"][0]["snippet"], "乙甲")
        w.request("edit", ref=ref, before="乙甲", after="丙甲")
        for r, s in cursors:
            with self.assertRaisesRegex(ValueError, "Stale"):
                w.read(ref, cursor=r)
            with self.assertRaisesRegex(ValueError, "Stale"):
                w.search(**args, cursor=s)
