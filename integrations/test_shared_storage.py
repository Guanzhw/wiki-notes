"""Project navigation properties exercised through the six-tool router."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

from plugin.wiki_notes import route_request
from plugin.store import Project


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
                with self.assertRaises(ValueError):
                    op("frontend", "read", ref=links["proof"])

    def test_concurrent_views_follow_live_edits_without_retaining_generations(self):
        with tempfile.TemporaryDirectory() as store:
            def op(name, **fields):
                return route_request(store, "shared", dict(op=name, **fields))
            for n in range(3):
                item = op("create",kind="source",text=f"original {n}")
                with ThreadPoolExecutor(max_workers=4) as workers:
                    views = list(workers.map(lambda i:op("prepare", session=str(i), prompt="")["index"], range(8)))
                self.assertEqual(views,[views[0]]*8)
                self.assertIn(f"original {n}",views[0])
                op("delete",ref=item["ref"])
                for i in range(8):
                    self.assertFalse(op("search",query="original",session=str(i)))
            self.assertFalse(list(Path(store).rglob("generations")))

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
            with patch.object(Project, "body", side_effect=AssertionError("list read a body")):
                listed = op("list", project="one")
                self.assertEqual([ref for ref in listed if "/objects/" in ref], refs)
                self.assertIn(archived, listed)
                self.assertFalse(any("objects/" in ref for ref in op("list", project="empty")))
