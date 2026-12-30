"""Replay the previous project's entire handoff chain, including its opaque cursors."""

import base64
import json
import sys
import unittest
from unittest.mock import patch

from plugin.ranges import decode_cursor
from research.v04 import replay


class Handoffs(unittest.TestCase):
    def test_100_handoffs_and_6_recoveries(self):
        old = replay.run("v0.5.0", "G")
        current = replay.run(".", "G")
        self.assertEqual((len(old), len(current)), (100, 100))
        changed = [i for i, (a, b) in enumerate(zip(old, current, strict=True), 1) if a != b]
        self.assertEqual(changed, [55, 60, 70, 83, 90, 100])
        original = replay.invoke
        checked = []

        def with_old_wire(wiki, call, session, arm):
            result = original(wiki, call, session, arm)
            if (
                call["tool"] != "wiki_search"
                or not isinstance(result, dict)
                or not result.get("next_cursor")
            ):
                return result
            # Reproduce the previous bytes from the full signature and offset.
            # Compare a real continuation with both formats before replacing any token.
            args = call["args"]
            for item in (result, *result["groups"]):
                token = item.get("next_cursor")
                if not token:
                    continue
                self.assertTrue(token.startswith("s1."))
                fields = decode_cursor(token, "search")
                raw = json.dumps(fields, separators=(",", ":")).encode()
                legacy = base64.urlsafe_b64encode(raw).decode()
                query = args.copy()
                if item is not result:
                    del query["queries"]
                    query["query"] = item["query"]
                self.assertEqual(
                    wiki.request("search", **query, cursor=legacy),
                    wiki.request("search", **query, cursor=token),
                )
                item["next_cursor"] = legacy
                checked.append(session)
            return result

        with patch.object(sys, "path", sys.path.copy()), patch.object(replay, "invoke", with_old_wire):
            self.assertEqual(list(replay.replay(replay.ROOT, "G")), old)
        self.assertEqual(len(checked), 13)
        self.assertEqual(set(checked), {f"pi:case-{step}" for step in changed})
        recoveries = replay.run("v0.5.0", "G", "--recover")
        self.assertEqual(len(recoveries), 6)
        self.assertEqual(replay.run(".", "G", "--recover"), recoveries)
