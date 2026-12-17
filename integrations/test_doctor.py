"""Doctor must explain the same bindings as the bridge without opening a project."""
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from integrations.bridge import bound_project, run_request, store_path
from integrations.doctor import ROOT, status
from plugin.wiki_notes import WikiNotes
from research.legacy.plugin import wiki_memory as old


def tree(root):
    return {p.relative_to(root): (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
            for p in root.rglob("*")}


class DoctorProperties(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.directory = self.root / "example project"
        self.directory.mkdir()
        self.store = self.root / "store"
        self.env = {key: val for key, val in os.environ.items() if not key.startswith(("WIKI_NOTES_", "WIKI_MEMORY_"))}
        self.env.update(WIKI_NOTES_STORE=str(self.store), WIKI_NOTES_PROJECT="test", EXAMPLE_TOKEN="not-for-output")

    def inspect(self):
        before = tree(self.root)
        result = subprocess.check_output(
            [sys.executable, "-IB", str(ROOT / "integrations/doctor.py")],
            cwd=self.directory, env=self.env, encoding="utf-8")
        self.assertNotIn("not-for-output", result)
        self.assertEqual(before, tree(self.root))
        return json.loads(result)

    def test_empty_legacy_and_current_are_read_only_for_each_binding(self):
        for engine, key in (("r01", "test"), ("r07", "repo-" + "b" * 64)):
            self.env["WIKI_NOTES_PROJECT"] = key
            initial = self.inspect()
            self.assertEqual(initial["runtime"]["scope"], "doctor")
            self.assertEqual(initial["runtime"]["running_host"], "not_inspected")
            self.assertEqual(initial["runtime"]["version"], json.loads((ROOT / "package.json").read_text())["version"])
            self.assertEqual(initial["project"]["state"], "empty")
            self.assertEqual(initial["project"]["key"], key)
            self.assertEqual(initial["store"], {"path": str(self.store), "source": "WIKI_NOTES_STORE"})
            destination = Path(initial["project"]["directory"])
            self.assertFalse(destination.exists())
            old.route_request(self.store, key, {"op": "create", "text": "not-for-output"}, engine=engine)
            legacy = self.inspect()["project"]
            self.assertEqual(legacy["state"], "legacy_only")
            self.assertEqual(list(legacy["legacy"]), [engine])
            self.assertFalse(destination.exists())
            # Only this explicit operation is allowed to perform a migration.
            WikiNotes(self.store, key).list_files()
            current = self.inspect()["project"]
            self.assertEqual(current["state"], "current")
            self.assertEqual(current["legacy"], legacy["legacy"])
            self.assertTrue((destination / "notes.sqlite3").is_file())

    def test_config_origin_mode_and_override_match_injected_peers(self):
        self.store.mkdir()
        user = {"peer": {"mode":"index", "description":"not-for-output"}, "books":"library", "test":"self"}
        (self.store / "config.json").write_text(json.dumps({"shared_projects":user, "unrelated":"not-for-output"}))
        for file in (".wiki-memory.json", ".wiki-notes.json"):
            for local in ({}, {"peer":"override"}, {"peer":{"description":"guide","mode":"index"}}):
                with self.subTest(file=file, local=local):
                    config = self.directory / file
                    config.write_text(json.dumps({"shared_projects":local}))
                    report = self.inspect()["shared_projects"]
                    self.assertEqual(report["project_config"], str(config))
                    self.assertEqual(set(report["effective"]), {"peer","books"})
                    self.assertEqual(report["user"]["peer"], "index")
                    self.assertEqual(report["effective"]["books"], {"source":"user","mode":"link"})
                    result = report["effective"]["peer"]
                    self.assertEqual(result["source"], "project" if local else "user")
                    with patch.dict(os.environ, self.env):
                        index = run_request(self.directory, {"op":"prepare"})["index"]
                    self.assertEqual("### Shared INDEX — peer" in index, result["mode"] == "index")

    def test_implicit_project_and_legacy_store_variables_match_the_bridge(self):
        self.env.pop("WIKI_NOTES_PROJECT")
        self.env["WIKI_MEMORY_STORE"] = self.env.pop("WIKI_NOTES_STORE")
        for name in (None, "explicit"):
            if name:
                self.env["WIKI_MEMORY_PROJECT"] = name
            with patch.dict(os.environ, self.env, clear=True), patch("sqlite3.connect", side_effect=AssertionError):
                data = status(self.directory)
                self.assertEqual(data["store"], {"path":str(store_path()), "source":"WIKI_MEMORY_STORE"})
                self.assertEqual(data["project"]["key"], bound_project(self.directory))
                self.assertEqual(data["project"]["source"], "WIKI_MEMORY_PROJECT" if name else "auto")
        self.assertFalse(self.store.exists())

    def test_bad_config_identifies_file_without_printing_contents(self):
        self.store.mkdir()
        for path in (self.store / "config.json", self.directory / ".wiki-notes.json"):
            for invalid in (["not-for-output"], {"shared_projects":{"peer":{"mode":"not-for-output"}}}):
                path.write_text(json.dumps(invalid))
                with patch.dict(os.environ,self.env), self.assertRaises(ValueError) as result:
                    status(self.directory)
                self.assertIn(str(path),str(result.exception))
                self.assertNotIn("not-for-output",str(result.exception))
            path.unlink()
