"""R03 local plugin against the tagged adapter. All materials and the actor are synthetic."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

if __package__:
    from .test_wiki_memory import public_fields, ingest_legacy_name, ROOT, WikiMemory, original, packet
else:
    from test_wiki_memory import public_fields, ingest_legacy_name, ROOT, WikiMemory, original, packet
from plugin.wiki_memory import DEFAULT_ENGINE

MIRROR="10-Projects/evaluation/INDEX.md"


def contents(folder):
    return {p.relative_to(folder).as_posix():p.read_bytes() for p in folder.rglob("*") if p.is_file()}


class SwitchingFixture:
    engine = "r03"
    adapter_folder = "adaptive_wiki"
    proof_key = "adaptive_wiki"

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.store=self.root/"store"
        self.wiki=WikiMemory(self.store,"workshop",engine=self.engine)
        self.large=("lot,colour,temperature\r\n"+"".join(f"{i},冰蓝,55\r\n" for i in range(440))).encode()
        self.ref,self.Stage=original(self.adapter_folder)
        self.stage=self.root/"reference"
        self.work=self.stage/"work"
        self.memory=self.stage/"memory"
        self.work.mkdir(parents=True)
        self.memory.mkdir()
        (self.memory/"INDEX.md").write_bytes(b"# Project INDEX\n")
        self.step=0

    def ingest(self,blob):
        proof=self.root/f"insert-{self.step}"
        self.step+=1
        (self.stage/"session.txt").write_bytes(blob)
        self.ref.candidate(packet("ingest"),self.stage,proof,lambda *_:self.fail("model called"))
        actual=ingest_legacy_name(self.wiki,blob)
        expected=json.loads(next(proof.glob("*.json")).read_bytes())["source_wiki"]
        self.assertEqual(actual,{k:expected[k] for k in actual})
        self.assertEqual(contents(self.wiki._snapshot()[0]),contents(self.memory))
        self.assertFalse(any(k.startswith("briefs/") for k in self.wiki.list_files()))
        return actual

    def compare(self,session,files,branch):
        shutil.rmtree(self.work);self.work.mkdir()
        for key,data in files.items():
            p=self.work/key;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(data)
        before=contents(self.memory)
        out=self.root/f"query-{self.step}";self.step+=1
        form=packet("solve");form["prompt"]="Compare the measured colour and its source."
        observed={}
        queries=["phase","measured","冰蓝","repeated large","full section","absent", ""]
        def actor(form,staged,spool):
            stage=self.Stage(staged,"solve",self.root/"tool-calls")
            files=json.loads(stage.call("list_files",{"area":"memory"}))
            observed["list"]=files
            observed["bytes"]=contents(staged/"memory")
            observed["read"]={n:stage.call("read_file",{"area":"memory","path":n}) for n in files}
            observed["search"]={q:json.loads(stage.call("search_memory",{"query":q})) for q in queries}
            (spool/"local.json").write_text('{"status":"ok"}')
            return {"status":"ok"}
        self.ref.candidate(form,self.stage,out,actor)
        report=json.loads((out/"local.json").read_bytes())
        details=report[self.proof_key]
        self.assertEqual(details["branch"],branch)
        visible=observed["read"]["INDEX.md"]
        received=self.wiki.prepare(session,form["prompt"],files)
        self.assertEqual(received["branch"],branch)
        self.assertEqual(received["index"],visible)
        self.assertEqual(received["anchors"],public_fields(report["evidence_wiki"]["anchors"]))
        coverage=details.get("coverage",report.get("compact_wiki",{}).get("coverage"))
        self.assertEqual(received.get("coverage"),coverage)
        self.assertEqual(received["matched"],details["matched"])
        self.assertEqual(observed["list"],self.wiki.list_files(session))
        for name,body in observed["read"].items():
            self.assertEqual(self.wiki.read(name,session),body)
            self.assertEqual(self.wiki.read("[["+name.removesuffix(".md")+"|evidence]]",session),body)
        for query,hits in observed["search"].items():
            self.assertEqual(self.wiki.search(query,session),hits)
        if branch!="r01":
            self.assertEqual(contents(self.wiki._snapshot(session)[0]),observed["bytes"])
            self.assertEqual(self.wiki.read(MIRROR,session),visible)
        elif MIRROR in before:
            self.assertEqual(self.wiki.read(MIRROR,session),before[MIRROR].decode())
        self.assertEqual(contents(self.wiki._snapshot()[0]),before)
        self.assertEqual(contents(self.memory),before)
        return received


class AdaptiveFacadeTests(SwitchingFixture, unittest.TestCase):
    def test_real_reference_observations_before_and_after_both_reuse_triggers(self):
        self.compare("empty",{},"r01")
        self.ingest(self.large)
        self.ingest(b"Workshop phase: blue finish.\r\n")
        self.compare("plain",{"updated.csv":self.large.replace(b"55",b"56")},"r01")
        before=self.wiki.list_files("plain")
        old=self.compare("current",{"new-name.csv":self.large},"shared_large_attachment")
        self.assertTrue(any(x["also_current"] for x in old["matched"].values()))
        own=json.dumps({"past_task":"File the samples","past_inputs":{"old-name.csv":self.large.decode(),"other.txt":"small"},
                        "own_submission":{"temp":31},"observed_feedback":"Measured 20.\r\n"},ensure_ascii=False).encode()
        self.ingest(own);self.ingest(own)
        historic=self.compare("historical",{},"shared_large_attachment")
        self.assertTrue(any(x["distinct_sources"]==[1,3] and not x["also_current"] for x in historic["matched"].values()))
        self.assertEqual(self.wiki.list_files("plain"),before)
        self.assertEqual(self.wiki.read("INDEX.md","current"),old["index"])
        self.assertIn("Measured 20.",self.wiki.read("[[briefs/S3]]","historical"))
        self.assertNotIn("briefs/S3.md",self.wiki.list_files())
        reopened=WikiMemory(self.store,"workshop",engine="r03")
        self.assertEqual(reopened.prepare("current","short prompt")["branch"],"shared_large_attachment")
        self.assertEqual(reopened.read("INDEX.md","historical"),historic["index"])

    def test_parallel_branches_and_failed_prepare_leave_old_view_intact(self):
        self.ingest(self.large)
        def prepare(name,files):
            return WikiMemory(self.store,"workshop",engine="r03").prepare(name,"colour",files)
        with ThreadPoolExecutor(max_workers=2) as pool:
            ordinary=pool.submit(prepare,"A",{})
            shadow=pool.submit(prepare,"B",{"copy":self.large})
            a,b=ordinary.result(),shadow.result()
        self.assertEqual([a["branch"],b["branch"]],["r01","shared_large_attachment"])
        self.assertNotIn("briefs/S1.md",self.wiki.list_files("A"))
        self.assertIn("briefs/S1.md",self.wiki.list_files("B"))
        before=self.wiki.list_files(),self.wiki.read(MIRROR)
        with self.assertRaises(ValueError):
            self.wiki.prepare("B","bad",{"../not-public":b"x"})
        self.assertEqual(self.wiki.read(MIRROR,"B"),b["index"])
        self.assertEqual(self.wiki.read("INDEX.md","A"),a["index"])
        self.assertEqual(before,(self.wiki.list_files(),self.wiki.read(MIRROR)))

    def test_minimal_relocated_host_no_codex_or_workspace_imports(self):
        base=self.root/"relocated"
        for f in ["plugin/wiki_memory.py","plugin/__init__.py","plugin/engines/objects.py","plugin/engines/adaptive.py",
                  "plugin/engines/compact.py","plugin/engines/evidence.py","plugin/engines/source_wiki.py"]:
            p=base/f;p.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(ROOT/f,p)
        cwd=self.root/"clean";cwd.mkdir()
        cmd=[sys.executable,"-IB",str(base/"plugin/wiki_memory.py"),"--store",str(self.store),"--project","relocated","--engine","r03"]
        def call(messages):
            proc=subprocess.run(cmd,input="".join(json.dumps(m)+"\n" for m in messages),capture_output=True,text=True,
                                 env={"HOME":str(cwd),"PATH":os.defpath},cwd=cwd,check=True)
            records=[json.loads(x) for x in proc.stdout.splitlines()]
            self.assertTrue(all(r["ok"] for r in records),records)
            return [r["result"] for r in records]
        call([{"op":"ingest","source":self.large.decode()}])
        plain,shared=call([{"op":"prepare","session":"s","prompt":"lot"},
                           {"op":"prepare","session":"t","prompt":"lot","public_inputs":{"doc":self.large.decode()}}])
        self.assertEqual([plain["branch"],shared["branch"]],["r01","shared_large_attachment"])
        value,=call([{"op":"read","session":"t","ref":"[[briefs/D1]]"}])
        self.assertIn("Exact earlier input:",value)
        with (base/"plugin/engines/adaptive.py").open("a") as f:f.write("\n# changed")
        bad=subprocess.run(cmd,input="",capture_output=True,text=True,env={"HOME":str(cwd),"PATH":os.defpath},cwd=cwd)
        self.assertEqual(bad.returncode,0,bad.stderr)

    def test_omitted_engine_uses_declared_default_in_both_entrypoints(self):
        implicit=WikiMemory(self.store,"default-check")
        explicit=WikiMemory(self.store,"default-check",engine=DEFAULT_ENGINE)
        implicit.ingest(b"# Sampling\nInitial record.")
        expected=explicit.prepare("task","sampling")
        cli=[sys.executable,"-IB",str(ROOT/"plugin/wiki_memory.py"),"--store",str(self.store),
             "--project","default-check"]
        p=subprocess.run(cli,input='{"op":"read","ref":"INDEX.md","session":"task"}\n',
                         capture_output=True,text=True,cwd=self.root,check=True)
        self.assertEqual(json.loads(p.stdout),{"ok":True,"result":expected["index"]})


if __name__=="__main__":
    unittest.main()
