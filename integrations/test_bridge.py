import json
import os
import re
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from integrations.bridge import project_key


BRIDGE = Path(__file__).with_name("bridge.py")


class HostBridgeTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.store = self.root / "memory"
        self.project = self.root / "project with spaces"
        self.project.mkdir()

    def call(self, directory, *requests, **overrides):
        data = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in requests)
        env = dict(os.environ, WIKI_NOTES_STORE=str(self.store), WIKI_NOTES_PROJECT="")
        child = subprocess.run([sys.executable, "-B", str(BRIDGE), "--project-dir", str(directory)],
                               input=data, encoding="utf-8", capture_output=True, check=True,
                               env={**env, **overrides})
        return [json.loads(line) for line in child.stdout.splitlines()]

    def test_fixture_writes_stay_local_under_inherited_user_bindings(self):
        for prefixes in (("NOTES",), ("MEMORY",), ("NOTES", "MEMORY")):
            user = self.root / "simulated user"
            with self.subTest(prefixes=prefixes), patch.dict(os.environ):
                for prefix in ("NOTES", "MEMORY"):
                    for key, value in (("STORE", str(user / prefix)), ("PROJECT", "personal")):
                        name = f"WIKI_{prefix}_{key}"
                        if prefix in prefixes:
                            os.environ[name] = value
                        else:
                            os.environ.pop(name, None)
                page, shared = self.call(self.project, {"op": "create", "text": "local"},
                                         {"op": "create", "project": "peer", "text": "shared"})
                self.assertFalse(user.exists())
                self.assertTrue(self.store.is_dir())
                self.assertTrue(page["result"]["project"].startswith("repo-"))
                self.assertEqual(shared["result"]["project"], "peer")

    def test_projects_cross_process_and_current_views(self):
        subprocess.run(["git", "init", "-q", str(self.project)], check=True)
        subdir = self.project / "src"
        subdir.mkdir()
        first = self.call(self.project, {"op": "ingest", "source": "测试端口是 8317。"})[0]
        self.assertTrue(first["ok"])
        prepared = self.call(subdir, {"op": "prepare", "session": "pi:one", "prompt": "当前端口？"})[0]
        self.assertIn("8317", prepared["result"]["index"])
        self.assertNotIn(str(self.root), json.dumps(prepared, ensure_ascii=False))
        self.call(subdir, {"op": "ingest", "source": "新的端口是 8461。"})
        old, latest = self.call(self.project,
            {"op": "search", "query": "8461", "session": "pi:one"}, {"op": "search", "query": "8461"})
        self.assertEqual(old["result"], latest["result"])
        self.assertTrue(latest["result"])
        other = self.root / "other"
        other.mkdir()
        self.assertEqual(self.call(other, {"op": "search", "query": "8317"})[0]["result"], [])

    def test_shared_navigation_and_portable_sources(self):
        web = self.root / "web"
        web.mkdir()
        for repo in (self.project, web):
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            (repo / ".wiki-memory.json").write_text(json.dumps({"shared_projects": {
                "payments": "退款约定", "observability": "追踪字段"}}), encoding="utf-8")

        def call(repo, op, **args):
            reply, = self.call(repo, {"op": op, **args})
            self.assertTrue(reply["ok"], reply)
            return reply["result"]

        local = call(self.project, "ingest", source="start mock gateway")
        shared = call(self.project, "ingest", project="payments", source="reuse the idempotency key")
        nested = web / "src"
        nested.mkdir()
        view = call(nested, "prepare", prompt="", session="web")
        for text in ("payments", "退款约定", "observability", "追踪字段"):
            self.assertIn(text, view["index"])
        self.assertNotIn("idempotency", view["index"])
        self.assertEqual(call(web, "search", query="mock gateway"), [])
        hits = call(web, "search", query="idempotency", project="payments", default_session="web")
        self.assertIn(shared["source_ref"], [row["ref"] for row in hits])
        self.assertEqual(call(web, "read", ref=shared["source_ref"], default_session="web"), "reuse the idempotency key")
        self.assertEqual(call(web, "read", ref=local["source_ref"]), "start mock gateway")
        call(web, "prepare", project="payments", session="pinned", prompt="")
        call(web, "delete", ref=shared["source_ref"])
        self.assertEqual(call(self.project, "search", project="payments", query="idempotency"), [])
        self.assertNotIn(shared["source_ref"], call(web, "list", project="payments", session="pinned"))

    def test_mutual_index_and_local_writes(self):
        peer = self.root / "peer"
        peer.mkdir()
        config = ".wiki-memory.json"
        for directory, target in [(self.project, "payments"), (peer, "web")]:
            (directory / config).write_text(json.dumps({"shared_projects": {
                target: {"description": "shared protocol", "mode": "index"},
                "archive": "historical notes"}}))

        def call(directory, name, op, **args):
            response, = self.call(directory, {"op": op, **args}, WIKI_NOTES_PROJECT=name)
            self.assertTrue(response["ok"], response)
            return response["result"]

        local = call(self.project, "web", "ingest", source="mock gateway")
        shared = call(peer, "payments", "ingest", source="repeat with same key")
        for directory, name, other, text in [(peer, "payments", "web", "mock gateway"),
                                             (self.project, "web", "payments", "repeat with same key")]:
            view = call(directory, name, "prepare", session="s", prompt="routing")["index"]
            self.assertEqual(view.count("### Shared INDEX"), 1)
            self.assertIn(text, view)
            links = re.findall(r"\[\[wiki://[^\]]+\]\]", view)
            original, = [link for link in links if "/originals/" in link]
            self.assertTrue(original.startswith("[[wiki://" + other + "/"))
            self.assertEqual(call(directory, name, "read", ref=original), text)
        call(peer, "payments", "delete", ref=shared["source_ref"])
        self.assertFalse(self.call(self.project, {"op":"read", "ref":original}, WIKI_NOTES_PROJECT="web")[0]["ok"])
        refreshed = call(self.project, "web", "prepare", session="s", prompt="routing")["index"]
        self.assertNotIn("repeat with same key", refreshed)
        self.assertEqual(call(self.project, "web", "read", ref=local["source_ref"]), "mock gateway")

    def test_linked_git_worktrees_share_memory(self):
        subprocess.run(["git", "init", "-q", str(self.project)], check=True)
        subprocess.run(["git", "-C", str(self.project), "-c", "user.name=Fixture",
                        "-c", "user.email=fixture@example.invalid", "commit", "--allow-empty",
                        "-qm", "fixture"], check=True)
        linked = self.root / "worktree"
        subprocess.run(["git", "-C", str(self.project), "worktree", "add", "--quiet",
                        "--detach", str(linked)], check=True)
        with patch.dict(os.environ, {"WIKI_NOTES_PROJECT": ""}):
            self.assertEqual(project_key(linked), project_key(self.project))

    def test_explicit_key_across_unversioned_projects(self):
        sibling = self.root / "independent"
        sibling.mkdir()
        env = {"WIKI_NOTES_PROJECT": "shared-demo"}
        self.call(self.project, {"op": "ingest", "source": "跨宿主通用"}, **env)
        error, malformed, hits = self.call(sibling, {"op": "not-a-tool"}, {"op": "search", "query": 42},
                                {"op": "search", "query": "跨宿主"}, **env)
        self.assertFalse(error["ok"])
        self.assertFalse(malformed["ok"])
        self.assertTrue(hits["result"])


if __name__ == "__main__":
    unittest.main()
