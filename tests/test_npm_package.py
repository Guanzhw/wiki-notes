"""Exercise the distributable from a directory outside the source checkout."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


@unittest.skipUnless(shutil.which("npm"), "requires npm")
class NpmPackageTest(unittest.TestCase):
    def test_packed_install_and_tools(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            env = dict(os.environ, npm_config_cache=str(work / "cache"), npm_config_offline="true",
                       WIKI_NOTES_STORE=str(work / "notes"), WIKI_NOTES_PROJECT="smoke")
            def run(*args, cwd=work, data=None):
                return subprocess.run(args, cwd=cwd, env=env, input=data, text=True, capture_output=True,
                                      check=True).stdout
            if os.environ.get("WIKI_NOTES_TARBALL"):
                tarball = Path(os.environ["WIKI_NOTES_TARBALL"]).resolve(strict=True)
            else:
                tarball = Path(run(sys.executable, str(ROOT/"scripts/pack.py"), tmp).strip())
            with tarfile.open(tarball) as archive:
                for member in archive.getmembers():
                    self.assertFalse(member.name.startswith(("package/verification/", "package/validation/", "package/research/", "package/results/", "package/plugin/engines/")))
                    if member.isfile():
                        self.assertEqual(member.mode & 0o005, 0o005 if member.name=="package/bin/wiki-notes.mjs" else 0o004)
            prefix = work / "prefix"
            run("npm", "install", "--global", "--prefix", str(prefix), "--no-audit", "--no-fund",
                str(tarball))
            modules = Path(run("npm", "root", "--global", "--prefix", str(prefix)).strip())
            package = modules / "wiki-notes"
            cli = str(prefix / ("wiki-notes.cmd" if os.name == "nt" else "bin/wiki-notes"))
            project = work / "target"
            project.mkdir()
            for host in ("codex", "opencode"):
                run(cli, "install", host, "--project", str(project))
            self.assertTrue((project / ".codex/config.toml").exists())
            self.assertTrue((project / ".opencode/plugins/wiki-notes.js").exists())
            run(cli, "gardener", "--help")
            report = json.loads(run(cli, "doctor", "--project", str(project)))
            self.assertIsNone(report["runtime"]["checkout_commit"])
            self.assertEqual(report["runtime"]["root"], str(package.resolve()))
            self.assertEqual(report["project"]["state"], "empty")
            self.assertFalse((work / "notes").exists())
            entry, = json.loads((package / "package.json").read_text())["pi"]["extensions"]
            run("node", "--input-type=module", "-e",
                "const p=await import(process.argv[1]); if(typeof p.default!=='function')process.exit(1)",
                (package / entry).resolve().as_uri())
            op = [sys.executable, "-IB", str(package / "integrations/bridge.py"), "--project-dir", str(project)]
            def request(**fields):
                result = json.loads(run(*op, data=json.dumps(fields)+"\n"))
                self.assertTrue(result["ok"], result)
                return result["result"]
            # Build the old library outside the installed package, just like a user upgrade.
            from research.legacy.plugin import wiki_memory as old
            legacy = old.route_request(env["WIKI_NOTES_STORE"], "smoke",
                                       {"op":"create", "kind":"source", "text":"original"}, engine="r07")
            self.assertIn("pending", run(cli, "migrate", "--check"))
            self.assertIn("imported", run(cli, "migrate"))
            self.assertEqual(request(op="read", ref=legacy["ref"]), "original")
            page = request(op="create", title="Tarball", text="port 7314")
            self.assertIn("unchanged", run(cli, "migrate"))
            self.assertEqual(request(op="read", ref=page["ref"])["text"], "port 7314")
            self.assertEqual(request(op="search", queries=["Tarball", "7314"], format="refs", limit=1),
                             [page["ref"]])
            self.assertIn("wiki_edit", request(op="read", ref="wiki-notes://guides/gardener"))
            (project / "data.csv").write_text("key,value\nport,7314", encoding="utf-8")
            csv = request(op="create", attachment_path="data.csv")
            self.assertEqual(request(op="read", ref=csv["ref"]+"#L2", delivery="images"), "port,7314")
            hit, = request(op="search", query="port,7314")
            self.assertEqual(hit["match_ref"], csv["ref"]+"#L2")
            saved = request(op="batch", validate_links=True, operations=[
                {"op": "create", "text": "line one\nline two", "alias": "guide"},
                {"op": "edit", "ref": page["ref"], "expected_revision": 1,
                 "before": "7314", "after": "[[{{ref:guide}}]]"},
            ])
            self.assertTrue(saved["committed"], saved)
            ref = saved["items"][0]["ref"]
            self.assertEqual(request(op="check", ref=ref)["backlinks"][0]["ref"], page["ref"])
            self.assertEqual(request(op="read", ref=ref, start_line=2, max_chars=4)["text"], "line")
            linked = request(op="read", ref=page["ref"], linked_chars=50, link_depth=2)["linked"]
            self.assertEqual([(item["ref"], item["text"]) for item in linked], [(ref, "line one\nline two")])
            reverse = request(op="check", ref=ref, backlinks_only=True)["backlinks"]
            self.assertEqual(reverse[0]["match_ref"], page["ref"] + "#L1")
            hit = request(op="search", format="grouped", ref=ref, query="two", snippet_chars=3)
            self.assertEqual(hit["groups"][0]["hits"][0]["snippet"], "two")
            brief = request(op="search", format="passages", ref=ref, query="two", snippet_chars=3)
            loc = brief["groups"][0]["hits"][0]["match_ref"]
            self.assertEqual(loc, ref+"#L2")
            self.assertEqual(request(op="read", ref=loc)["text"], "line two")
            groups = request(op="search", queries=["one", "two"], format="grouped", ref=ref)["groups"]
            self.assertEqual([g["hits"][0]["line_range"] for g in groups], [[1, 1], [2, 2]])
            impacted = request(op="check", ref=ref, impact_depth=2)["impacted"]
            self.assertEqual([(i["ref"], i["depth"]) for i in impacted], [(page["ref"], 1)])
            lookup = dict(op="search", format="grouped", query="port", ref=page["ref"], linked_chars=8)
            hit, = request(**lookup)["groups"][0]["hits"]
            self.assertEqual(hit["linked"][0]["text"], "line one")
            preview = request(op="batch", validate_links=True, dry_run=True,
                              operations=[dict(op="delete", ref=ref)])
            self.assertEqual(preview["items"][0]["error"], "invalid_link")
            request(op="edit", ref=page["ref"], before=ref, after=ref+"#L2")
            request(op="edit", ref=ref, before="line one", after="first\nline one")
            moved, = request(**lookup)["groups"][0]["hits"][0]["linked"]
            self.assertEqual((moved["reason"], moved["suggested_ref"]), ("moved", ref+"#L3"))
            self.assertNotIn("text", moved)
            proof = dict(op="confirm_citation", ref=page["ref"], target=ref+"#L2",
                         expected_revision=3, target_revision=2)
            receipt = request(op="batch", operations=[proof], validate_links=True)
            self.assertTrue(receipt["committed"], receipt)
            self.assertEqual(request(**lookup)["groups"][0]["hits"][0]["linked"][0]["text"], "line one")
            rows = request(op="read", format="report", refs=[
                dict(ref=ref, start_line=2, end_line=2), dict(ref=ref, max_chars=2), "missing"])["items"]
            self.assertEqual([r.get("text") for r in rows], ["line one", "fi", None])
            self.assertEqual([r["ok"] for r in rows], [True, True, False])
            self.assertIn("has_more", request(op="list", format="report"))
            group, = request(op="search", query="line", line_contains="two", format="passages",
                             ref=ref)["groups"]
            self.assertEqual([h["line_range"] for h in group["hits"]], [[3, 3]])
            operation = dict(op="edit", ref=ref, before="first", after="second", expected_revision=2)
            saved = request(op="batch", operations=[operation], return_undo=True, reason="verify recovery")
            self.assertTrue(request(op="batch", dry_run=True, **saved["undo"])["ok"])
            self.assertTrue(request(op="batch", **saved["undo"])["committed"])
            self.assertEqual(request(op="read", ref=ref)["text"], "first\nline one\nline two")
            self.assert_installed_review(request, project)
            self.assert_installed_views(request, project)
            self.assert_installed_manifest(request, project)

    def assert_installed_review(self, request, project):
        # Exercise the composed workflow using only the installed bridge and persisted data.
        long_text = "preamble\n" + "🍃"*70000 + " stable-window 738"
        evidence = request(op="create", kind="source", title="Original evidence for production", text=long_text)
        source = evidence["ref"]
        rule = request(op="create", text=f"Rule [[{source}#L2]]")["ref"]
        guide = request(op="create", text=f"# Topic\nDeployment [[{rule}]]\n# Other\nDeployment")["ref"]
        req = dict(op="search", refs=[guide, "INDEX.md"], query="Deployment", match="terms",
                   limit=1, format="grouped", section="Topic", linked_chars=240, max_link_chars=120, link_depth=2)
        (hit,) = request(**req)["groups"][0]["hits"]
        direct, original = hit["linked"]
        self.assertEqual((direct["ref"], original["ref"]), (rule, source + "#L2"))
        self.assertTrue(original["has_more"])
        self.assertTrue(request(op="read", ref=source, cursor=original["next_cursor"], max_chars=5)["text"].startswith("🍃"))
        args = dict(op="search", query="stable-window", refs=[source, rule], max_title_chars=10,
                    format="passages", snippet_chars=20)
        (excerpt,) = request(**args)["groups"][0]["hits"]
        self.assertEqual((len(excerpt["title"]), excerpt["title_truncated"]), (10, True))
        read = dict(ref=excerpt["match_ref"], expected_revision=excerpt["revision"],
                    char_offset=excerpt["snippet_offset"])
        pair = dict(op="read", refs=[read, {"ref": guide, "section": "Other"}], total_chars=40, format="report")
        first, second = request(**pair)["items"]
        self.assertIn("stable-window", first["text"])
        self.assertTrue(second["text"].startswith("# Other"))
        self.assertLessEqual(len(first["text"]) + len(second["text"]), 40)
        self.assertEqual(request(op="edit", ref=guide, section="Topic", before="Deployment",
                                 after="Approved", expected_revision=1)["revision"], 2)
        self.assertFalse(request(**req)["groups"][0]["hits"])
        impact = request(op="check", refs=[rule, source], impact_depth=2)["items"]
        self.assertTrue(all(r["ok"] for r in impact))
        self.assertEqual(impact[1]["impacted"][-1]["ref"], guide)
        self.assertIsNone(request(op="list", format="changes")["review_version"])
        update = dict(op="batch", operations=[
            dict(op="check_revision", ref=excerpt["match_ref"], expected_revision=excerpt["revision"]),
            dict(op="edit", ref=guide, section="Topic", expected_revision=2,
                 before="Approved", after="Approved 738")], return_undo=True)
        self.assertTrue(request(**update, dry_run=True)["ok"])
        request(op="edit", ref=source, before="738", after="854")
        blocked = request(**update)
        self.assertEqual([r["error"] for r in blocked["items"]], ["revision", "rolled_back"])
        self.assertFalse(blocked["committed"])
        self.assertEqual(request(op="read", ref=guide)["revision"], 2)
        self.assertTrue(request(**pair)["items"][0]["conflict"])
        self.assertEqual(request(op="prepare", session="closed", prompt="stable-window")["editable_index"]["text"], "")
        (project / ".wiki-notes.json").write_text('{"focus_chars":400,"max_title_chars":48}',encoding="utf8")
        view=request(op="prepare", session="open", prompt="stable-window")
        self.assertIn("stable-window 854",view["index"])
        self.assertIn("#L2]]",view["index"])
        self.assertEqual(view["editable_index"]["text"], "")


    def assert_installed_views(self, request, project):
        original = project / "receipt.txt"
        original.write_bytes(b"first\noriginal wording")
        receipt = request(op="create", attachment_path=str(original),
                          search_text="first\nverified wording\n" + "正文" * 8192)
        self.assertEqual(receipt["extraction_status"], "ready")
        ref = receipt["ref"]
        opts = dict(op="search", query="verified wording", ref=ref, format="grouped")
        self.assertFalse(request(**opts, attachments="metadata")["groups"][0]["hits"])
        hit, = request(**opts)["groups"][0]["hits"]
        self.assertEqual(hit["match_ref"], ref + "#search_text=L2")
        first, second = request(op="read", refs=[ref+"#L2", hit["match_ref"]],
                                total_chars=100, format="report")["items"]
        self.assertEqual([first["text"], second["text"]], ["original wording", "verified wording"])
        self.assertEqual(first["revision"], second["revision"])
        entry = request(op="create", text=f"Original [[{ref}#L2]] and supplied [[{hit['match_ref']}]]")
        preview = request(op="read", ref=entry["ref"], linked_chars=80)
        self.assertEqual([r["text"] for r in preview["linked"]], [first["text"], second["text"]])
        self.assertEqual(request(op="check", ref=entry["ref"])["broken_links"], [])

    def assert_installed_manifest(self, request, project):
        """Archive a real mixed manifest, then review eight chapters from the same evidence."""
        from zipfile import ZipFile

        docs = []
        for ext, count in (("pdf", 12), ("html", 7), ("zip", 4)):
            for i in range(count):
                path = project / f"材料 {i}.{ext}"
                if ext == "pdf":
                    shutil.copyfile(ROOT / "integrations/fixtures/pages.pdf", path)
                elif ext == "html":
                    path.write_text(f"<p>项目 {i}</p>", encoding="utf8")
                else:
                    with ZipFile(path, "w") as z:
                        z.writestr("port.py", f"PORT = {8000+i}\n")
                docs.append(dict(op="create", attachment_path=path.name,
                                 search_text=f"档案\n校对稿 {ext} {i}"))
        docs += [dict(op="create", kind="source", title=f"摘录 {i}",
                      text=f"# 国内\n有效期 {30+i} 天") for i in range(12)]
        manifest = dict(op="batch", atomic=True, operations=docs, idempotency_key="import-receipts")
        self.assertTrue(request(**manifest, dry_run=True)["ok"])
        saved = request(**manifest)
        self.assertTrue(saved["committed"])
        self.assertTrue(request(**manifest)["replayed"])
        refs = [entry["ref"] for entry in saved["items"]]
        self.assertEqual(len(set(refs)), 35)

        # Page both queries independently. Resolve every result using the hit's actual view.
        args = dict(op="search", refs=refs, queries=["校对稿", "有效期"], limit=5, format="grouped")
        hits = [[], []]
        for page_number in range(5):
            result = request(**args)
            for found, group in zip(hits, result["groups"], strict=True):
                found.extend(group["hits"])
            self.assertEqual(result["has_more"], page_number < 4)
            if not result["has_more"]:
                break
            self.assertNotEqual(result["next_cursor"], args.get("cursor"))
            args["cursor"] = result["next_cursor"]
        self.assertEqual([len(group) for group in hits], [23, 12])
        locations = {hit["ref"]: hit for group in hits for hit in group}
        self.assertEqual(set(locations), set(refs))
        windows = [dict(ref=locations[ref]["match_ref"],
                        expected_revision=locations[ref]["revision"]) for ref in refs]
        bodies = request(op="read", refs=windows, total_chars=2000, format="report")["items"]
        self.assertEqual([body["text"] for body in bodies],
                         [doc.get("search_text", doc.get("text")).splitlines()[1] for doc in docs])

        pages = [dict(op="create", title=f"专题 {i}", text="# 国内\n待核对\n# 其他\n待核对") for i in range(8)]
        targets = [r["ref"] for r in request(op="batch", operations=pages)["items"]]
        view = dict(op="read", refs=targets, format="report", total_chars=2000)
        before = request(**view, section="国内")["items"]
        self.assertEqual([r["text"] for r in before], ["# 国内\n待核对"] * 8)
        origin = windows[23]
        update = dict(op="batch", atomic=True, validate_links=True, return_undo=True,
                      idempotency_key="apply-policy",
                      operations=[dict(op="check_revision", **origin)] + [
                          dict(op="edit", ref=page["ref"], expected_revision=page["revision"],
                               section="国内", before="待核对", after=f"{bodies[23]['text']} [[{origin['ref']}]]")
                          for page in before])
        self.assertTrue(request(**update, dry_run=True)["ok"])
        request(op="edit", ref=refs[23], before="30 天", after="7 天", expected_revision=1)
        denied = request(**update)
        self.assertFalse(denied["committed"])
        self.assertEqual([r["error"] for r in denied["items"]], ["revision"] + ["rolled_back"] * 8)
        self.assertEqual(request(**view, section="国内")["items"], before)
        fresh, = request(op="read", refs=[origin["ref"]], format="report")["items"]
        self.assertEqual(fresh["text"], "有效期 7 天")
        update["operations"][0]["expected_revision"] = fresh["revision"]
        for operation in update["operations"][1:]:
            operation["after"] = f"{fresh['text']} [[{origin['ref']}]]"
        self.assertTrue(request(**update, dry_run=True)["ok"])
        receipt = request(**update)
        self.assertTrue(receipt["committed"])
        self.assertTrue(request(**update)["replayed"])
        linked = request(**view, linked_chars=80, max_link_chars=30)["items"]
        self.assertEqual([r["linked"][0]["text"] for r in linked], [fresh["text"]] * 8)
        self.assertTrue(all(r["text"].endswith("# 其他\n待核对") for r in linked))
        self.assertTrue(request(op="batch", **receipt["undo"])["committed"])
        undone = request(**view)["items"]
        self.assertEqual([r["text"] for r in undone], [doc["text"] for doc in pages])
        self.assertEqual([r["revision"] for r in undone], [3] * 8)


if __name__ == "__main__":
    unittest.main()
