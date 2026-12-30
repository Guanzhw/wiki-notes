"""Clock-triggered project maintenance. Run once from a scheduler, or keep a watcher running."""
import argparse
from contextlib import closing
import json
import math
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from integrations.bridge import bound_project, store_path
from plugin.wiki_notes import GARDENER_REF
from plugin.store import Project
from plugin.review import acknowledge, checkpoint_path, revisions

TASK = (f"Run the scheduled wiki-notes gardener for the current project. Read {GARDENER_REF} "
        "using wiki_read, then review current project notes for reusable cross-page decisions, "
        "duplication or inconsistencies. Check relevant evidence and exceptions. Apply useful changes "
        "with the wiki tools and read them back. If no changes are useful, finish.")


def tool_calls(events):
    """Map the three CLIs' JSON events to the wiki tool, arguments, output and success."""
    pi_inputs = {}
    for event in events:
        kind = event.get("type")
        if kind in ("turn.failed", "error") or (
            kind == "message_end" and event["message"].get("stopReason") in ("error", "aborted")
        ):
            raise ValueError("The gardener host reported a failed turn")
        if kind == "tool_execution_start":
            pi_inputs[event["toolCallId"]] = event.get("args", {})
        elif kind == "tool_execution_end":
            yield (event["toolName"], pi_inputs.pop(event["toolCallId"], {}),
                   event.get("result"), not event.get("isError"))
        elif kind == "item.completed" and event["item"].get("type") == "mcp_tool_call":
            item = event["item"]
            if item.get("server") in ("wiki_notes", "wiki_memory"):
                result = item.get("result") or {}
                yield (item["tool"], item.get("arguments", {}), result,
                       item.get("status") == "completed" and not result.get("isError"))
        elif kind == "tool_use":
            item = event["part"]
            state = item["state"]
            if item["tool"] == "execute":
                # OpenCode 2 reports native Code Mode subcalls independently of the JS return value.
                metadata = state.get("metadata", {}).get("metadata", {})
                for call in metadata.get("toolCalls", []):
                    yield call["tool"], call.get("input", {}), None, call["status"] == "completed"
            else:
                yield item["tool"], state["input"], state.get("output"), state["status"] == "completed"


def checked_review(events):
    """A clean CLI exit alone can hide a refused call or an editor conflict."""
    inspected = failed = False
    for name, args, output, ok in tool_calls(events):
        if name in ("wiki_edit", "wiki_create", "wiki_delete", "wiki_batch"):
            if isinstance(output, dict) and "content" in output:
                output = next((p["text"] for p in output["content"] if p["type"] == "text"), "")
            if isinstance(output, str):
                try:
                    output = json.loads(output)
                except ValueError:
                    pass
            if not ok or (isinstance(output, dict) and (output.get("conflict") or output.get("ok") is False)):
                failed = True
        elif ok and name in ("wiki_list", "wiki_search", "wiki_check"):
            inspected = True
        elif ok and name == "wiki_read":
            refs = [args.get("ref"), *args.get("refs", [])]
            inspected |= any(ref and ref != GARDENER_REF for ref in refs)
    if failed:
        raise ValueError("Review incomplete: unresolved write")
    if not inspected:
        raise ValueError("Review incomplete: no successful project lookup")


def run_host(project, command, store):
    env = dict(os.environ, WIKI_NOTES_STORE=str(store.resolve()))
    with subprocess.Popen([*command, TASK], cwd=project, env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, text=True, encoding="utf-8") as host:
        events = (json.loads(line) for line in host.stdout if line.lstrip().startswith("{"))
        try:
            checked_review(events)
        finally:
            host.stdout.close()
        if host.wait():
            raise subprocess.CalledProcessError(host.returncode, command)


def review(project, command):
    store = store_path()
    memory = Project(store, bound_project(project))
    # Separate DB: serialize gardeners across worktrees without blocking normal note writes.
    with closing(sqlite3.connect(checkpoint_path(memory), timeout=0)) as db, db:
        try:
            db.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as error:
            if str(error) == "database is locked":
                return "already running"
            raise
        db.execute("CREATE TABLE IF NOT EXISTS checkpoint (id INTEGER PRIMARY KEY, version INTEGER NOT NULL)")
        prior = db.execute("SELECT version FROM checkpoint WHERE id=1").fetchone()
        with memory.transaction() as notes:
            version, = notes.execute("SELECT version FROM state").fetchone()
            if not version or prior == (version,):
                return "unchanged"
            inputs = revisions(notes)
        run_host(project, command, store)
        # Only acknowledge inputs seen at launch. Concurrent changes stay eligible on the next tick.
        acknowledge(db, version, inputs)
        return "review completed"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, default=Path.cwd())
    parser.add_argument("--host", required=True, choices=["pi", "codex", "opencode"])
    parser.add_argument("--executable", help="Path to the installed host CLI")
    parser.add_argument("--model", help="Use a specific model configured in this host")
    parser.add_argument("--every-minutes", type=float, help="Keep checking at this interval; otherwise check once")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.every_minutes is not None and not (math.isfinite(args.every_minutes) and args.every_minutes > 0):
        parser.error("The interval must be positive and finite")
    argv = {"pi": ["--no-session", "--mode", "json", "-p"],
            "codex": ["exec", "--json", "--ephemeral", "--skip-git-repo-check"],
            "opencode": ["run", "--format", "json", "--title", GARDENER_REF]}[args.host]
    cmd = [args.executable or args.host, *argv]
    if args.model:
        cmd += ["--model", args.model]
    project = args.project.resolve(strict=True)
    if args.worker:
        try:
            print(review(project, cmd), flush=True)
        except (ValueError, OSError, subprocess.CalledProcessError, sqlite3.Error) as error:
            parser.exit(1, f"wiki-notes gardener: {error}\n")
        return

    # The worker, rather than the interruptible clock, owns the SQLite transaction.
    # A stopped clock leaves an admitted host and its lock together until that run finishes.
    worker = [sys.executable, "-B", __file__, "--worker", "--project", str(project), "--host", args.host,
              "--executable", cmd[0]]
    if args.model:
        worker += ["--model", args.model]
    group = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt"
             else {"start_new_session": True})
    while True:
        try:
            status = subprocess.Popen(worker, **group).wait()
            if status:
                raise subprocess.CalledProcessError(status, worker)
        except (OSError, subprocess.CalledProcessError) as error:
            if args.every_minutes is None:
                parser.exit(1, f"wiki-notes gardener: {error}\n")
            print(f"wiki-notes gardener: {error}", file=sys.stderr, flush=True)
        if args.every_minutes is None:
            break
        time.sleep(args.every_minutes * 60)


if __name__ == "__main__":
    main()
