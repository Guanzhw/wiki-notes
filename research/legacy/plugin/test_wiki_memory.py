"""Offline synthetic parity against the frozen reference adapter plus host entrypoints."""
import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0,str(ROOT))
from plugin import WikiMemory


def ingest_legacy_name(memory, source):
    """Exercise readers with the filenames issued by the frozen reference."""
    from unittest.mock import patch
    from types import SimpleNamespace
    from plugin.wiki_memory import _archive
    legacy = SimpleNamespace(hex=hashlib.sha256(source).hexdigest())
    with patch.object(_archive, "uuid4", return_value=legacy):
        return memory.ingest(source)


def public_fields(value):
    if isinstance(value, dict):
        return {k: public_fields(v) for k, v in value.items() if not k.endswith("_sha256")}
    if isinstance(value, list):
        return [public_fields(v) for v in value]
    return value


def original(candidate="evidence_wiki"):
    # Load the historical MCP implementation directly from this release. The fixture never calls a model.
    sys.path.insert(0,str(ROOT.parents[1]/"historical-harness"))
    import codex_tools
    import codex_adapter
    directory=ROOT.parents[1]/"candidates"/candidate
    sys.path.insert(0,str(directory))
    spec=importlib.util.spec_from_file_location("ref_"+candidate,directory/"adapter.py")
    mod=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod, codex_tools.Stage


def packet(phase):
    p={"protocol":"wiki-memory-eval/1","phase":phase,"arm":"wiki","memory_dir":"memory","work_dir":"work",
       "prompt":"Find the alloy cooling evidence and launch color.","index":"memory/INDEX.md"}
    if phase=="ingest":
        p["history_file"]="session.txt"
    return p


class FacadeTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.store=self.root/"store"
        self.mem=WikiMemory(self.store,"atlas",engine="r01")

    def test_byte_parity_with_frozen_ingest_and_full_solver_observation(self):
        ref,Stage=original()
        cwd=self.root/"original"
        (cwd/"memory").mkdir(parents=True);(cwd/"work").mkdir()
        (cwd/"memory/INDEX.md").write_bytes(b"# Project INDEX\n")
        source1="# Workshop\r\n合金 alloy cooling target is 83 C.\r\n".encode()
        source2=b'{"past_task":"Review alloy","observed_feedback":"cooling: 12 C; launch color blue","own_submission":{},"past_inputs":{}}'
        source3=b'part,temp_C\nTrident,55\nCoral,37\n'
        sources=[source1,source2,source1,source3]
        for n,source in enumerate(sources):
            path=self.root/f"record-{n}"
            (cwd/"session.txt").write_bytes(source)
            def no_model(*_):
                self.fail("ingest called a model")
            ref.candidate(packet("ingest"),cwd,path,no_model)
            receipt=ingest_legacy_name(self.mem,source)
            captured=json.loads(next(path.glob("*.json")).read_bytes())["source_wiki"]
            self.assertEqual(receipt, {k:captured[k] for k in receipt})
            source_ref=receipt["source_path"]
            self.assertEqual((cwd/"memory"/source_ref).read_bytes(),source)
        files={"public/order.json":b'{"part":"Trident","task":"alloy cooling"}',"docs/image.bin":b"\xff\x01"}
        for rel,value in files.items():
            path=cwd/"work"/rel;path.parent.mkdir(exist_ok=True);path.write_bytes(value)
        expected={}
        cases=["cool","合金","project INDEX","SOURCE MATERIALS","NOTHING_MATCHES_123",""]
        def fake_invoke(p,spool):
            stage=Stage(cwd,"solve",self.root/"tool-trace")
            names=stage.call("list_files",{"area":"memory"})
            # Stage.call returns its model-visible serialized value directly.
            expected["list"]=json.loads(names)
            expected["read"]={name:stage.call("read_file",{"area":"memory","path":name}) for name in expected["list"]}
            expected["search"]={q:json.loads(stage.call("search_memory",{"query":q})) for q in cases}
            (spool/"fixture.json").write_text('{"status":"ok"}')
            return {"status":"ok","metrics":{}}
        proof=self.root/"solve"
        ref.candidate(packet("solve"),cwd,proof,fake_invoke)
        recorded=json.loads((proof/"fixture.json").read_bytes())["evidence_wiki"]
        actual=self.mem.prepare("host-a",packet("solve")["prompt"],files)
        self.assertEqual(actual["anchors"],public_fields(recorded["anchors"]))
        self.assertEqual(actual["index"],recorded["rendered_index"])
        self.assertEqual(self.mem.list_files("host-a"),expected["list"])
        for ref,value in expected["read"].items():
            self.assertEqual(self.mem.read(ref,"host-a"),value)
            self.assertEqual(self.mem.read("[["+ref[:-3]+"|title]]","host-a"),value)
        for query in cases:
            self.assertEqual(self.mem.search(query,"host-a"),expected["search"][query])
        self.assertEqual(self.mem.read("INDEX.md"),(cwd/"memory/INDEX.md").read_text())
        self.assertNotEqual(actual["index"],self.mem.read("INDEX.md"))

    def test_per_project_and_per_session_freeze_across_new_ingest_and_restart(self):
        other=WikiMemory(self.store,"other",engine="r01")
        self.mem.ingest(b"# Routing\nBlue route uses cedar\n")
        saved=self.mem.prepare("A","blue route",{})
        old_names=self.mem.list_files("A")
        self.mem.ingest(b"# Update\nBlue route now uses maple\n")
        self.mem.prepare("B","blue route",{})
        restarted=WikiMemory(self.store,"atlas",engine="r01")
        self.assertEqual(restarted.read("INDEX.md","A"),saved["index"])
        self.assertEqual(restarted.list_files("A"),old_names)
        self.assertTrue(restarted.search("maple","B"));self.assertFalse(restarted.search("maple","A"))
        self.assertEqual(other.prepare("A","blue route")["anchors"],[])
        self.assertEqual(other.list_files("A"),["INDEX.md"])
        with self.assertRaises(ValueError):
            restarted.prepare("A","another",{"/other":"old"})
        self.assertEqual(restarted.read("INDEX.md","A"),saved["index"])

    def test_parallel_same_project_ingest_and_error_rollback(self):
        payloads=[b"# one\nCedar needles",b"# two\nPines needles",b"# three\nBlue lacquer"]*4
        def ingest(x):return WikiMemory(self.store,"atlas",engine="r01").ingest(x)
        with ThreadPoolExecutor(max_workers=6) as workers:
            results=list(workers.map(ingest,payloads))
        self.assertEqual(sum(r["created"] for r in results),3)
        self.assertEqual(len(set(r["source_path"] for r in results)),3)
        before=self.mem.read("INDEX.md"),self.mem.list_files()
        with self.assertRaises(UnicodeDecodeError):
            self.mem.ingest(b"\xff\xfe")
        self.assertEqual(before,(self.mem.read("INDEX.md"),self.mem.list_files()))
        for p in sorted(set(r["source_path"] for r in results)):
            self.assertIn(p[:-3],self.mem.read("source-archive/catalog.md"))

    def test_relocated_stdio_binary_input_api_equivalence_and_pins(self):
        deployed=self.root/"relocated"
        for file in ["plugin/wiki_memory.py","plugin/__init__.py","plugin/engines/objects.py","plugin/engines/source_wiki.py",
                     "plugin/engines/evidence.py"]:
            tgt=deployed/file;tgt.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(ROOT/file,tgt)
        command=[sys.executable,"-IB",str(deployed/"plugin/wiki_memory.py"),"--store",str(self.store),"--project","cli","--engine","r01"]
        scratch=self.root/"empty-home";scratch.mkdir()
        env={"PATH":os.defpath,"HOME":str(scratch)}
        def exchange(messages):
            req="".join(json.dumps(m)+"\n" for m in messages)
            p=subprocess.run(command,input=req,capture_output=True,text=True,env=env,cwd=scratch,check=True)
            raw=[json.loads(l) for l in p.stdout.splitlines()]
            self.assertTrue(all(r['ok'] for r in raw),raw)
            return [r['result'] for r in raw]
        source="Cooling\r\n铜 alloy: 7".encode()
        rec,view=exchange([{"op":"ingest","source":{"base64":base64.b64encode(source).decode()}},
                           {"op":"prepare","session":"clipboard","prompt":"alloy cooling","public_inputs":{"p":"copper"}}])
        direct=WikiMemory(self.store,"cli",engine="r01")
        self.assertEqual(view["index"],direct.read("INDEX.md","clipboard"))
        self.assertEqual(exchange([{"op":"search","session":"clipboard","query":"铜"}])[0],direct.search("铜","clipboard"))
        with (deployed/"plugin/engines/evidence.py").open("a") as f:
            f.write("\n# changed\n")
        bad=subprocess.run(command,input="",capture_output=True,text=True,env=env,cwd=scratch)
        self.assertEqual(bad.returncode,0,bad.stderr)


if __name__=="__main__":
    unittest.main()
