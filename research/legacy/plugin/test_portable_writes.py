"""Exercise the host file boundary without a Windows kernel or model connection."""
import os
from pathlib import Path, PureWindowsPath
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from plugin import WikiMemory
from plugin import wiki_memory


class PortableWrites(unittest.TestCase):
    def test_native_paths_keep_local_and_unc_archive_generations_reachable(self):
        directory = PureWindowsPath(r"C:\Users\Alice\AppData\Local\wiki-memory")
        archive = wiki_memory._archive_directory(directory)
        self.assertEqual(str(archive), r"\\?\C:\Users\Alice\AppData\Local\wiki-memory")
        self.assertEqual(wiki_memory._archive_directory(archive), archive)
        share = PureWindowsPath(r"\\server\share\project")
        self.assertEqual(str(wiki_memory._archive_directory(share)), r"\\?\UNC\server\share\project")

    def test_windows_replace_rule_for_fresh_and_reopened_stores(self):
        real_tempfile = tempfile.NamedTemporaryFile
        real_replace = os.replace
        handles = {}
        replacements = []

        def tracked_tempfile(*args, **kwargs):
            handle = real_tempfile(*args, **kwargs)
            handles[handle.name] = handle
            return handle

        def windows_replace(source, dest):
            handle = handles.get(os.fspath(source))
            if handle is not None and not handle.closed:
                raise PermissionError("Windows cannot replace a file with a non-sharing handle")
            replacements.append(dest)
            return real_replace(source, dest)

        with tempfile.TemporaryDirectory() as store:
            with patch.object(tempfile, "NamedTemporaryFile", tracked_tempfile), \
                 patch.object(os, "replace", windows_replace):
                for engine in ("r01", "r07"):
                    with self.subTest(engine=engine):
                        project = "workshop-" + engine
                        original = WikiMemory(store, project, engine=engine)
                        receipt = original.ingest(b"The staging port was 8317.\r\n")
                        old_view = original.prepare("first", "Which staging port?")
                        reopened = WikiMemory(store, project)
                        self.assertEqual(reopened._engine, engine)
                        self.assertEqual(reopened.read("INDEX.md", "first"), old_view["index"])
                        self.assertIn("8317", reopened.read(receipt["source_path"], "first"))
                        self.assertFalse(reopened.ingest(b"The staging port was 8317.\r\n")["created"])
                        added = reopened.ingest(b"The staging port is now 9407.")
                        self.assertTrue(added["created"])
                        self.assertEqual(reopened.read("INDEX.md", "first"), old_view["index"])
                        self.assertEqual(reopened.search("9407", "first"), [])
                        reopened.prepare("second", "Which staging port?")
                        self.assertTrue(reopened.search("9407", "second"))
            self.assertTrue(replacements)
            self.assertTrue(all(handle.closed for handle in handles.values()))

    def test_failed_replace_leaves_original_and_cleans_tempfile(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "entry.md"
            target.write_bytes(b"original")
            with patch.object(os, "replace", side_effect=PermissionError):
                with self.assertRaises(PermissionError):
                    wiki_memory._save_bytes(target, b"unpublished")
                # An unchanged source needs no file replacement.
                wiki_memory._save_bytes(target, b"original")
            self.assertEqual(target.read_bytes(), b"original")
            self.assertEqual(list(target.parent.iterdir()), [target])


if __name__ == "__main__":
    unittest.main()
