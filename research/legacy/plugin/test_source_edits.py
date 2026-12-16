import json
import tempfile
import unittest

from plugin.wiki_memory import ENGINES, WikiMemory


class SourceEditTests(unittest.TestCase):
    def test_edited_original_remains_addressable_and_deduplicates_by_current_bytes(self):
        with tempfile.TemporaryDirectory() as root:
            for engine in ENGINES:
                with self.subTest(engine=engine):
                    memory = WikiMemory(root, engine, engine=engine)
                    original = b"Rotation code was AMBER."
                    updated = b"Rotation code is VIOLET."
                    ref = memory.ingest(original)["source_path"]
                    head, _ = memory._snapshot()
                    (head / ref).write_bytes(updated)
                    self.assertEqual(memory.read(ref), updated.decode())
                    memory.prepare("handoff", "rotation")
                    self.assertTrue(memory.search("VIOLET", "handoff"))
                    seen = memory.ingest(updated)
                    self.assertFalse(seen["created"])
                    self.assertEqual(seen["source_path"], ref)
                    added = memory.ingest(original)
                    self.assertTrue(added["created"])
                    self.assertNotEqual(added["source_path"], ref)
                    self.assertEqual(memory.read(added["source_path"]), original.decode())
                    self.assertTrue(memory.delete(added["source_path"])["deleted"])
                    self.assertEqual(memory.read(ref), updated.decode())

    def test_plain_names_legacy_links_and_lightweight_receipts(self):
        with tempfile.TemporaryDirectory() as root:
            for engine in ENGINES:
                with self.subTest(engine=engine):
                    memory = WikiMemory(root, engine, engine=engine)
                    receipt = memory.ingest(b"New source")
                    self.assertNotIn("sha256", json.dumps(receipt))
                    self.assertRegex(receipt["source_path"], r"/000001-[0-9a-f]{32}\.md$")
                    head, _ = memory._snapshot()
                    folder = head / "source-archive/originals"
                    old = folder / ("000002-" + "a" * 64 + ".md")
                    old.write_text("legacy source")
                    manual = folder / "退款约定.v2.md"
                    manual.write_text("reuse the refund key")
                    link = "[[source-archive/originals/退款约定.v2|退款约定]]"
                    self.assertFalse(memory.ingest(manual.read_bytes())["created"])
                    self.assertTrue(memory.search("refund key"))
                    view = memory.prepare("reader", "refund key")
                    self.assertNotIn("sha256", json.dumps(view))
                    self.assertEqual(memory.read(link, "reader"), manual.read_text())
                    self.assertTrue(memory.delete(link)["deleted"])
                    self.assertEqual(memory.read(old.relative_to(head).as_posix()), "legacy source")
