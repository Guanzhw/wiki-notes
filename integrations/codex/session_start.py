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

    if name == "PostToolUse" and event.get("tool_name", "").endswith("__wiki_read"):
        reply = event.get("tool_response", {})
        if isinstance(reply, dict):
            for item in reply.get("content", []):
                try:
                    obj = json.loads(item.get("text", ""))
                except ValueError:
                    continue
                if isinstance(obj, dict) and obj.get("representation") in ("text", "original"):
                    op("delivered", ref=obj["ref"], revision=obj["revision"], title=obj["title"])

    if name == "SessionStart":
        view = op("prepare", prompt="")
        state = view["editable_index"]
        context = f"Project notes (wiki-notes). Current-project snapshot for wiki_search, wiki_read, and wiki_list: {session}. For shared projects, follow the injected links or omit session when querying a peer.\n\n{view['index']}"
    else:
        state = op("context")
        context = f"Project navigation: {state['index_ref']} (edit text only).\n{state['text']}" if state["index_changed"] else ""
    for change in state["changes"]:
        context += f"\n{change['change']}: {change['title']} ({change['ref']})"
    if context:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": name, "additionalContext": context}}), flush=True)
        op("delivered", ref=state["ref"], revision=state["revision"], title="INDEX")
        op("ack", changes=state["changes"])


if __name__ == "__main__":
    main()
