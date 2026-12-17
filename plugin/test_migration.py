"""Upgrade actual on-disk fixtures produced by the frozen pre-upgrade implementation."""

import base64
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory
from unittest import TestCase

from plugin.migration import native
from plugin.wiki_notes import WikiNotes, route_request
from research.legacy.plugin import wiki_memory as old


def fixture(root, project, engine, seed=1):
    def call(op, **kw):
        return old.route_request(root, project, dict(op=op, **kw), engine=engine)

    removed = call("create", kind="source", text="deleted text")
    call("prepare", prompt="", session="old")
    call("delete", ref=removed["ref"])
    page = call("create", title="端口", description="service", text="port 80")
    call("edit", ref=page["ref"], before="80", after="8443")
    source = call("create", kind="source", title="依据", description="手册", text=f"資料 {seed}\r\nL2\n")
    data = base64.b64encode(bytes(range(256)) * seed).decode()
    media = call("create", attachment={"filename": "图.pdf", "media_type": "application/pdf", "base64": data})
    links = f"导航\n[[{page['ref']}]] [[{source['source_path']}#L2|原件]]"
    call("edit", ref="INDEX.md", before="", after=links)
    return page, source, media, data, links, removed


def contents(path):
    return {p.relative_to(path): p.read_bytes() for p in path.rglob("*") if p.is_file()}


