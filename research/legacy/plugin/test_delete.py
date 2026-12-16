import tempfile
import unittest
from plugin.wiki_memory import ENGINES, WikiMemory


class DeleteTests(unittest.TestCase):
    def test_published_deletion_and_historic_view(self):
        with tempfile.TemporaryDirectory() as root:
            for engine in ENGINES:
                with self.subTest(engine=engine):
                    wiki = WikiMemory(root, "fixture", engine=engine)
                    ref = wiki.ingest(b"ALPHA-813 was retired.")["source_path"]
                    keep = wiki.ingest(b"BRAVO-912 remains.")["source_path"]
                    wiki.prepare("old", "ALPHA")
                    alternate = ref.replace("/", "\\")
                    self.assertIn("ALPHA", wiki.read("foo/../" + alternate))
                    link = "[[" + ref[:-3] + "|old]]"
                    self.assertTrue(wiki.delete(link)["deleted"])
                    self.assertFalse(wiki.delete(ref)["deleted"])
                    self.assertIn("ALPHA", wiki.read(ref, "old"))
                    self.assertEqual(wiki.search("ALPHA"), [])
                    with self.assertRaises(ValueError):
                        wiki.read(ref)
                    wiki.prepare("fresh", "ALPHA")
                    self.assertEqual(wiki.search("ALPHA", "fresh"), [])
                    self.assertIn("BRAVO", wiki.read(keep))
                    self.assertTrue(wiki.delete(keep)["deleted"])
                    self.assertEqual(wiki.search("BRAVO"), [])
                    for invalid in ("../other", "/etc/passwd", r"C:\Users\foo", "bad\0path"):
                        with self.assertRaises(ValueError):
                            wiki.read(invalid)
