"""Read parity for optional R06 across exact-match, no-match and ambiguous histories."""
import hashlib
import json
from pathlib import Path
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


def digest(data):
    return hashlib.sha256(data).hexdigest()


class RefFacadeTests(SwitchingFixture, unittest.TestCase):
    engine = "r06"
    adapter_folder = "ref_wiki"

    def check(self, session, files, branch):
        shutil.rmtree(self.work)
        self.work.mkdir()
        for key, data in files.items():
            (self.work/key).write_bytes(data)
        form = packet("solve")
        capture = {}
        out = self.root / f"read-{self.step}"
        self.step += 1
        persisted = contents(self.memory)
        queries = ("冰蓝", "Reading view", "55", "private-current-fragment", "exact input", "")

        def actor(body, root, spool):
            native = self.Stage(root, "solve", self.root / "tools.jsonl")
            names = json.loads(native.call("list_files", {"area":"memory"}))
            capture["index"] = native.index().read_text(encoding="utf-8")
            capture["tree"] = contents(root/"memory")
            capture["names"] = names
            capture["read"] = {k:native.call("read_file", {"area":"memory","path":k}) for k in names}
            capture["search"] = {q:json.loads(native.call("search_memory", {"query":q})) for q in queries}
            (spool/"stub.json").write_text('{"status":"ok"}')
            return {"status":"ok"}

        self.ref.candidate(form, self.stage, out, actor)
        proof = json.loads((out/"stub.json").read_bytes())
        actual = self.wiki.prepare(session, form["prompt"], files)
        self.assertEqual(actual["branch"], branch)
        self.assertEqual(actual["branch"], proof["ref_wiki"]["branch"])
        # The frozen renderer spelled out the hash in its verbatim-copy path and label.
        for source, record in proof["ref_wiki"]["records"].items():
            old = record["original_path"]
            new = "source-archive/verbatim/" + Path(source).stem + ".json"
            def updated(value):
                if isinstance(value, str):
                    return value.replace(old, new).replace(" (filename is its SHA-256)", "")
                if isinstance(value, bytes):
                    return updated(value.decode()).encode()
                if isinstance(value, dict):
                    return {updated(k): updated(v) for k, v in value.items()}
                if isinstance(value, list):
                    return [updated(v) for v in value]
                return value
            capture = updated(capture)
            proof = updated(proof)
        self.assertEqual(actual["records"], public_fields(proof["ref_wiki"]["records"]))
        self.assertEqual(actual["anchors"], public_fields(proof["evidence_wiki"]["anchors"]))
        self.assertEqual(actual["index"],capture["index"])
        self.assertEqual(self.wiki.list_files(session),capture["names"])
        for name, body in capture["read"].items():
            self.assertEqual(self.wiki.read("[["+name+"|read]]",session),body)
        for q, hits in capture["search"].items():
            self.assertEqual(self.wiki.search(q,session),hits)
        if branch == "refs":
            self.assertEqual(contents(self.wiki._snapshot(session)[0]),capture["tree"])
            self.assertEqual(self.wiki.read(MIRROR,session),persisted[MIRROR].decode())
        self.assertEqual(contents(self.wiki._snapshot()[0]),persisted)
        self.assertEqual(contents(self.memory),persisted)
        return actual

    def test_current_or_separate_earlier_record_triggers_only_exact_attachment_spans(self):
        self.check("empty",{},"r01")
        large = self.large.decode()
        past = {"past_task":"原件 · inspect lot 55", "past_inputs":{"蓝/large.csv":large,"copy.csv":large,"small":"no ref"},
                "own_submission":{"label":"冰蓝","count":0}, "observed_feedback":"follows old route"}
        raw = json.dumps(past,ensure_ascii=False,indent=2).replace("\n","\r\n").encode()
        receipt = self.ingest(raw)
        self.ingest(raw)
        source = receipt["source_path"]
        ordinary = self.check("A", {"almost.csv":self.large+b"\n"}, "r01")
        self.assertEqual(ordinary["records"],{})
        selected = self.check("B", {"renamed.csv":self.large,"today":b"private-current-fragment"}, "refs")
        row = selected["records"][source]
        self.assertEqual(len(row["changes"]),2)
        view = bytearray(raw)
        for change in reversed(row["changes"]):
            span = raw[change["start_byte"]:change["end_byte"]]
            self.assertEqual(json.loads(span),large)
            self.assertTrue(change["matches_current_bytes"])
            self.assertEqual(change["distinct_prior_sources"], [1])
            view[change["start_byte"]:change["end_byte"]] = change["replacement"].encode()
        frozen, _ = self.wiki._snapshot("B")
        self.assertEqual((frozen/row["original_path"]).read_bytes(),raw)
        self.assertEqual((frozen/row["changes"][0]["input_path"]).read_bytes(),self.large)
        self.assertEqual((frozen/source).read_bytes(),bytes(view))
        self.assertEqual(json.loads(view)["own_submission"],past["own_submission"])
        self.assertNotIn("private-current-fragment",selected["index"])
        self.assertEqual(self.wiki.search("private-current-fragment","B"),[])
        self.ingest(self.large)
        previous = self.check("C",{},"refs")
        ch = previous["records"][source]["changes"][0]
        self.assertEqual(ch["distinct_prior_sources"],[1,2])
        self.assertFalse(ch["matches_current_bytes"])
        self.assertEqual(self.wiki.read(source,"A"),raw.decode().replace("\r\n","\n"))
        self.assertNotIn(row["original_path"],self.wiki.list_files())
        reopened = WikiMemory(self.store,"workshop",engine="r06")
        self.assertEqual(reopened.list_files("B"),self.wiki.list_files("B"))
        self.assertEqual(reopened.read("INDEX.md","B"),selected["index"])
        self.assertEqual(WikiMemory(self.store,"other",engine="r06").list_files(),["INDEX.md"])

    def test_duplicate_input_name_keeps_original_and_cli_works_with_five_files(self):
        value = json.dumps(self.large.decode())
        raw = ('{"past_task":"Old action","own_submission":"done","past_inputs":{"x":'+value+',"x":'+value+'}}').encode()
        self.ingest(raw)
        self.check("ambiguous",{"current":self.large},"r01")
        self.assertEqual(digest((ROOT.parents[1]/"candidates/ref_wiki/adapter.py").read_bytes()),
                         "4351663a4d2249ca84a1f195b80eb33721091c2386229f227e3aded03ee56aff")
        moved = self.root / "package"
        for name in ("plugin/__init__.py","plugin/engines/objects.py","plugin/wiki_memory.py","plugin/engines/refs.py",
                     "plugin/engines/evidence.py","plugin/engines/source_wiki.py"):
            path = moved / name
            path.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(ROOT/name,path)
        cmd = [sys.executable,"-IB",str(moved/"plugin/wiki_memory.py"),"--store",str(self.store),
               "--project","workshop","--engine","r06"]
        env = {"HOME":str(self.root),"PATH":os.defpath}
        request = {"op":"read","ref":"INDEX.md","session":"ambiguous"}
        result = subprocess.run(cmd,cwd=self.root,env=env,input=json.dumps(request)+"\n",
                                text=True,capture_output=True,check=True)
        self.assertEqual(json.loads(result.stdout)["result"],self.wiki.read("INDEX.md","ambiguous"))
        with (moved/"plugin/engines/refs.py").open("ab") as f:
            f.write(b"\n# tampered")
        failed = subprocess.run(cmd,cwd=self.root,env=env,input="",text=True,capture_output=True)
        self.assertEqual(failed.returncode,0,failed.stderr)


if __name__ == "__main__":
    unittest.main()
