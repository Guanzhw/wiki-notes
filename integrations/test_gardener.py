import json
import os
from pathlib import Path
import subprocess
import sys
import time
import tempfile
import unittest
from unittest.mock import patch

from integrations.bridge import run_request, shared_projects, store_path
from integrations.gardener import GARDENER_REF, checked_review, review
from integrations.codex import install as codex
from integrations.opencode import install as opencode


def calls(host, name, args, payload, success=True):
    content = {"content": [{"type":"text", "text":json.dumps(payload)}]}
    if host == "pi":
        return [{"type":"tool_execution_start", "toolCallId":"a", "args":args},
                {"type":"tool_execution_end", "toolCallId":"a", "toolName":name, "result":content, "isError":not success}]
    if host == "codex":
        return [{"type":"item.completed", "item":{"type":"mcp_tool_call", "server":"wiki_notes",
                 "tool":name, "arguments":args, "result":content, "status":"completed" if success else "failed"}}]
    return [{"type":"tool_use","part":{"tool":name,"state":{"input":args,"status":"completed" if success else "error",
                                                           "output":json.dumps(payload)}}}]


class GardenerTests(unittest.TestCase):
    def test_review_requires_project_evidence_and_resolved_writes(self):
        for host in ("pi", "codex", "opencode"):
            guide = calls(host, "wiki_read", {"ref":GARDENER_REF}, "guide")
            read = calls(host, "wiki_read", {"ref":"page"}, {"ref":"page","text":"evidence"})
            edit = calls(host, "wiki_edit", {"ref":"page"}, {"ref":"page"})
            conflict = calls(host, "wiki_edit", {"ref":"page"}, {"conflict":True, "ref":"page"})
            failed = calls(host, "wiki_edit", {"ref":"page"}, "missing", False)
            with self.subTest(host=host):
                for events in ([], guide, read + conflict, read + failed):
                    with self.assertRaises(ValueError):
                        checked_review(events)
                checked_review(read + edit)
                checked_review(calls(host, "wiki_search", {"query":"absent"}, []))
                checked_review(guide + read)
                for refs in ([GARDENER_REF], [GARDENER_REF, GARDENER_REF]):
                    with self.assertRaisesRegex(ValueError, "no successful project lookup"):
                        checked_review(calls(host, "wiki_read", {"refs":refs}, "guide"))
                checked_review(calls(host, "wiki_read", {"refs":[GARDENER_REF, "page"]}, "ok"))

    def test_reported_write_failure_keeps_review_pending_without_guessing_from_later_text(self):
        for host in ("pi", "codex", "opencode"):
            read = calls(host, "wiki_read", {"ref":"page"}, "project")
            for count in (1, 2, 5):
                hunks = [{"before":str(i), "after":"new"} for i in range(count)]
                failed = calls(host, "wiki_edit", {"ref":"p", "edits":hunks}, {"conflict":True})
                other = calls(host, "wiki_edit", {"ref":"q", "edits":hunks}, {"ref":"q"})
                with self.assertRaisesRegex(ValueError, "unresolved write"):
                    checked_review(read + failed + other)
                checked_review(read + other)
                for atomic in (True, False):
                    batch = calls(host, "wiki_batch", {"atomic": atomic},
                                  {"ok": False, "committed": not atomic, "items": [{"conflict": True}]})
                    with self.assertRaisesRegex(ValueError, "unresolved write"):
                        checked_review(read + batch)

    @unittest.skipIf(os.name == "nt", "uses an executable fixture script")
    def test_clock_stop_and_restart_never_runs_two_hosts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = root / "checkout"
            project.mkdir()
            env = dict(os.environ, WIKI_NOTES_STORE="./notes")
            host = root / "pi"
            events = calls("pi", "wiki_read", {"ref":"page"}, {"text":"test"})
            host.write_text("#!" + sys.executable + "\nfrom pathlib import Path\nimport os,time\n"
                "p=Path('count');p.write_text((p.read_text() if p.exists() else '') + '1')\n"
                "Path('binding').write_text(os.environ['WIKI_NOTES_STORE'])\n"
                "while not Path('finish').exists(): time.sleep(.02)\n"
                + "\n".join("print("+repr(json.dumps(e))+")" for e in events))
            host.chmod(0o755)
            command=[sys.executable, "-B", str(Path(__file__).with_name("gardener.py")),
                     "--project", str(project), "--host", "pi", "--executable", str(host)]
            clock=subprocess.Popen(command+["--every-minutes",".001"], env=env, cwd=root,
                                   stdout=subprocess.PIPE,text=True)
            try:
                self.assertEqual(clock.stdout.readline().strip(),"unchanged")
                with patch.dict(os.environ, WIKI_NOTES_STORE=str(root/"notes")):
                    run_request(project, {"op":"create","text":"rule"})
                deadline = time.monotonic()+5
                while not (project/"binding").exists() and time.monotonic()<deadline:
                    time.sleep(.02)
                self.assertEqual((project/"binding").read_text(),str(root/"notes"))
                clock.kill()
                clock.wait(timeout=5)
                restarted=subprocess.run(command, env=env, cwd=root, capture_output=True,text=True,check=True)
                self.assertEqual(restarted.stdout.strip(),"already running")
                self.assertEqual((project/"count").read_text(),"1")
            finally:
                (project/"finish").touch()
                if clock.poll() is None:
                    clock.terminate()
                clock.wait(timeout=5)
                # The independent worker retains stdout until it commits.
                clock.stdout.read()
                clock.stdout.close()
            self.assertEqual(subprocess.check_output(command,env=env,cwd=root,text=True).strip(),"unchanged")

    def test_failures_retry_and_concurrent_edits_remain_pending(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, WIKI_NOTES_STORE=tmp):
            project = Path(tmp)
            obj = run_request(project, dict(op="create", text="initial"))
            with self.assertRaises(ValueError):
                review(project, [sys.executable, "-c", "print('wiki tools unavailable')"])
            def change(*_):
                self.assertEqual(review(project, ["unused"]), "already running")
                run_request(project, dict(op="edit",ref=obj["ref"],before="initial",after="updated"))
            with patch("integrations.gardener.run_host", side_effect=change):
                self.assertEqual(review(project, ["fixture"]), "review completed")
            with patch("integrations.gardener.run_host"):
                self.assertEqual(review(project, ["fixture"]), "review completed")
                self.assertEqual(review(project, ["fixture"]), "unchanged")

    def test_source_metadata_updates_schedule_review(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, WIKI_NOTES_STORE=tmp), patch("integrations.gardener.run_host"):
            project = Path(tmp)
            for meta in ({"title":"A"},{"title":"B"},{"description":"Superseded; see B"}):
                run_request(project, dict(op="create",kind="source",text="same evidence",**meta))
                self.assertEqual(review(project,["fixture"]), "review completed")
                self.assertEqual(review(project,["fixture"]), "unchanged")

    def test_renamed_installation_preserves_old_settings(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"XDG_DATA_HOME":tmp}, clear=True):
            project = Path(tmp)
            self.assertEqual(store_path().name, "wiki-notes")
            (project/"wiki-memory").mkdir()
            self.assertEqual(store_path().name, "wiki-memory")
            for name in ("memory", "notes"):
                (project/f".wiki-{name}.json").write_text(json.dumps({"shared_projects":{name:"peer"}}))
                self.assertEqual(shared_projects(project), {name:"peer"})
            path = codex.update(project)
            path.write_text(path.read_text().replace("wiki-notes","wiki-memory").replace("wiki_notes","wiki_memory"))
            for _ in range(2):
                codex.update(project)
                self.assertEqual(path.read_text().count("[mcp_servers.wiki_notes]"), 1)
                self.assertNotIn("[mcp_servers.wiki_memory]", path.read_text())
            new = opencode.install(project)
            old = new.with_name("wiki-memory.js")
            old.write_text(new.read_text().replace("Generated by wiki-notes","Generated by wiki-memory"))
            new.unlink()
            self.assertTrue(opencode.install(project).exists())
            self.assertFalse(old.exists())
