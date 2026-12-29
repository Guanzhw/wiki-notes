"""Path attachments must survive the source file and clean up failed staged writes."""
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from plugin import WikiNotes


class FileImport(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = self.root / "notes"
        self.wiki = WikiNotes(self.store, "lab")
        self.wiki.prepare("init")

    def test_paths_do_not_allocate_an_entire_body(self):
        for size in (0, 1, 65535, 1024*1024 + 9):
            file = self.root / "original.bin"
            data = (bytes(range(256)) * (size // 256 + 1))[:size]
            file.write_bytes(data)
            ops = [dict(op="create", attachment_path=str(file))]
            before = set(self.store.rglob("*.bin"))
            original = Path.read_bytes
            def no_buffer(path):
                self.assertNotEqual(path, file)
                return original(path)
            with patch.object(Path, "read_bytes", no_buffer):
                self.assertTrue(self.wiki.batch(ops, dry_run=True)["ok"])
                self.assertEqual(before, set(self.store.rglob("*.bin")))
                self.assertTrue(self.wiki.batch(ops, idempotency_key=str(size))["committed"])
            file.write_bytes(b"other")
            file.unlink()
            self.assertTrue(self.wiki.batch(ops, idempotency_key=str(size))["replayed"])
            copied, = set(self.store.rglob("*.bin")) - before
            with copied.open("rb") as src:
                self.assertEqual(hashlib.file_digest(src, "sha256").digest(), hashlib.sha256(data).digest())

    def test_copy_failure_never_leaves_a_partial_attachment(self):
        file = self.root / "source.zip"
        file.write_bytes(b"entire")
        def fail(src, dest):
            Path(dest).write_bytes(b"partial")
            raise OSError("interrupted copy")
        for atomic in (True, False):
            with patch("shutil.copyfile", fail):
                result = self.wiki.batch([dict(op="create", text="ok"),
                                          dict(op="create", attachment_path=str(file))], atomic=atomic)
            self.assertEqual(result["committed"], not atomic)
            self.assertFalse(result["items"][1]["ok"])
            self.assertFalse(list(self.store.rglob("*.bin")))
