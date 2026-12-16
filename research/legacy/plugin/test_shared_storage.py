"""Project navigation properties exercised through the six-tool router."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

from plugin.wiki_memory import object_engine, open_project_memory, route_request


class SharedStorageTests(unittest.TestCase):
    def test_every_curated_relative_link_opens_in_its_source_project(self):
        for peer in ("payments", "支付 & refunds"):
            with self.subTest(project=peer), tempfile.TemporaryDirectory() as store:
                def op(current, operation, **fields):
                    return route_request(store, current, {"op": operation, **fields},
                                         peers={peer: {"description": "policy", "mode": "index"}})

                source = op(peer, "create", kind="source", text="first\nsecond")
                third = op("other", "create", text="another project's rule")["ref"]
                page = op(peer, "create", title="Rule", text="local rule")["ref"]
                index = op(peer, "prepare", session="edit", prompt="edit")["editable_index"]["ref"]
                op(peer, "edit", ref=index, before="", after="\n".join([
                    f"[[{source['source_path']}#L2|proof]]",
                    f"[[objects/{page.rsplit('/', 1)[1]}|rule]]",
                    f"[[{third}|other]]"]))
                receiver = op("frontend", "prepare", session="A", prompt="lookup")["index"]
                links = {label: link for link, label in re.findall(
                    r"(\[\[[^\]\n]*?\|(proof|rule|other)\]\])", receiver)}
                self.assertEqual(op("frontend", "read", ref=links["proof"]), "second")
                self.assertEqual(op("frontend", "read", ref=links["rule"])["text"], "local rule")
                self.assertEqual(links["other"], f"[[{third}|other]]")
                self.assertEqual(op("frontend", "read", ref=links["other"])["text"], "another project's rule")
                op(peer, "delete", ref=source["ref"])
                op("frontend", "prepare", session="A", prompt="lookup")
                self.assertEqual(op("frontend", "read", ref=links["proof"]), "second")

    def test_equivalent_shared_reads_pin_one_view_and_keep_diverged_views(self):
        for engine in ("r01", "r05", "r07"):
            with self.subTest(engine=engine), tempfile.TemporaryDirectory() as store:
                peer = open_project_memory(store, "shared", engine)
                item = peer.ingest(b"original")
                with ThreadPoolExecutor(max_workers=4) as workers:
                    reads = list(workers.map(peer.shared_index, ["lookup"] * 8))
                first, visible = reads[0]
                self.assertEqual(reads, [(first, visible)] * len(reads))
                with peer.connection() as db:
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM views").fetchone()[0], 1)
                self.assertEqual(len(list(peer.generations.glob("view-*"))), int(engine == "r05"))
                if engine != "r05":
                    self.assertEqual(peer.shared_index("lookup again"), reads[0])
                peer.delete(item["source_path"])
                new, _ = peer.shared_index("lookup")
                self.assertNotEqual(new, first)
                self.assertEqual(peer.read(item["source_path"], first), "original")
                with self.assertRaisesRegex(ValueError, "Unknown file reference"):
                    peer.read(item["source_path"], new)

    def test_list_returns_live_refs_without_loading_any_object_body(self):
        with tempfile.TemporaryDirectory() as store:
            def op(name, **kwargs):
                return route_request(Path(store), "one", {"op": name, **kwargs})

            refs = []
            for i in range(4):
                page = op("create", title=str(i), text="reusable knowledge")
                refs.append(page["ref"])
                asset = op("create", attachment={"filename": "file.bin", "base64": "AA=="})
                refs.append(asset["ref"])
            archived = op("create", kind="source", text="original")["ref"]
            op("delete", ref=refs.pop(2))
            with patch.object(object_engine(), "body", side_effect=AssertionError("list read a body")):
                listed = op("list", project="one")
                self.assertEqual([ref for ref in listed if "/objects/" in ref], refs)
                self.assertIn(archived, listed)
                self.assertFalse(any("objects/" in ref for ref in op("list", project="empty")))
