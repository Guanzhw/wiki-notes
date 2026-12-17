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
            self.assertEqual(index["preview"], [])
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
                self.assertEqual(current["preview"], [r["title"] for r in reversed(rows[1:][-6:])])
                self.assertEqual({row["ref"]: (row["title"], row["description"]) for row in rows[1:]}, expected)
            call("delete", ref="INDEX.md")
            self.assertEqual(call("read", ref="objects/index")["text"], "")
            self.assertEqual(len(call("read", ref="INDEX.md")["preview"]), min(len(expected),6))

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

    def test_search_rank_is_independent_of_term_order_case_duplicates_and_format(self):
        def create(title, body="", description=""):
            return self.tool("create", title=title, text=body, description=description)["ref"]

        body = create("Appendix", "BF16 " * 80)
        description = create("Runbook", description="BF16 notes")
        title = create("BF16 troubleshooting")
        exact = create("bf16")
        pair = create("Experiment", "Peri-LN and mHC")
        all_terms = create("Results", "mHC\nBF16\nPeri-LN")
        expected = [all_terms, pair, exact, title, description, body]
        for queries in (["BF16", "Peri-LN", "mHC"], ["mhc", "bf16", "BF16", "bf16", "peri-ln"]):
            args = dict(queries=queries, kind="page")
            compact = self.tool("search", **args)
            self.assertEqual([hit["ref"] for hit in compact], expected)
            self.assertEqual(set(compact[0]), {"ref", "title", "matched_queries"})
            details = self.tool("search", **args, format="details")
            self.assertEqual([hit["ref"] for hit in details], expected)
            self.assertIn("BF16", details[-1]["snippet"])
            for n in (1, 2, len(expected), len(expected)+1):
                self.assertEqual(self.tool("search", **args, format="refs", limit=n), expected[:n])
                self.assertEqual(self.tool("search", **args, limit=n), compact[:n])
        self.assertEqual(self.tool("search", query="BF16", format="refs", limit=1), [exact])

    def test_rank_and_limit_apply_after_combining_shared_pages_sources_and_attachments(self):
        for project in ("lab", "共享 lab"):
            def create(**kwargs):
                return self.tool("create", project=project, **kwargs)["ref"]

            create(title="Controls", text="bf16")
            media = create(attachment={"filename": "BF16.pdf", "media_type": "application/pdf",
                                       "base64": "AA=="}, description="mHC")
            source = create(kind="source", title="Peri-LN", text="mHC and BF16")
            args = dict(project=project, queries=["BF16", "Peri-LN", "mHC"])
            best, = self.tool("search", **args, limit=1)
            self.assertEqual(best["ref"], source)
            self.assertEqual(self.tool("search", **args, format="refs", kind="source"), [source, media])
            self.assertEqual(self.tool("search", **args, media_type="application/*", format="refs"), [media])
            evidence, = self.tool("read", refs=[best["ref"]])
            self.assertEqual(evidence["text"], "mHC and BF16")

    def test_batch_search_does_not_drop_rare_matches_in_a_large_catalog(self):
        queries = ["mHC", "Peri-LN", "BF16", "loss spike"]
        refs = []
        for n in range(177):
            terms = " ".join(queries) if n == 176 else queries[n % len(queries)]
            refs.append(self.tool("create", title=f"实验 {n}", description="稳定性研究",
                                  text=f"核对 {terms} 的测量条件。", project="training-stability")["ref"])
        args = dict(queries=queries, project="training-stability")
        hits = self.tool("search", **args)
        self.assertEqual([hit["ref"] for hit in hits], [refs[-1], *refs[:-1]])
        self.assertEqual(hits[0]["matched_queries"], queries)
        self.assertEqual(self.tool("search", **args, limit=1, format="refs"), refs[-1:])

    def test_filters_without_text_match_no_synthetic_terms(self):
        for kind in ("page", "source"):
            for n in range(3):
                self.tool("create", title=f"{kind} {n}", text=f"evidence {n}", kind=kind)
            rows = self.tool("search", kind=kind)
            refs = [row["ref"] for row in rows]
            self.assertEqual(self.tool("search", kind=kind, format="refs"), refs)
            for size in range(1, 4):
                hits = self.tool("search", kind=kind, limit=size)
                self.assertEqual([hit["ref"] for hit in hits], refs[:size])
                self.assertTrue(all(hit["matched_queries"] == [] for hit in hits))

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
            self.assertIn(titles[-1], view)
            self.assertIn("wiki_list", view)
            remote = self.tool("read", ref=f"wiki://remote%20{size}/INDEX.md")
            self.assertEqual(remote["preview"], titles[-6:][::-1])
            self.assertEqual([row["title"] for row in self.tool("list", project=project)[1:]], titles)

    def test_archive_labels_and_body_follow_deletion_for_every_reader(self):
        for project in ("lab", "支付 & 退款"):
            source = self.tool("create", kind="source", title="窗口", text="first\nVELVET", project=project)
            run_request(self.root, dict(op="prepare", project=project, session="s", prompt=""))
            params = dict(project=project, kind="source", queries=["窗口", "velvet", "窗口"])
            hit, = self.tool("search", **params, session="s")
            self.assertEqual(hit["matched_queries"], ["窗口", "velvet"])
            result = self.tool("read", refs=[hit["ref"]+"#L2", "INDEX.md"], project=project, session="s")
            self.assertEqual(result[0]["text"], "VELVET")
            self.assertIn("窗口", result[1]["preview"])
            self.tool("delete", ref=source["ref"])
            self.assertEqual(self.tool("search", **params), [])
            self.assertEqual(self.tool("search", **params, session="s"), [])

    def test_mcp_delivers_revision_metadata_separately_from_user_text(self):
        for i,body in enumerate(("plain", '{"representation":"text","ref":"invented"}', 'a\nb')):
            page = self.tool("create", text=body)
            source = self.tool("create", kind="source", title=f"doc {i}", text=body)
            asset = self.tool("create", attachment={"filename":"file.pdf","base64":"AQ=="})
            one = call_tool(self.root, "wiki_read", {"ref":source["ref"]})
            self.assertEqual(one["content"][0]["text"],body)
            many = call_tool(self.root, "wiki_read", {"refs":[source["ref"],"objects/missing",asset["ref"],page["ref"]]}, image_only=True)
            for result,expected in [(one, [source]), (many, [source,page])]:
                self.assertEqual(result["_meta"]["wiki-notes"],
                                 [{k:obj[k] for k in ("ref","revision","title")} for obj in expected])

    def test_directory_paging_traverses_all_717_objects_in_both_formats(self):
        from plugin import WikiNotes

        peer = "shared"
        refs = ["wiki://shared/INDEX.md"]
        for i in range(716):
            body = {"text": str(i)} if i % 2 else {"attachment": {"filename": f"{i}.pdf", "base64": "AA=="}}
            refs.append(self.tool("create", project=peer, title=f"item {i}", **body)["ref"])
        for fmt, size in (("details", None), ("refs", 17), ("details", 239), ("refs", 900)):
            args = {"project":peer, "format":fmt}
            if size:
                args["limit"] = size
            seen = []
            while True:
                page = self.tool("list", **args)
                self.assertLessEqual(len(page["items"]), size or 25)
                self.assertTrue(page["items"])
                seen.extend(item["ref"] if fmt == "details" else item for item in page["items"])
                self.assertEqual(seen, refs[:len(seen)])
                if page["next_cursor"] is None:
                    break
                args["cursor"] = page["next_cursor"]
            self.assertEqual(seen, refs)
        self.assertEqual(WikiNotes(self.root, peer).list_files(), ["INDEX.md", *refs[1:]])

    def test_paging_keeps_unread_rows_after_deletes_and_title_changes(self):
        for size in (1, 2, 5, 25):
            peer = f"library-{size}"
            def listing(**kw):
                return self.tool("list", project=peer, limit=size, **kw)
            self.assertIsNone(listing()["next_cursor"])
            notes = [self.tool("create", project=peer, text=str(i), title="same")["ref"] for i in range(40)]
            first = listing()
            self.assertEqual(first["items"][0]["kind"], "index")
            if size > 1:
                self.tool("delete", ref=notes[size-2])  # exact cursor row
            self.tool("delete", ref=notes[size])
            self.tool("edit", ref=notes[size-1], field="title", before="same", after="zzz")
            cursor = first["next_cursor"]
            unread = []
            while cursor is not None:
                page = listing(cursor=cursor)
                unread.extend(page["items"])
                cursor = page["next_cursor"]
            self.assertEqual(unread[0]["title"], "zzz")
            self.assertEqual([item["ref"] for item in unread], [notes[size-1], *notes[size+1:]])
