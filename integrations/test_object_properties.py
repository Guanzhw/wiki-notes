"""Reproducible generated cases for the public wiki-memory tool boundary."""
import base64
import os
from pathlib import Path
import random
import tempfile
import unittest
from unittest.mock import patch

from integrations.bridge import run_request


class MemoryProperties(unittest.TestCase):
    def test_references_edits_and_media_round_trips(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, WIKI_NOTES_STORE=tmp,
                                                               WIKI_NOTES_PROJECT="fixture"):
            def request(op, **fields):
                return run_request(Path(tmp), {"op": op, **fields})

            for seed in range(32):
                with self.subTest(seed=seed):
                    rng = random.Random(seed)
                    words = ["。", "缓存", "é", "🪶", " ", "#", "0"]
                    lines = ["".join(rng.choices(words, k=rng.randrange(1, 20)))
                             for _ in range(rng.randrange(2, 10))]
                    text = "\n".join(lines)
                    item = request("ingest", source=text)
                    archived = request("create", kind="source", text=text, title=f"原件 {seed}",
                                       description=f"fixture-{seed}.")
                    self.assertFalse(archived["created"])
                    self.assertEqual(archived["ref"], item["source_ref"])
                    labeled = request("search", kind="source", query=f"fixture-{seed}.")
                    self.assertEqual([hit["ref"] for hit in labeled], [archived["ref"]])
                    first, last = sorted(rng.choices(range(1, len(lines)+1), k=2))
                    self.assertEqual(request("read", ref=item["source_path"][:-3]), text)
                    self.assertEqual(request("read", ref=item["source_ref"]+f"#L{first}-L{last}"),
                                     "\n".join(lines[first-1:last]))

                    original = "LEFT " + text + " RIGHT"
                    ref = request("create", text=original)["ref"]
                    request("read", ref=ref, session="reader")
                    order = ["LEFT", "RIGHT"]
                    rng.shuffle(order)
                    for word in order:
                        request("edit", ref=ref, before=word, after=word.lower())
                    self.assertTrue(request("edit", ref=ref, before=order[0], after="stale")["conflict"])
                    changes = request("context", session="reader")["changes"]
                    self.assertEqual([(n["seen"], n["revision"]) for n in changes if n["ref"] == ref], [(1, 3)])
                    self.assertEqual(request("read", ref=ref)["text"], "left " + text + " right")

                    data = rng.randbytes(rng.randrange(1, 512))
                    encoded = base64.b64encode(data).decode()
                    media = request("create", attachment={"base64": encoded, "filename": "sample.bin"})
                    body = request("read", ref=media["ref"], session="next")
                    self.assertEqual(base64.b64decode(body["data"]), data)
                    meta = request("read", ref=media["ref"], session="summary", delivery="description")
                    self.assertEqual(meta["representation"], "description")
                    self.assertNotIn("data", meta)
                    forwarded = request("read", ref=media["ref"], session="forwarded", delivery="host-files")
                    self.assertEqual(base64.b64decode(forwarded["data"]), data)
                    request("edit", ref=media["ref"], field="description", before="", after=text)
                    self.assertFalse(request("context", session="summary")["changes"])
                    self.assertFalse(request("context", session="forwarded")["changes"])
