"""A shorter view must preserve the same evidence and cursor boundaries as grouped search."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from integrations.mcp_server import call_tool, TOOLS
from plugin import WikiNotes


class PassageSearch(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, WIKI_NOTES_STORE=str(self.root), WIKI_NOTES_PROJECT="lab"))
        self.w = WikiNotes(self.root, "lab")

    def compare(self, **args):
        cursors = {}
        while True:
            full, short = [self.w.search(**args, format=fmt, **cursors.get(fmt, {}))
                           for fmt in ("grouped", "passages")]
            for k in ("warnings", "version", "index_status", "has_more"):
                self.assertEqual(short[k], full[k])
            for x, y in zip(full["groups"], short["groups"], strict=True):
                self.assertEqual((x["query"],x["has_more"]), (y["query"],y["has_more"]))
                for a,b in zip(x["hits"],y["hits"],strict=True):
                    for k in ("title","kind","match_ref","revision","field","line_range","snippet",
                              "truncated","linked","links_truncated","physical_page","extraction_status"):
                        self.assertEqual(a.get(k), b.get(k))
                    self.assertEqual(b.get("context", b["snippet"]), a["context"])
                    self.assertNotIn("columns",b)
                    self.assertNotIn("description",b)
                    if a["field"] == "text" and a["physical_page"] is None:
                        original = self.w.read(b["match_ref"], structured=True)["text"]
                        start = b.get("snippet_offset",0)
                        self.assertEqual(original[start:start+len(b["snippet"])], b["snippet"])
            if not short["has_more"]:
                return
            cursors = {fmt:{"cursor": result["next_cursor"]}
                       for fmt,result in (("grouped", full),("passages",short))}

    def test_pagination_unicode_alias_queries_context_and_links(self):
        raw = self.w.request("create",kind="source",text="verified")["ref"]
        for i in range(4):
            self.w.request("create", title=f"title-{i}", text=f"top\n🍏Straße {i} [[{raw}#L1]]\nStraße\nbottom")
        for limit in (1,3,9):
            self.compare(queries=["STRASSE","title-","missing","STRASSE"],limit=limit,context_lines=1,
                         linked_chars=7, snippet_chars=limit*4)
        self.compare(query="Straße\nbottom",snippet_chars=12,limit=2)
        self.compare(query="title-",snippet_chars=50,limit=3)

    def test_defaults_do_not_change_old_formats_or_mix_cursors(self):
        body="x"*1500+" unique"
        ref=self.w.request("create",text="\n".join([body]*9))["ref"]
        full=self.w.search("unique",format="grouped")
        self.assertEqual(len(full["groups"][0]["hits"]),9)
        self.assertEqual(full["groups"][0]["hits"][0]["snippet"],body)
        first=self.w.search("unique",format="passages")
        self.assertEqual(len(first["groups"][0]["hits"]),5)
        hit=first["groups"][0]["hits"][0]
        self.assertEqual(hit["match_ref"], ref+"#L1")
        self.assertTrue(hit["truncated"])
        self.assertEqual(hit["snippet"],body[-400:])
        self.assertNotIn("context",hit)
        self.assertLess(len(json.dumps(first)), len(json.dumps(full))//2)
        cursor=first["groups"][0]["next_cursor"]
        with self.assertRaises(ValueError):
            self.w.search("unique",format="grouped",cursor=cursor)
        second=self.w.search("unique",format="passages",cursor=cursor)
        self.assertEqual([h["line_range"][0] for h in second["groups"][0]["hits"]],list(range(6,10)))
        self.w.request("edit",ref=ref,field="title",before="Untitled",after="changed")
        with self.assertRaises(ValueError):
            self.w.search("unique",format="passages",cursor=cursor)

    def test_mcp_delivery_and_metadata(self):
        self.assertIn("passages", TOOLS["wiki_search"]["inputSchema"]["properties"]["format"]["enum"])
        raw = self.w.request("create",kind="source",text="one")["ref"]
        self.w.request("create",text=f"check [[{raw}]]")
        result=call_tool(self.root,"wiki_search",dict(format="passages",query="check",linked_chars=8))
        self.assertFalse(result["isError"])
        self.assertEqual(result["_meta"]["wiki-notes"][0]["ref"],raw)
        self.assertEqual(result["structuredContent"]["groups"][0]["hits"][0]["linked"][0]["text"],"one")
        self.w.request("create",title="issue",description="metadata only",text="other")
        self.compare(query="metadata",snippet_chars=4,limit=5)
