"""Codex SessionStart handler, including its post-compaction source."""

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bridge import run_request


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-dir", type=Path)
    project_override = parser.parse_args().project_dir
    event = json.load(sys.stdin)
    project = project_override or Path(event.get("cwd") or Path.cwd())
    name = event["hook_event_name"]
    session = f"codex:{event['session_id']}"

    def op(operation, **fields):
        return run_request(project, {"op": operation, "session": session, **fields})

    receipts = []
    if name == "PostToolUse" and event.get("tool_name", "").endswith(("__wiki_read", "__wiki_search")):
        reply = event.get("tool_response", {})
        if isinstance(reply, dict):
            receipts = (reply.get("_meta") or {}).get("wiki-notes", [])

    if name == "SessionStart":
        view = op("prepare")
        state = view["editable_index"]
        context = f"Project notes (wiki-notes). Tools always read the current project state.\n\n{view['index']}"
    else:
        prompt = event.get("prompt") if name == "UserPromptSubmit" else None
        state = op("context", delivered=receipts, prompt=prompt)
        context = (
            f"Project navigation: {state['index_ref']} (edit text only).\n{state['text']}"
            if state["index_changed"]
            else ""
        )
        if state.get("focus"):
            context = "\n".join(x for x in (context, state["focus"]) if x)
    for change in state["changes"]:
        context += f"\n{change['change']}: {change['title']} ({change['ref']})"
    if context:
        print(
            json.dumps({"hookSpecificOutput": {"hookEventName": name, "additionalContext": context}}), flush=True
        )
        op("ack", index_revision=state["revision"], changes=state["changes"])


if __name__ == "__main__":
    main()
