"""Compare R05's visible session to the frozen native adapter using synthetic histories."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import unittest

if __package__:
    from .test_adaptive_facade import MIRROR, SwitchingFixture, contents
    from .test_wiki_memory import public_fields, ingest_legacy_name, ROOT, WikiMemory, packet
else:
    from test_adaptive_facade import MIRROR, SwitchingFixture, contents
    from test_wiki_memory import public_fields, ingest_legacy_name, ROOT, WikiMemory, packet


class RecordFacadeTests(SwitchingFixture, unittest.TestCase):
    engine = "r05"
    adapter_folder = "record_wiki"

    def compare_records(self, session, files):
        shutil.rmtree(self.work)
        self.work.mkdir()
        for name, data in files.items():
            path = self.work / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        queries = ["amBer", "合金", "missing", "null", "unfindable-sentinel", ""]
        snapshot = {}
        form = packet("solve")
        out = self.root / f"native-{self.step}"
        self.step += 1

        def actor(body, root, spool):
            native = self.Stage(root, "solve", self.root / "tools.jsonl")
            paths = json.loads(native.call("list_files", {"area":"memory"}))
            snapshot["bytes"] = contents(root / "memory")
            snapshot["texts"] = {n:native.call("read_file", {"area":"memory", "path":n}) for n in paths}
            snapshot["hits"] = {q:json.loads(native.call("search_memory", {"query":q})) for q in queries}
            snapshot["injection"] = native.index().read_text(encoding="utf-8")
            (spool / "offline.json").write_text('{"status":"ok"}')
            return {"status":"ok"}

        stored = contents(self.memory)
        self.ref.candidate(form, self.stage, out, actor)
        proof = json.loads((out / "offline.json").read_bytes())
        local = self.wiki.prepare(session, form["prompt"], files)
        self.assertEqual(local["anchors"], public_fields(proof["evidence_wiki"]["anchors"]))
        self.assertEqual(local["coverage"], proof["record_wiki"]["coverage"])
        self.assertEqual(local["index"], snapshot["injection"])
        self.assertEqual(local["index"], self.wiki.read(MIRROR, session))
        self.assertEqual(contents(self.wiki._snapshot(session)[0]), snapshot["bytes"])
        self.assertEqual(self.wiki.list_files(session), list(snapshot["texts"]))
        for n, body in snapshot["texts"].items():
            self.assertEqual(self.wiki.read("[["+n+"|open]]", session), body)
        for q, hits in snapshot["hits"].items():
            self.assertEqual(self.wiki.search(q, session), hits)
        self.assertEqual(contents(self.wiki._snapshot()[0]), stored)
        self.assertEqual(contents(self.memory), stored)
        return local

    def test_original_field_scope_missing_values_replies_and_session_visibility(self):
        self.compare_records("empty", {})
        self.assertEqual(self.wiki.list_files(), ["INDEX.md"])
        self.assertEqual(self.wiki.list_files("empty"), [MIRROR, "INDEX.md"])
        history = 'Workshop for 合金.\r\n[{"amber":false,"count":0,"r":null},{"amber":"false"}]\r\n'.encode()
        input_bytes = b"lot,status\r\n42,missing\r\n"
        duplicate = self.ingest(history)
        self.assertFalse(self.ingest(history)["created"])
        filing = {"past_task":"File only the inspected sample", "past_inputs":{"original.csv":input_bytes.decode()},
                  "own_submission":{"measured":False, "count":0}}
        self.ingest(json.dumps(filing).encode())
        first = self.compare_records("A", {})
        self.assertIn("No external reply", self.wiki.read("[[records/S2]]", "A"))
        historical_page = self.wiki.read("[[records/S1]]", "A")
        self.assertIn('$/0  {"amber": false, "count": 0, "r": null}', historical_page)
        self.assertIn('$/1  {"amber": "false"}', historical_page)
        filing["observed_feedback"] = None
        self.ingest(json.dumps(filing).encode())
        changed = self.compare_records("B", {"renamed.csv":input_bytes, "public/today.txt":b"PRIVATE_TO_TODAY_236"})
        attachment = "records/data/" + hashlib.sha256(input_bytes).hexdigest() + ".txt"
        self.assertIn(attachment, self.wiki.list_files("B"))
        self.assertNotIn(attachment, self.wiki.list_files("A"))
        self.assertEqual(self.wiki.search("PRIVATE_TO_TODAY_236","B"), [])
        self.assertIn("## External reply\nnull", self.wiki.read("records/S3.md","B"))
        self.assertNotIn("records/S3.md", self.wiki.list_files("A"))
        self.assertFalse(any(n.startswith("records/") for n in self.wiki.list_files()))
        reopened = WikiMemory(self.store, "workshop", engine="r05")
        self.assertEqual(reopened.read(MIRROR, "A"), first["index"])
        self.assertEqual(reopened.read(MIRROR, "B"), changed["index"])
        self.assertEqual(WikiMemory(self.store,"other",engine="r05").search("amber"), [])

    def test_tagged_adapter_and_relocated_cli_without_host_path_mutation(self):
        pin = "9bec5c26a4a18b2dada8403bed0f2dfc27d03b36407405ce93d6d0d6805887a2"
        self.assertEqual(hashlib.sha256((ROOT.parents[1]/"candidates/record_wiki/adapter.py").read_bytes()).hexdigest(), pin)
        moved = self.root / "package"
        for f in ("plugin/__init__.py","plugin/engines/objects.py","plugin/wiki_memory.py","plugin/engines/records.py",
                  "plugin/engines/evidence.py","plugin/engines/source_wiki.py"):
            target = moved / f
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / f, target)
        env = {"HOME":str(self.root), "PATH":os.defpath}
        code = ("import sys;sys.path.insert(0,sys.argv[1]); from plugin import WikiMemory;"
                "before=list(sys.path); w=WikiMemory(sys.argv[2],'clean',engine='r05');"
                "assert before==sys.path;w.ingest(b'An independent source');"
                "w.prepare('reader','independent')")
        subprocess.run([sys.executable,"-IB","-c",code,str(moved),str(self.store)],
                       cwd=self.root,env=env,check=True,capture_output=True)
        cmd = [sys.executable,"-IB",str(moved/"plugin/wiki_memory.py"),"--store",str(self.store),"--project","clean","--engine","r05"]
        got = subprocess.run(cmd,input='{"op":"read","ref":"[[records/S1]]","session":"reader"}\n',
                             cwd=self.root,env=env,check=True,text=True,capture_output=True)
        self.assertIn("An independent source",json.loads(got.stdout)["result"])
        with (moved/"plugin/engines/records.py").open("ab") as f:
            f.write(b"\n# changed after packaging")
        invalid = subprocess.run(cmd,cwd=self.root,env=env,text=True,input="",capture_output=True)
        self.assertEqual(invalid.returncode,0,invalid.stderr)


if __name__ == "__main__":
    unittest.main()
