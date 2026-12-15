"""Properties of the agent-visible INDEX and batched retrieval across projects."""
import json
import os
from pathlib import Path
import random
import tempfile
import unittest
from unittest.mock import patch

from integrations.bridge import run_request
from integrations.mcp_server import call_tool


class NavigationProperties(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, WIKI_NOTES_STORE=tmp.name, WIKI_NOTES_PROJECT="lab")
        env.start()
        self.addCleanup(env.stop)

    def tool(self, name, **params):
        result = call_tool(self.root, "wiki_" + name, params)
        self.assertFalse(result["isError"], result)
        rows = [json.loads(block["text"]) for block in result["content"] if block["type"] == "text"]
        return rows if "refs" in params else rows[0]

    def test_directory_follows_live_metadata_and_never_overwrites_navigation(self):
        for seed in range(6):
            project = f"项目 {seed}"
            rng = random.Random(seed)
            def call(name, **params):
                return self.tool(name, project=project, **params)

            index = call("read", ref="INDEX.md")
            self.assertEqual(index["directory"], [])
            manual = "本项目的例外与依据"
            call("edit", ref=index["ref"], before=index["text"], after=manual)
            expected = {}
            for i in range(10):
                title = f"页 {i} 🪶"
                page = call("create", text=f"# {title}\n固定正文", description=f"用途 {i}")
                expected[page["ref"]] = (title, f"用途 {i}")
                ref = rng.choice(list(expected))
                if rng.random() < 0.3:
                    call("delete", ref=ref)
                    del expected[ref]
                else:
                    old, description = expected[ref]
                    call("edit", ref=ref, field="title", before=old, after=old+"改")
                    expected[ref] = (old+"改", description)
                rows = call("list")
                self.assertEqual(rows[0]["ref"], index["ref"])
                current = call("read", ref=rows[0]["ref"])
                self.assertEqual(current["text"], manual)
                self.assertEqual(current["directory"], rows[1:])
                self.assertEqual({row["ref"]: (row["title"], row["description"]) for row in rows[1:]}, expected)
            call("delete", ref="INDEX.md")
            self.assertEqual(call("read", ref="objects/index")["text"], "")
            self.assertEqual(len(call("read", ref="INDEX.md")["directory"]), len(expected))

    def test_search_matches_each_page_once_and_preserves_query_order(self):
        words = ["RMS", "残差", "É", "🪶"]
        rng = random.Random(71)
        notes = {}
        for n in range(12):
            chosen = rng.sample(words, rng.randint(1, len(words)))
            page = self.tool("create", title=chosen[0], text="\n".join(chosen[1:]))
            notes[page["ref"]] = chosen
        for i in range(12):
            queries = rng.choices(words, k=i+1)
            hits = self.tool("search", queries=[q.lower() for q in queries], kind="page")
            expected = {ref: [q.lower() for q in dict.fromkeys(queries) if q in words_in_page]
                        for ref, words_in_page in notes.items() if set(queries).intersection(words_in_page)}
            self.assertEqual(len(hits), len(expected))
            self.assertEqual({row["ref"]:row["matched_queries"] for row in hits}, expected)

    def test_mixed_read_keeps_order_and_errors_and_records_only_delivered_pages(self):
        refs = [self.tool("create", title=str(n), text=f"body {n}")["ref"] for n in range(5)]
        for size in range(1, 5):
            session = f"reader-{size}"
            opening = run_request(self.root, dict(op="prepare", prompt="", session=session))
            self.assertIn("wiki://lab/INDEX.md", opening["index"])
            self.assertNotIn("objects/index", opening["index"])
            self.assertIn("Directory", opening["index"])
            batch = ["INDEX.md", *refs[:size], "objects/missing", refs[0]]
            result = self.tool("read", refs=batch, session=session)
            self.assertEqual([item["ref"] for item in result], ["wiki://lab/INDEX.md", *batch[1:]])
            self.assertIn("error", result[-2])
            self.assertEqual(result[-1], result[1])
            for ref in refs:
                self.tool("edit", ref=ref, before="body", after="body+")
            changes = run_request(self.root, dict(op="context", session=session))["changes"]
            self.assertEqual({item["ref"] for item in changes}, set(refs[:size]))

    def test_local_navigation_precedes_shared_previews_and_retains_every_title(self):
        for size in (1, 6, 7, 17):
            project = f"remote {size}"
            (self.root / ".wiki-notes.json").write_text(json.dumps({"shared_projects": {
                project: {"description": "release checks", "mode": "index"}}}))
            titles = [f"Topic {n:02}" for n in range(size)]
            for title in titles:
                self.tool("create", project=project, title=title, text="check")
            view = run_request(self.root, dict(op="prepare", session="local", prompt=""))["index"]
            self.assertLess(view.index("wiki://lab/INDEX.md"), view.index("### Shared INDEX"))
            self.assertIn(titles[0], view)
            self.assertIn("wiki_list", view)
            remote = self.tool("read", ref=f"wiki://remote%20{size}/INDEX.md")
            self.assertEqual([row["title"] for row in remote["directory"]], titles)

    def test_archive_labels_and_body_merge_without_unpinning_the_reader(self):
        for project in ("lab", "支付 & 退款"):
            source = self.tool("create", kind="source", title="窗口", text="first\nVELVET", project=project)
            run_request(self.root, dict(op="prepare", project=project, session="s", prompt=""))
            self.tool("delete", ref=source["ref"])
            params = dict(project=project, kind="source", queries=["窗口", "velvet", "窗口"])
            self.assertEqual(self.tool("search", **params), [])
            hit, = self.tool("search", **params, session="s")
            self.assertEqual(hit["matched_queries"], ["窗口", "velvet"])
            result = self.tool("read", refs=[hit["ref"]+"#L2", "INDEX.md"], project=project, session="s")
            self.assertEqual(result[0]["text"], "VELVET")
            self.assertIn(hit["ref"], [row["ref"] for row in result[1]["directory"]])
