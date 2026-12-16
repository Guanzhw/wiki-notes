"""R04 plugin comparisons with the exact frozen selective and compact implementations."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

if __package__:
    from .test_adaptive_facade import ROOT, MIRROR, SwitchingFixture, WikiMemory
else:
    from test_adaptive_facade import ROOT, MIRROR, SwitchingFixture, WikiMemory

ADAPTER_SHA = "12f6c568087de61f4bc95813833a848142e56445aa7b3a545e0c3a18d462955e"


def submission(name, attachments, feedback):
    return json.dumps({"past_task":name, "past_inputs":attachments, "own_submission":{"grade":"yellow"},
                       "observed_feedback":feedback},ensure_ascii=False).encode()


class SelectiveFacadeTests(SwitchingFixture, unittest.TestCase):
    engine = "r04"
    adapter_folder = "selective_wiki"
    proof_key = "selective_wiki"

    def test_both_frozen_paths_and_full_projected_book(self):
        self.assertEqual(hashlib.sha256(Path(self.ref.__file__).read_bytes()).hexdigest(),ADAPTER_SHA)
        self.compare("first",{},"r01")
        source=submission("Select colour",{"large.csv":self.large.decode(),"brief.txt":"An unshared small note."},
                          "Measured rock: 31.\r\nNew measurement?")
        self.ingest(source)
        self.ingest(source)
        ordinary=self.compare("ordinary",{"new-name.csv":self.large+b"\n"},"r01")
        shared=self.compare("shared",{"copy.csv":self.large},"r02")
        self.assertEqual(ordinary["matched"],{})
        self.assertTrue(shared["matched"][hashlib.sha256(self.large).hexdigest()]["also_current"])
        self.assertTrue("briefs/D2.md" in self.wiki.list_files("shared"))
        self.assertIn("An unshared small note.",self.wiki.read("[[briefs/D2]]","shared"))
        self.assertIn("## Returned feedback",self.wiki.read("[[briefs/S1]]","shared"))
        self.assertNotIn("## Submitted artifact",self.wiki.read("[[briefs/S1]]","shared"))
        self.assertEqual(self.wiki.read(MIRROR,"shared"),self.wiki.read("INDEX.md","shared"))
        self.assertNotIn("briefs/D2.md",self.wiki.list_files("ordinary"))
        self.assertNotIn("briefs/D2.md",self.wiki.list_files())
        self.ingest(submission("Repeat filing",{"renamed.csv":self.large.decode()},"New measured 44."))
        historical=self.compare("historic",{},"r02")
        self.assertFalse(historical["matched"][hashlib.sha256(self.large).hexdigest()]["also_current"])
        self.assertEqual(self.wiki.read("INDEX.md","ordinary"),ordinary["index"])
        self.assertEqual(self.wiki.read(MIRROR,"shared"),shared["index"])

    def test_threshold_counts_characters_and_sessions_remain_isolated(self):
        exact="蓝"*3000
        large=exact+"色"
        self.ingest(submission("Tint samples",{"border":exact,"one more":large},"Complete"))
        self.compare("limit",{"current":exact.encode()},"r01")
        self.compare("beyond",{"current":large.encode()},"r02")
        with ThreadPoolExecutor(max_workers=2) as pool:
            a=pool.submit(self.wiki.prepare,"one","tint",{})
            b=pool.submit(self.wiki.prepare,"two","tint",{"another.txt":large})
            self.assertEqual([a.result()["branch"],b.result()["branch"]],["r01","r02"])
        self.assertNotIn("briefs/D1.md",self.wiki.list_files("one"))
        self.assertIn("briefs/D1.md",self.wiki.list_files("two"))
        reopened=WikiMemory(self.store,"workshop",engine="r04")
        self.assertEqual(reopened.read(MIRROR,"two"),b.result()["index"])
        alternate=WikiMemory(self.store,"workshop",engine="r03")
        self.assertEqual(alternate.list_files(),["INDEX.md"])

    def test_minimal_cli_without_experiment_harness(self):
        target=self.root/"relocated"
        for name in ("plugin/__init__.py","plugin/engines/objects.py","plugin/wiki_memory.py","plugin/engines/source_wiki.py",
                     "plugin/engines/evidence.py","plugin/engines/compact.py","plugin/engines/adaptive.py"):
            path=target/name;path.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(ROOT/name,path)
        home=self.root/"blank";home.mkdir()
        command=[sys.executable,"-IB",str(target/"plugin/wiki_memory.py"),"--store",str(self.store),
                 "--project","headless","--engine","r04"]
        def invoke(rows):
            p=subprocess.run(command,input="".join(json.dumps(r)+"\n" for r in rows),capture_output=True,text=True,
                             cwd=home,env={"HOME":str(home),"PATH":os.defpath},check=True)
            records=[json.loads(l) for l in p.stdout.splitlines()]
            self.assertTrue(all(r["ok"] for r in records),records)
            return [r["result"] for r in records]
        src=submission("Sample panels",{"sheet":self.large.decode(),"note":"public test record."},"Observed")
        plain,marked=invoke([{"op":"ingest","source":src.decode()},{"op":"prepare","session":"p","prompt":"panels"},
                             {"op":"prepare","session":"q","prompt":"panels","public_inputs":{"duplicate":self.large.decode()}}])[1:]
        self.assertEqual([plain["branch"],marked["branch"]],["r01","r02"])
        page,=invoke([{"op":"read","session":"q","ref":"[[briefs/D2|small note]]"}])
        self.assertIn("public test record.",page)


if __name__=="__main__":
    unittest.main()