class MigrationProperties(TestCase):
    def test_live_data_and_links_round_trip_for_each_old_layout(self):
        for i, engine in enumerate(old.ENGINES, 1):
            name = f"共享 & lab {i}"
            with self.subTest(engine=engine), TemporaryDirectory() as tmp:
                root = Path(tmp)
                page, source, media, payload, links, deleted = fixture(root, name, engine, i)
                before = contents(root)
                notes = WikiNotes(root, name)
                self.assertEqual(notes.read("INDEX.md")["text"], links)
                self.assertEqual(notes.read(page["ref"])["revision"], 2)
                self.assertEqual(notes.read(page["ref"])["text"], "port 8443")
                self.assertEqual(notes.read(page["ref"])["description"], "service")
                self.assertEqual(notes.read(media["ref"])["data"], payload)
                self.assertEqual(notes.read(media["ref"])["filename"], "图.pdf")
                self.assertEqual(notes.read(source["ref"]), f"資料 {i}\r\nL2\n")
                self.assertEqual(notes.read(source["source_path"][:-3]), notes.read(source["ref"]))
                self.assertEqual(notes.search("手册")[0]["title"], "依据")
                self.assertEqual(
                    route_request(
                        root, "other", {"op": "read", "ref": f"[[{source['ref']}?view=old#L2|proof]]"}
                    ),
                    "L2",
                )
                with self.assertRaises(ValueError):
                    notes.read(deleted["ref"], session="old")
                self.assertEqual(notes.search("deleted text"), [])
                notes.request("edit", ref=page["ref"], before="8443", after="443")
                notes.delete(source["ref"])
                self.assertEqual(WikiNotes(root, name).read(page["ref"])["text"], "port 443")
                self.assertEqual(notes.search("手册"), [])
                self.assertEqual(before, {p: b for p, b in contents(root).items() if p.parts[0] != "notes"})
                # A checkout rollback still sees exactly the former database and content.
                self.assertEqual(
                    old.route_request(root, name, {"op": "read", "ref": page["ref"]}, engine=engine)["text"],
                    "port 8443",
                )

    def test_partial_copy_fails_before_publication_then_concurrent_open_imports_once(self):
        with TemporaryDirectory() as tmp:
            page, source, *_ = fixture(tmp, "lab", "r07")
            old_db = next(Path(tmp).rglob("sessions.sqlite3"))
            pdf = next((old_db.parent / "objects").glob("*.bin"))
            data = pdf.read_bytes()
            pdf.unlink()
            notes = WikiNotes(tmp, "lab")
            with self.assertRaises(FileNotFoundError):
                notes.list_files()
            self.assertFalse(list(Path(tmp).rglob("notes.sqlite3")))
            pdf.write_bytes(data)
            with ThreadPoolExecutor(6) as pool:
                reads = list(pool.map(lambda _: notes.list_files(), range(12)))
            self.assertTrue(all(r == reads[0] for r in reads))
            self.assertEqual(len(reads[0]), 4)
            self.assertEqual(len(list(Path(tmp).rglob("notes.sqlite3"))), 1)
            self.assertEqual(notes.read(page["ref"])["text"], "port 8443")
            self.assertEqual(notes.read(source["ref"]), "資料 1\r\nL2\n")

    def test_empty_r07_never_masks_populated_r01_even_for_repository_keys(self):
        for name in ("lab", "repo-" + "1" * 64):
            with self.subTest(name=name), TemporaryDirectory() as tmp:
                page = old.route_request(tmp, name, {"op": "create", "text": "keep"}, engine="r01")
                old.route_request(tmp, name, {"op": "list"}, engine="r07")
                self.assertEqual(WikiNotes(tmp, name).read(page["ref"])["text"], "keep")

    def test_cli_check_and_rerun_leave_current_edits_and_old_store_alone(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            page, *_ = fixture(root, "lab", "r07")
            other = old.route_request(root, "lab", {"op": "create", "text": "archive"}, engine="r01")
            cmd = [
                sys.executable,
                "-IB",
                str(Path(__file__).resolve().parents[1] / "integrations/migrate.py"),
                "--store",
                tmp,
            ]
            before = contents(root)
            self.assertIn("pending", subprocess.check_output([*cmd, "--check"], text=True))
            self.assertEqual(contents(root), before)
            self.assertIn("imported", subprocess.check_output(cmd, text=True))
            notes = WikiNotes(root, "lab")
            notes.request("edit", ref=page["ref"], before="8443", after="7001")
            self.assertIn("unchanged", subprocess.check_output(cmd, text=True))
            self.assertEqual(notes.read(page["ref"])["text"], "port 7001")
            target = root / "alternate"
            subprocess.check_output([*cmd, "--from-engine", "r01", "--destination", str(target)])
            self.assertEqual(WikiNotes(target, "lab").read(other["ref"])["text"], "archive")

    def test_native_paths_work_for_local_and_unc_names_without_double_prefixing(self):
        for name, prefix in [(r"C:\Users\lab", "\\\\?\\"), (r"\\host\data", "\\\\?\\UNC\\")]:
            path = PureWindowsPath(name) / "知识库" / ("x" * 130)
            self.assertEqual(str(native(path)), prefix + str(path).lstrip("\\"))
            self.assertEqual(native(native(path)), native(path))

    def test_handwritten_archive_index_and_manual_filenames_survive_with_or_without_an_object_index(self):
        for curated in ("", "项目入口"):
            with self.subTest(curated=curated), TemporaryDirectory() as tmp:
                library = old.WikiMemory(tmp, "lab", engine="r07")
                library.ingest(b"archived")
                head, _ = library._snapshot()
                manual = head / "source-archive/originals/用法.v2.md"
                manual.write_bytes("步骤\r\n下一步".encode())
                index = "自定义 [[source-archive/originals/用法.v2#L2|打开]]\r\n"
                (head / "INDEX.md").write_bytes(index.encode())
                if curated:
                    old.route_request(
                        tmp,
                        "lab",
                        {"op": "edit", "ref": "INDEX.md", "before": "", "after": curated},
                        engine="r07",
                    )
                notes = WikiNotes(tmp, "lab")
                self.assertEqual(notes.read("INDEX.md")["text"], curated or index)
                (hit,) = notes.search("自定义")
                self.assertEqual(notes.read(hit["ref"])["text"], index)
                self.assertEqual(notes.read("[[source-archive/originals/用法.v2#L2|打开]]"), "下一步")
                self.assertFalse(notes.ingest(manual.read_bytes())["created"])

    def test_deleting_the_last_source_does_not_reimport_an_older_engines_text(self):
        for other in ("r01", "r03", "r06"):
            with self.subTest(engine=other), TemporaryDirectory() as tmp:
                for engine in (other, "r07"):
                    source = old.route_request(
                        tmp, "lab", {"op": "create", "kind": "source", "text": "superseded"}, engine=engine
                    )
                old.route_request(tmp, "lab", {"op": "delete", "ref": source["ref"]}, engine="r07")
                self.assertEqual(WikiNotes(tmp, "lab").list_files(), ["INDEX.md"])
                self.assertFalse(WikiNotes(tmp, "lab").search("superseded"))

    def test_linked_project_or_parent_warns_before_copy_but_preserves_original_bytes(self):
        for ancestor in (False, True):
            with self.subTest(ancestor=ancestor), TemporaryDirectory() as tmp:
                store = Path(tmp).resolve() / "store"
                page, *_ = fixture(store, "linked", "r07")
                directory = next(store.rglob("sessions.sqlite3")).parent
                link = directory.parent if ancestor else directory
                physical = store.parent / "external volume"
                link.rename(physical)
                if os.name == "nt":
                    subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(physical)],
                                   check=True, capture_output=True)
                else:
                    link.symlink_to(physical, target_is_directory=True)
                before = contents(physical)
                cmd = [sys.executable, "-IB", str(Path(__file__).resolve().parents[1] / "integrations/migrate.py"),
                       "--store", str(store)]
                destination = store / "notes" / directory.name
                for mode, status in [(["--check"], "pending"), ([], "imported")]:
                    output = subprocess.check_output([*cmd, *mode], text=True)
                    self.assertLess(output.index("WARNING"), output.index(status))
                    self.assertIn(str(directory.resolve()), output)
                    self.assertIn(str(destination), output)
                    self.assertIn(f"volume {physical.stat().st_dev}", output)
                    self.assertIn(f"volume {store.stat().st_dev}", output)
                    self.assertEqual(contents(physical), before)
                    self.assertTrue(link.samefile(physical))
                    self.assertEqual(destination.exists(), not mode)
                self.assertEqual(WikiNotes(store, "linked").read(page["ref"])["text"], "port 8443")
                self.assertNotIn("WARNING", subprocess.check_output(cmd, text=True))
