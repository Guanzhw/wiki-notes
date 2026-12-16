"""Read the same stage in the R07 experimental host and the portable plugin, offline."""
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


class FirstFacadeTests(SwitchingFixture, unittest.TestCase):
    engine = "r07"
    adapter_folder = "first_wiki"

    def test_default_reopens_r01_only_projects_and_creates_new_projects_in_r07(self):
        def cli(project, *messages):
            cmd = [sys.executable,"-IB",str(ROOT/"plugin/wiki_memory.py"),"--store",str(self.store),"--project",project]
            result = subprocess.run(cmd,cwd=self.root,input="".join(json.dumps(m)+"\n" for m in messages),
                                    text=True,capture_output=True,check=True)
            replies = [json.loads(line) for line in result.stdout.splitlines()]
            self.assertTrue(all(reply["ok"] for reply in replies),replies)
            return [reply["result"] for reply in replies]

        legacy = WikiMemory(self.store,"legacy",engine="r01")
        saved = legacy.ingest(b"Copper test recorded in the old project.")
        legacy.prepare("existing","Copper test")
        request = {"op":"read","session":"existing","ref":saved["source_path"]}
        self.assertEqual(cli("legacy",request),["Copper test recorded in the old project."])
        self.assertEqual(WikiMemory(self.store,"legacy").read(saved["source_path"],"existing"),cli("legacy",request)[0])

        source = "# Copper\r\nMixed blue and grey.\r\n"
        _, new_view = cli("new",{"op":"ingest","source":source},
                           {"op":"prepare","session":"fresh","prompt":"Copper"})
        self.assertEqual(new_view["first_wiki"]["sources"],1)
        self.assertEqual(WikiMemory(self.store,"new").read("INDEX.md","fresh"),new_view["index"])
        self.assertEqual(WikiMemory(self.store,"new",engine="r07").read("INDEX.md","fresh"),new_view["index"])
        # Both states exist for a single key. Explicit binding still opens either one.
        new_version = WikiMemory(self.store,"legacy",engine="r07")
        self.assertEqual(new_version.list_files(),["INDEX.md"])
        new_version.ingest(b"The new project branch.")
        self.assertEqual(WikiMemory(self.store,"legacy").list_files(),new_version.list_files())
        self.assertEqual(cli("legacy",{"op":"list"}),[new_version.list_files()])
        self.assertEqual(WikiMemory(self.store,"legacy",engine="r01").read(saved["source_path"],"existing"),
                         "Copper test recorded in the old project.")

    def compare_first(self, session, files):
        shutil.rmtree(self.work)
        self.work.mkdir()
        for key, value in files.items():
            (self.work / key).write_bytes(value)
        form = packet("solve")
        out = self.root / f"solve-{self.step}"
        self.step += 1
        observed = {}
        before = contents(self.memory)

        def actor(body, root, spool):
            native = self.Stage(root, "solve", self.root/"tools.jsonl")
            names = json.loads(native.call("list_files", {"area":"memory"}))
            observed["index"] = native.index().read_text(encoding="utf-8")
            observed["files"] = contents(root/"memory")
            observed["read"] = {n:native.call("read_file", {"area":"memory","path":n}) for n in names}
            observed["search"] = {q:json.loads(native.call("search_memory",{"query":q}))
                                  for q in ("冰蓝", "material", "LOT", "decoy-current", "")}
            (spool/"fake.json").write_text('{"status":"ok"}')
            return {"status":"ok"}

        self.ref.candidate(form, self.stage, out, actor)
        evidence = json.loads((out/"fake.json").read_bytes())
        view = self.wiki.prepare(session, form["prompt"], files)
        self.assertEqual(view["index"],observed["index"])
        self.assertEqual(view["anchors"],public_fields(evidence["evidence_wiki"]["anchors"]))
        self.assertEqual(view["branch"],evidence["adaptive_wiki"]["branch"])
        self.assertEqual(view["matched"],evidence["adaptive_wiki"]["matched"])
        self.assertEqual(view.get("coverage"),evidence["adaptive_wiki"].get("coverage"))
        if "first_wiki" in evidence:
            self.assertEqual(view["first_wiki"],{k:evidence["first_wiki"][k]
                             for k in ("sources",)})
        else:
            self.assertNotIn("first_wiki",view)

        self.assertEqual(self.wiki.list_files(session),list(observed["read"]))
        for name, value in observed["read"].items():
            self.assertEqual(self.wiki.read("[["+name+"|source]]",session),value)
        for q, hits in observed["search"].items():
            self.assertEqual(self.wiki.search(q,session),hits)
        root, _ = self.wiki._snapshot(session)
        files_seen = contents(root)
        # A root-only view can be supplied by the facade in memory.
        files_seen["INDEX.md"] = observed["files"]["INDEX.md"]
        self.assertEqual(files_seen,observed["files"])
        self.assertEqual(contents(self.wiki._snapshot()[0]), before)
        self.assertEqual(contents(self.memory), before)
        return view, evidence

    def test_partial_inputs_remain_session_local_and_archive_uses_exact_bytes(self):
        empty, _ = self.compare_first("empty", {})
        self.assertEqual(self.wiki.list_files("empty"),["INDEX.md"])
        source = "# Material batch\r\n冰蓝: 3 layers, finish at 55.\r\n".encode()
        inserted = self.ingest(source)
        self.assertFalse(self.ingest(source)["created"])
        first, _ = self.compare_first("first", {"order.txt":b"decoy-current"})
        self.assertEqual(first["first_wiki"]["sources"],1)
        self.assertIn("冰蓝",first["index"])
        self.assertEqual(self.wiki.search("decoy-current","first"),[])
        self.assertEqual(self.wiki.read("INDEX.md","empty"),empty["index"])
        current, _ = self.compare_first("duplicate-current", {"renamed.md":source})
        self.assertNotIn("first_wiki",current)
        self.assertNotEqual(first["index"],self.wiki.read(MIRROR,"first"))
        filed = {"past_task":"File lot 55", "past_inputs":{}, "own_submission":{"coating":"amber"}}
        self.ingest(json.dumps(filed).encode())
        later, _ = self.compare_first("later", {})
        self.assertNotIn("first_wiki",later)
        reopened = WikiMemory(self.store,"workshop",engine="r07")
        self.assertEqual(reopened.read("INDEX.md","first"),first["index"])
        self.assertEqual(WikiMemory(self.store,"another",engine="r07").list_files(),["INDEX.md"])

    def test_oversize_material_without_reuse_then_exact_current_copy(self):
        self.ingest(self.large)
        self.compare_first("oversized", {"different.txt":b"decoy-current"})
        self.compare_first("matching", {"copy.csv":self.large})
        self.assertNotIn("briefs/S1.md",self.wiki.list_files("oversized"))
        self.assertIn("briefs/S1.md",self.wiki.list_files("matching"))
        self.assertNotIn("briefs/S1.md",self.wiki.list_files())

    def test_already_visible_fact_and_multiple_short_sources(self):
        self.ingest(b"Alloy cooling is 51 degrees")
        complete, _ = self.compare_first("unchanged", {})
        self.assertIn("Alloy cooling is 51 degrees",complete["index"])
        self.assertNotIn("first_wiki",complete)
        multiline = b"Other lot data\r\nrow A = 1\r\nrow B = 2\r\n"
        self.ingest(multiline)
        result, _ = self.compare_first("both", {})
        self.assertEqual(result["first_wiki"]["sources"],2)
        self.assertIn(multiline.decode().replace("\r\n","\n"),result["index"])
        self.assertIn("Alloy cooling is 51 degrees",result["index"])

    def test_sum_with_source_labels_controls_opening_and_relocated_cli(self):
        first = b"LOT A\n" + b"field,measure\n" * 105
        self.ingest(first)
        before, _ = self.compare_first("one", {})
        self.assertEqual(before["first_wiki"]["sources"],1)
        self.ingest(first.replace(b"LOT A",b"LOT B"))
        both, _ = self.compare_first("two", {})
        self.assertNotIn("first_wiki",both)
        self.assertEqual(self.wiki.read("INDEX.md","one"),before["index"])
        self.assertEqual(hashlib.sha256((ROOT.parents[1]/"candidates/first_wiki/adapter.py").read_bytes()).hexdigest(),
                         "4417ebc4b08a6b043ff063dddc7bcf66ab838a9254b6e5d8e040dc9aa7883eb4")
        base = self.root / "relocated"
        for name in ("plugin/wiki_memory.py", "plugin/__init__.py","plugin/engines/objects.py", "plugin/engines/first.py",
                     "plugin/engines/adaptive.py", "plugin/engines/compact.py",
                     "plugin/engines/evidence.py", "plugin/engines/source_wiki.py"):
            target = base/name
            target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(ROOT/name,target)
        cmd = [sys.executable,"-IB",str(base/"plugin/wiki_memory.py"),"--engine","r07",
               "--project","workshop","--store",str(self.store)]
        env = {"HOME":str(self.root),"PATH":os.defpath}
        req = {"op":"read","session":"one","ref":"INDEX.md"}
        returned = subprocess.run(cmd,cwd=self.root,env=env,input=json.dumps(req)+"\n",
                                  text=True,capture_output=True,check=True)
        self.assertEqual(json.loads(returned.stdout)["result"],before["index"])
        with (base/"plugin/engines/first.py").open("ab") as f:
            f.write(b"\n# edited")
        invalid = subprocess.run(cmd,cwd=self.root,env=env,text=True,input="",capture_output=True)
        self.assertEqual(invalid.returncode,0,invalid.stderr)


if __name__ == "__main__":
    unittest.main()
