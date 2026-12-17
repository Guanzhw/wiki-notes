import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from plugin.wiki_notes import route_request


BRIDGE = Path(__file__).with_name("bridge.py")


class UserSharedProjectsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = self.root / "store"
        self.store.mkdir()
        self.project = self.root / "project"
        self.project.mkdir()
        self.env = dict(os.environ, WIKI_NOTES_PYTHON=sys.executable,
                        WIKI_NOTES_STORE=str(self.store), WIKI_NOTES_PROJECT="")

    def prepare(self, directory, store=None):
        child = subprocess.run(
            [sys.executable, "-X", "utf8", "-B", str(BRIDGE), "--project-dir", str(directory)],
            input=json.dumps({"op": "prepare", "session": "s", "prompt": ""}) + "\n",
            text=True, encoding="utf-8", capture_output=True, check=True,
            env={**self.env, "WIKI_NOTES_STORE": str(store or self.store)})
        reply = json.loads(child.stdout)
        self.assertTrue(reply["ok"], reply)
        return reply["result"]["index"]

    def extension(self, directory, host, prompt=""):
        child = subprocess.run(
            ["node", str(Path(__file__).with_name("interop_fixture.mjs"))],
            input=json.dumps({"host": host, "action": "index_only", "prompt": prompt}),
            text=True, encoding="utf-8", capture_output=True, check=True,
            cwd=directory, env=self.env)
        return json.loads(child.stdout)["index"]

    def codex_index(self, directory):
        child = subprocess.run(
            [sys.executable, "-X", "utf8", "-B",
             str(Path(__file__).with_name("codex") / "session_start.py"),
             "--project-dir", str(directory)],
            input=json.dumps({"hook_event_name": "SessionStart", "source": "startup",
                              "session_id": "shared", "cwd": str(directory)}),
            text=True, encoding="utf-8", capture_output=True, check=True,
            cwd=directory, env=self.env)
        return json.loads(child.stdout)["hookSpecificOutput"]["additionalContext"]

    def mcp_search(self, directory, query):
        def request(number, method, **params):
            return {"jsonrpc": "2.0", "id": number, "method": method, "params": params}

        payloads = [
            request(1, "initialize", protocolVersion="2025-11-25", capabilities={},
                    clientInfo={"name": "shared-user-check", "version": "1"}),
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            request(2, "tools/call", name="wiki_search",
                    arguments={"project": "training-stability", "query": query}),
        ]
        child = subprocess.run(
            [sys.executable, "-X", "utf8", "-B", str(BRIDGE), "mcp", "--project-dir", str(directory)],
            input="\n".join(json.dumps(payload) for payload in payloads) + "\n",
            text=True, encoding="utf-8", capture_output=True, check=True,
            cwd=directory, env=self.env)
        reply = json.loads(child.stdout.splitlines()[-1])
        self.assertFalse(reply["result"]["isError"], reply)
        return json.loads(reply["result"]["content"][0]["text"])

    def test_global_links_apply_and_project_overrides_one_entry(self):
        (self.store / "config.json").write_text(json.dumps({"shared_projects": {
            "training-stability": "global description",
            "shared-archive": "global archive"}}), encoding="utf-8")
        (self.project / ".wiki-notes.json").write_text(json.dumps({"shared_projects": {
            "training-stability": "project description"}}), encoding="utf-8")

        index = self.prepare(self.project)
        self.assertIn("training-stability — project description", index)
        self.assertIn("shared-archive — global archive", index)
        self.assertNotIn("training-stability — global description", index)

        (self.project / ".wiki-notes.json").write_text("{\"shared_projects\":{}}", encoding="utf-8")
        index = self.prepare(self.project)
        self.assertIn("training-stability — global description", index)
        self.assertIn("shared-archive — global archive", index)

    def test_shared_links_are_grouped_before_any_shared_previews(self):
        from integrations.bridge import bound_project
        from unittest.mock import patch

        with patch.dict(os.environ, self.env):
            current = bound_project(self.project)
        for project in (current, "docs", "papers"):
            route_request(self.store, project, {"op": "create", "title": f"title-{project}", "text": "test"})
        for mode in ("index", "link"):
            for order in (("docs", "papers"), ("papers", "docs")):
                entries = {name: {"description": "guide", "mode": mode} if name == "docs" else "archive"
                           for name in order}
                (self.store / "config.json").write_text(json.dumps({"shared_projects": entries}))
                local, peers = self.prepare(self.project).split("\n## Shared projects\n")
                self.assertIn(f"title-{current}", local)
                self.assertNotIn("guide (project=", local)
                links = peers.partition("### Shared INDEX")[0]
                self.assertIn(f'docs — guide (project="docs", mode={mode})', links)
                self.assertIn('papers — archive (project="papers", mode=link)', links)
                self.assertEqual("title-docs" in peers, mode == "index")
                self.assertNotIn("title-papers", peers)
        for entries in ({}, {current: "self"}):
            (self.store / "config.json").write_text(json.dumps({"shared_projects": entries}))
            self.assertNotIn("## Shared projects", self.prepare(self.project))

    @unittest.skipUnless(shutil.which("node"), "Node is required for the OpenCode and Pi extensions")
    def test_user_shared_navigation_is_consistent_across_hosts_and_subdirectories(self):
        shared = self.store / "config.json"
        shared.write_text(json.dumps({"shared_projects": {"training-stability": {
            "description": "训练稳定性参考", "mode": "link"}}}), encoding="utf-8")
        peer = route_request(self.store, "training-stability",
                             {"op": "create", "title": "参考页", "text": "共享正文标记"})
        subdir = self.project / "src" / "nested"
        subdir.mkdir(parents=True)

        for directory in (self.project, subdir):
            for host in ("codex", "opencode", "pi"):
                index = self.codex_index(directory) if host == "codex" else self.extension(directory, host)
                local, peers = index.split("\n## Shared projects\n")
                self.assertIn("Directory preview", local)
                self.assertNotIn("training-stability", local)
                self.assertIn("training-stability — 训练稳定性参考", peers)
                self.assertIn("mode=link", peers)
                self.assertNotIn(str(self.root), index)
                self.assertNotIn("共享正文标记", index)

        # Shared navigation is readable from MCP without copying the shared body into local notes.
        hits = self.mcp_search(self.project, "共享正文标记")
        self.assertEqual(hits[0]["ref"], peer["ref"])
        self.assertNotIn("共享正文标记", self.prepare(self.project))
        # A project-level entry still wins in every host path because all hosts share the bridge.
        (self.project / ".wiki-notes.json").write_text(json.dumps({"shared_projects": {
            "training-stability": {"description": "项目覆盖", "mode": "link"}}}), encoding="utf-8")
        for directory in (self.project, subdir):
            self.assertIn("项目覆盖", self.codex_index(directory))
            self.assertIn("项目覆盖", self.extension(directory, "opencode"))
            self.assertIn("项目覆盖", self.extension(directory, "pi"))


if __name__ == "__main__":
    unittest.main()
