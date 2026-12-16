"""Offline, public synthetic differential checks for the optional r02 facade."""
import hashlib
import json
import os
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
if __package__:
    from .test_wiki_memory import public_fields, ingest_legacy_name, WikiMemory, original, packet
else:
    from test_wiki_memory import public_fields, ingest_legacy_name, WikiMemory, original, packet

MIRROR="10-Projects/evaluation/INDEX.md"


def body(task, files, submitted, feedback):
    return json.dumps({"past_task":task,"past_inputs":files,"own_submission":submitted,
                       "observed_feedback":feedback},ensure_ascii=False).encode()


class CompactFacadeTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.store=self.root/"store"
        self.wiki=WikiMemory(self.store,"studio",engine="r02")

    def test_reference_receipts_every_byte_and_every_visible_page(self):
        ref,Stage=original("compact_wiki")
        cwd=self.root/"ref"
        memory,work=cwd/"memory",cwd/"work"
        memory.mkdir(parents=True);work.mkdir()
        (memory/"INDEX.md").write_bytes(b"# Project INDEX\n")
        csv="batch,colour\r\n01,蓝\r\n02,黄\r\n"
        first=body("one",{"active.csv":csv},{"bin":"amber"},"铜温度 17")
        second=body("two",{"renamed.csv":csv},{"bin":"amber"},"铜温度 83")
        reference_file=hashlib.sha256(csv.encode()).hexdigest()
        previous=self.wiki.prepare("empty","copper")
        self.assertEqual((previous["coverage"],public_fields(previous["anchors"])),({},[]))
        with self.assertRaises(ValueError):
            self.wiki.read(MIRROR,"empty")
        documents=[b"# Copper\r\nInitial finding: blue.\r\n",first,second,first]
        for i,src in enumerate(documents):
            (cwd/"session.txt").write_bytes(src)
            spool=self.root/f"ingest-{i}"
            ref.candidate(packet("ingest"),cwd,spool,lambda *_:self.fail("model call during ingest"))
            receipt=ingest_legacy_name(self.wiki,src)
            expected=json.loads(next(spool.glob("*.json")).read_bytes())["source_wiki"]
            self.assertEqual(receipt,{k:expected[k] for k in receipt})
            got,_=self.wiki._snapshot()
            self.assertEqual({p.relative_to(memory):p.read_bytes() for p in memory.rglob("*") if p.is_file()},
                             {p.relative_to(got):p.read_bytes() for p in got.rglob("*") if p.is_file()})
        self.assertEqual(1,len([p for p in self.wiki.list_files() if p.startswith("briefs/data/")]))
        schedule_file=memory/f"briefs/data/{reference_file}.txt"
        self.assertEqual(schedule_file.read_bytes(),csv.encode())
        files={"current/inputs.csv":csv,"note.txt":"铜温度 17","thumb.bin":b"\xff\x10"}
        for n,b in files.items():
            p=work/n;p.parent.mkdir(parents=True,exist_ok=True)
            p.write_bytes(b.encode() if isinstance(b,str) else b)
        q=packet("solve");q["prompt"]="Compare the copper results and identify the changed observation."
        expected={}
        needles=["铜温度","earlier project evidence","SOURCE MATERIALS","D1","无对应词",""]
        def capture(p,spool):
            stage=Stage(cwd,"solve",self.root/"observed")
            names=json.loads(stage.call("list_files",{"area":"memory"}))
            expected["names"]=names
            expected["read"]={n:stage.call("read_file",{"area":"memory","path":n}) for n in names}
            expected["search"]={n:json.loads(stage.call("search_memory",{"query":n})) for n in needles}
            (spool/"receipt.json").write_text('{"status":"ok"}')
            return {"status":"ok"}
        spool=self.root/"solve"
        ref.candidate(q,cwd,spool,capture)
        proof=json.loads((spool/"receipt.json").read_bytes())
        actual=self.wiki.prepare("main",q["prompt"],files)
        visible=expected["read"]["INDEX.md"]
        self.assertNotEqual(visible,proof["evidence_wiki"]["rendered_index"])
        self.assertEqual(actual,{"index":visible,


                                 "anchors":public_fields(proof["evidence_wiki"]["anchors"]),
                                 "coverage":proof["compact_wiki"]["coverage"]})
        self.assertEqual(self.wiki.list_files("main"),expected["names"])
        for n,value in expected["read"].items():
            self.assertEqual(self.wiki.read(n,"main"),value)
            target=n.removesuffix(".md")
            self.assertEqual(self.wiki.read("[["+target+"|source]]","main"),value)
        self.assertEqual(self.wiki.read("INDEX.md","main"),self.wiki.read(MIRROR,"main"))
        self.assertEqual(self.wiki.read(schedule_file.relative_to(memory).as_posix(),"main"),csv.replace("\r\n","\n"))
        for n,hits in expected["search"].items():
            self.assertEqual(self.wiki.search(n,"main"),hits)
        self.assertEqual(self.wiki.read("INDEX.md"),(memory/"INDEX.md").read_text())
        self.assertEqual(self.wiki.read(MIRROR),(memory/MIRROR).read_text())
        self.assertEqual(self.wiki.list_files("empty"),["INDEX.md"])
        with self.assertRaises(ValueError):
            self.wiki.read(MIRROR,"empty")

    def test_cross_engine_and_concurrent_session_isolation(self):
        previous=WikiMemory(self.store,"studio",engine="r01")
        self.assertEqual(previous.list_files(),["INDEX.md"])
        previous.ingest(b"# Crop\nR01-only source")
        self.wiki.ingest(b"# Routing\nold cedar")
        va=self.wiki.prepare("same","cedar")
        self.wiki.ingest(b"# Update\nnew copper")
        vb=self.wiki.prepare("next","copper")
        reopened=WikiMemory(self.store,"studio",engine="r02")
        for ref in ("INDEX.md",MIRROR):
            self.assertEqual(reopened.read(ref,"same"),va["index"])
            self.assertEqual(reopened.read(ref,"next"),vb["index"])
        self.assertFalse(self.wiki.search("new copper","same"))
        self.assertFalse(previous.search("copper"))
        self.assertFalse(self.wiki.search("R01-only"))
        other=WikiMemory(self.store,"neighbour",engine="r02")
        self.assertEqual(other.prepare("same","copper")["coverage"],{})
        self.assertFalse(other.search("cedar","same"))
        barrier=threading.Barrier(2)
        def prepare(session,inputs):
            client=WikiMemory(self.store,"studio",engine="r02")
            barrier.wait(timeout=5)
            return client.prepare(session,"route",inputs)
        with ThreadPoolExecutor(max_workers=2) as pool:
            a=pool.submit(prepare,"with-copy",{"old.txt":"# Routing\nold cedar"})
            b=pool.submit(prepare,"without-copy",{})
            first,second=a.result(),b.result()
        self.assertNotEqual(first["coverage"],second["coverage"])
        self.assertEqual(self.wiki.read(MIRROR,"with-copy"),first["index"])
        self.assertEqual(self.wiki.read(MIRROR,"without-copy"),second["index"])

    def test_relocated_cli_r02_and_r01_independently(self):
        distro=self.root/"portable"
        for name in ("plugin/wiki_memory.py","plugin/__init__.py","plugin/engines/objects.py","plugin/engines/compact.py",
                     "plugin/engines/source_wiki.py","plugin/engines/evidence.py"):
            p=distro/name;p.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(ROOT/name,p)
        home=self.root/"fresh";home.mkdir()
        cmd=[sys.executable,"-IB",str(distro/"plugin/wiki_memory.py"),"--store",str(self.store),"--project","cli"]
        def call(args,requests):
            p=subprocess.run(cmd+args,input="".join(json.dumps(v)+"\n" for v in requests),text=True,
                             cwd=home,env={"HOME":str(home),"PATH":os.defpath},capture_output=True)
            self.assertEqual(p.returncode,0,p.stderr)
            records=[json.loads(v) for v in p.stdout.splitlines()]
            self.assertTrue(all(r["ok"] for r in records),records)
            return [r["result"] for r in records]
        data=body("Earlier order",{"old.csv":"a,b\n2,3\n"},{"done":True},"Received note.")
        call(["--engine","r02"],[{"op":"ingest","source":data.decode()}])
        view,source=call(["--engine","r02"],[{"op":"prepare","session":"r","prompt":"Earlier order"},
                                         {"op":"read","session":"r","ref":"[[briefs/D1]]"}])
        self.assertIn("coverage",view);self.assertIn("old.csv",source)
        names,=call(["--engine","r01"], [{"op":"list"}])
        self.assertEqual(names,["INDEX.md"])
        with (distro/"plugin/engines/compact.py").open("a") as f:
            f.write("\n# changed\n")
        call(["--engine","r02"],[])
        self.assertEqual(call(["--engine","r01"], [{"op":"list"}]),[["INDEX.md"]])


if __name__=="__main__":
    unittest.main()
