import base64
from concurrent.futures import ThreadPoolExecutor
from itertools import permutations
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from integrations.bridge import run_request
from integrations.mcp_server import call_tool

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAABAAAAAQCAIAAACQkWg2AAAAFklEQVR4nGN4ZyxIEmIY1TCqYfhqAACLizIQZbQGJAAAAABJRU5ErkJggg==")


class ObjectTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, WIKI_NOTES_STORE=str(self.root / "library"), WIKI_NOTES_PROJECT="api")
        env.start()
        self.addCleanup(env.stop)

    def op(self, op, **args):
        return run_request(self.root, {"op": op, **args})

    def worker(self, req):
        reply = subprocess.run([sys.executable, "-B", str(Path(__file__).with_name("bridge.py")),
                                "--project-dir", str(self.root)], input=json.dumps(req)+"\n",
                               text=True, capture_output=True, check=True)
        data = json.loads(reply.stdout)
        self.assertTrue(data["ok"], data)
        return data["result"]

    def test_gardener_discovery_and_publication_from_empty_or_populated_index(self):
        guide_ref = "wiki-notes://guides/gardener"
        for initial in ("", "Existing navigation"):
            with self.subTest(initial=initial):
                opening = self.op("prepare", session="writer", prompt="Review retries")
                index = opening["editable_index"]["ref"]
                self.assertIn(guide_ref, opening["index"])
                guide = call_tool(self.root, "wiki_read", {"ref": guide_ref})["content"][0]["text"]
                self.assertIn('before=""', guide)
                self.assertNotIn(guide, opening["index"])
                self.op("delete", ref=index)
                if initial:
                    self.op("edit", ref=index, before="", after=initial)
                rule = self.op("create", title="Retries", text="Reuse the key. A new operation gets a new key.")
                current = self.op("read", ref=index)["text"]
                link = f"Retries [[{rule['ref']}]]"
                self.op("edit", ref=index, before=current, after=(current + "\n" + link).strip())
                fresh = self.op("prepare", session="next", prompt="Retry?")
                self.assertIn(link, fresh["index"])
                self.assertIn(initial, fresh["editable_index"]["text"])
                self.assertIn("new operation", self.op("read", ref=f"[[{rule['ref']}]]")["text"])

    def test_atomic_edits_apply_to_original_in_every_order(self):
        pairs = [{"before":"甲", "after":"乙"}, {"before":"乙", "after":""}, {"before":"丙", "after":"甲甲"}]
        for order in permutations(pairs):
            ref = self.op("create", text="甲乙丙")["ref"]
            reply = call_tool(self.root, "wiki_edit", {"ref":ref, "edits":list(order)})
            self.assertFalse(reply["isError"])
            self.assertEqual(json.loads(reply["content"][0]["text"])["revision"], 2)
            self.assertEqual(self.op("read", ref=ref)["text"], "乙甲甲")

        for reason, target in [("missing","丁"), ("ambiguous","甲"), ("overlap","丙乙")]:
            ref = self.op("create", text="甲甲丙乙")["ref"]
            changes = [{"before":"丙", "after":"X"}, {"before":target, "after":"Y"}]
            for order in permutations(changes):
                result = self.op("edit", ref=ref, edits=list(order))
                self.assertEqual(result["reason"], reason)
                self.assertEqual(result["revision"], 1)
                self.assertEqual(self.op("read", ref=ref)["text"], "甲甲丙乙")

    def test_concurrent_batches_are_never_partially_applied(self):
        ref = self.op("create", text="L|M|R")["ref"]
        def edit(side):
            return self.worker(dict(op="edit", ref=ref, edits=[
                {"before":"M", "after":side.lower()}, {"before":side, "after":"!"}]))
        with ThreadPoolExecutor() as pool:
            replies = list(pool.map(edit, ["L","R"]))
        self.assertEqual(sum(bool(r.get("conflict")) for r in replies), 1)
        current = self.op("read", ref=ref)
        self.assertIn(current["text"], ("!|l|R","L|r|!"))
        self.assertEqual(current["revision"], 2)

    def test_pages_index_concurrent_edits_and_notifications(self):
        page = self.op("create", title="协议", text="alpha\nbeta 搜索缓存失效")
        ref = page["ref"]
        self.assertNotEqual(ref, self.op("create", text="alpha\nbeta 搜索缓存失效")["ref"])
        opening = self.op("prepare", session="B", prompt="")
        self.assertNotIn(ref, opening["index"])
        index = opening["editable_index"]["ref"]
        self.op("edit", ref=index, before="", after=f"协议 [[{ref}]]")
        self.assertIn(ref, self.op("prepare", session="B", prompt="")["index"])
        self.assertIn(ref, [row["ref"] for row in self.op("search", query="缓存", kind="page")])
        self.op("read", ref=ref, session="B")
        with ThreadPoolExecutor() as pool:
            futures = [pool.submit(self.worker, dict(op="edit", ref=ref, before=w, after=w.upper())) for w in ("alpha","beta")]
            self.assertEqual({f.result()["revision"] for f in futures}, {2,3})
        self.assertEqual(self.op("read", ref=ref+"#L1")["text"], "ALPHA")
        stale = self.op("edit", ref=ref,before="alpha",after="cancel")
        self.assertTrue(stale["conflict"])
        self.assertIn("BETA", stale["current"])
        self.op("edit",ref=ref,field="title",before="协议",after="约定")
        changes = self.op("context", session="B")["changes"]
        self.assertEqual([(c["ref"], c["change"], c["seen"], c["revision"]) for c in changes],[(ref,"updated",1,4)])
        self.assertEqual(self.op("context", session="C")["changes"],[])
        self.op("ack", session="B", changes=changes)
        self.assertEqual(self.op("context", session="B")["changes"],[])
        self.op("delete", ref=ref)
        self.assertEqual(self.op("context", session="B")["changes"][0]["change"], "deleted")
        with self.assertRaisesRegex(ValueError, "Unknown object"):
            self.op("read", ref=ref, session="B")
        self.op("delete", ref=index)
        self.assertEqual(self.op("read", ref=index)["text"], "")

    def test_attachment_survives_host_and_references(self):
        source = self.root / "示意图.png"
        source.write_bytes(PNG)
        ref = self.worker(dict(op="create", project="design", attachment_path=source.name))["ref"]
        source.unlink()
        self.assertEqual(self.op("search", project="design", media_type="image/*")[0]["ref"], ref)
        result = call_tool(self.root, "wiki_read", {"ref":ref+"#xywh=0,0,1,1"})
        meta, image = result["content"]
        self.assertEqual(json.loads(meta["text"])["part"], {"xywh":[0,0,1,1]})
        self.assertEqual(image["type"],"image")
        self.assertEqual(base64.b64decode(image["data"]),PNG)
        import io, wave
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wav:
            wav.setparams((1,1,8000,0,"NONE",""))
            wav.writeframes(b"\x80"*8000)
        audio = self.worker(dict(op="create",attachment=dict(media_type="audio/wav",filename="tone.wav",
                                    base64=base64.b64encode(buf.getvalue()).decode())))
        meta, sound = call_tool(self.root,"wiki_read",{"ref":audio["ref"],"part":{"time":[0,1]}})["content"]
        self.assertEqual(json.loads(meta["text"])["representation"],"original")
        self.assertEqual(base64.b64decode(sound["data"]),buf.getvalue())

    def test_legacy_citations(self):
        note = self.op("ingest",source="line one\nline two")
        self.assertEqual(self.op("read",ref=note["source_ref"]+"#L2"),"line two")
        self.assertEqual(self.op("read",ref=note["source_path"][:-3]),"line one\nline two")
