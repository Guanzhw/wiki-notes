"""Only the active question and the current local snapshot supply the optional view."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from integrations.bridge import run_request
from plugin import WikiNotes
from plugin.store import Project
from plugin.wiki_notes import task_matches


class TaskMatches(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, WIKI_NOTES_STORE=str(self.root), WIKI_NOTES_PROJECT="lab"))
        self.project = self.root / "work"
        self.project.mkdir()
        self.config = self.project / ".wiki-notes.json"
        self.w = WikiNotes(self.root, "lab")
        self.q = "Which marker determines the quartz delivery window?"
        self.ref = self.w.request(
            "create",
            kind="source",
            title="Current conditions",
            text="Instructions\nThe quartz delivery marker is qz-47.",
        )["ref"]
        for i in range(7):
            self.w.request("create", text="unrelated item", title=f"Recent {i}")

    def preview(self, **fields):
        return run_request(
            self.project, dict(op="prepare", session="dev", prompt=fields.pop("prompt", self.q), **fields)
        )

    def test_only_opted_in_local_content_without_new_writes_or_automatic_extraction(self):
        peer = WikiNotes(self.root, "peer")
        peer.request("create", text="quartz delivery marker REMOTE")
        self.w.request("create", title="document", attachment=dict(filename="report.pdf", base64="AA=="))
        self.w.request("edit", ref="INDEX.md", before="", after="Handwritten only")
        original = self.w.prepare("dev")
        self.assertEqual(self.w.prepare("dev", self.q), original)
        self.assertNotIn("qz-47", original["index"])
        self.config.write_text(json.dumps(dict(focus_chars=400, shared_projects={"peer": "Related"})))
        db = Project(self.root, "lab")
        before = db.db.read_bytes()
        with patch("plugin.search.prepare_pdfs", side_effect=AssertionError("Unexpected document scan")):
            view = self.preview()
        self.assertEqual(db.db.read_bytes(), before)
        self.assertIn("qz-47", view["index"])
        self.assertNotIn("REMOTE", view["index"])
        self.assertIn("Handwritten only", view["index"])
        self.assertEqual(view["editable_index"], original["editable_index"])
        self.assertNotIn(self.q, view["index"])
        target = re.search(r"\[\[(.*?)\]\] r1", view["index"])[1]
        self.assertEqual(self.w.read(target, structured=True)["text"], "The quartz delivery marker is qz-47.")
        self.assertNotIn("qz-47", self.preview(focus_chars=0)["index"])
        self.assertNotIn("qz-47", self.preview(prompt="unmatchedword")["index"])

    def test_local_zero_overrides_user_setting_and_matches_doctor(self):
        from integrations.doctor import status

        (self.root / "config.json").write_text('{"focus_chars":400}')
        self.assertEqual(status(self.project)["project"]["focus_chars"], 400)
        self.assertIn("qz-47", self.preview()["index"])
        for value in (0, 501):
            self.config.write_text(json.dumps({"focus_chars": value}))
            self.assertEqual(status(self.project)["project"]["focus_chars"], value)
            self.assertEqual("qz-47" in self.preview()["index"], bool(value))
        self.config.write_text('{"focus_chars":"some"}')
        for call in (self.preview, lambda: status(self.project)):
            with self.assertRaisesRegex(ValueError, "focus_chars"):
                call()

    def test_refresh_uses_current_revision_and_preserves_change_alerts(self):
        self.w.read(self.ref, session="dev")
        self.config.write_text('{"focus_chars":500}')
        self.w.request("edit", ref=self.ref, before="qz-47", after="qz-93")
        view = self.preview()
        self.assertIn("qz-93", view["index"])
        self.assertNotIn("qz-47", view["index"])
        self.assertEqual(view["editable_index"]["changes"][0]["change"], "updated")
        self.w.request("delete", ref=self.ref)
        view = self.preview()
        self.assertNotIn("qz-93", view["index"])
        self.assertEqual(view["editable_index"]["changes"][0]["change"], "deleted")
        self.assertIn("Recent 6", view["index"])

    def test_no_half_references_or_budget_overruns_on_long_user_material(self):
        self.w.request("create", title="long" * 50, text="x " * 2000 + "original quartz " + "y " * 2000)
        p = Project(self.root, "lab")
        with p.transaction() as db:
            for budget in range(0, 1301, 9):
                text = task_matches(p, db, dict(focus_chars=budget, prompt=self.q))
                self.assertLessEqual(len(text), budget)
                self.assertEqual(text.count("[["), text.count("]]"))
                for ref in re.findall(r"\[\[(.*?)\]\]", text):
                    self.assertRegex(ref, r"#L[1-9]\d*$")
        for prompt in ("", "?", "  ", "nonesuch"):
            self.assertEqual(self.w.prepare("new", prompt, focus_chars=500), self.w.prepare("new"))
        for invalid in (False, -1, 2.5, "800"):
            with self.assertRaisesRegex(ValueError, "focus_chars"):
                self.w.prepare("new", "x", focus_chars=invalid)

    def test_codex_submit_includes_the_match_only_on_the_prompt_event(self):
        hook = Path(__file__).parent / "codex" / "session_start.py"
        self.config.write_text('{"focus_chars":500}')

        def emit(event, prompt=""):
            data = dict(session_id="dev", cwd=str(self.project), hook_event_name=event, prompt=prompt)
            return subprocess.check_output(
                [sys.executable, "-B", str(hook)], text=True, input=json.dumps(data)
            )

        self.assertNotIn("qz-47", emit("SessionStart"))
        output = json.loads(emit("UserPromptSubmit", self.q))["hookSpecificOutput"]
        self.assertIn("qz-47", output["additionalContext"])
        self.assertEqual(output["hookEventName"], "UserPromptSubmit")
        self.assertEqual(emit("PostToolUse", self.q), "")
        self.assertEqual(emit("UserPromptSubmit", "unmatchedword"), "")

    def test_first_match_keeps_anchor_and_real_line_under_tight_caps(self):
        cases = [
            ("identifier", "identifier", "🐬" * 1200 + " identifier 173"),
            ("STRASSE", "Straße", "🐬" * 400 + " Straße 173" + "🐬" * 400),
            ("哈哈", "哈哈", "🍎" * 1100 + " 哈哈哈哈 173"),
            ("titlematch", "titlematch", "titlematch " + "🐬" * 900 + " titlematch"),
        ]
        for index, (prompt, token, text) in enumerate(cases):
            name = f"test-{index}"
            w = WikiNotes(self.root, name)
            # Automatic title can be as long as the original or include the same word.
            ref = w.request("create", text=text, kind="source")["ref"]
            p = Project(self.root, name)
            with p.transaction() as db:
                for budget in (*range(1, 240), 300, 400, 600, 700, 800):
                    focus = task_matches(p, db, dict(focus_chars=budget, prompt=prompt))
                    self.assertLessEqual(len(focus), budget)
                    if not focus:
                        self.assertLess(budget, 140)
                        continue
                    self.assertIn(f"[[{ref.split('/',3)[3]}#L1]] r1 · ", focus)
                    excerpt = focus.rsplit(" · ", 1)[-1]
                    self.assertIn(token, excerpt, (budget, excerpt))
                    self.assertIn(excerpt.strip("…"), text)
            self.assertEqual(w.read(ref), text)

    def test_actual_400_char_preview_keeps_the_value_after_the_hit(self):
        self.w.request("create", kind="source", text="preamble\n" + "🍃" * 70000 + " stable-window 854",
                       title="Original evidence for production")
        self.config.write_text('{"focus_chars":400}')
        output = self.preview(prompt="stable-window")["index"]
        self.assertIn("stable-window 854", output)
        self.assertIn("#L2]] r1", output)
