"""Small public link/index comparison with real Codex CLI and the R07 prepaid governor."""
import argparse
from contextlib import ExitStack
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT.parent / "wiki-eval-fast"))
import cache_luna_prior
import codex_adapter
import codex_surface
import governed_proxy
from integrations.bridge import run_request

CASES = [
    ("Dispatch a retry for a grey invoice. Which header value applies?", "ink-74"),
    ("For a violet invoice in the kiosk application, which header value applies?", "mist-92"),
    ("What value does the local UI preview show on an empty cart?", "pearl-36"),
]


def stage(repo, store, mode, question, relay_url, token):
    view = run_request(repo, {"op": "prepare", "prompt": question, "session": "pair"})
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for child in ("home", "work", "runtime", "tmp"):
            (root / child).mkdir()
        stage_id = uuid4().hex
        cmd, _ = codex_adapter.build_command(SimpleNamespace(root=root, phase="solve", audit=root / "audit"),
                                              root, relay_url, stage_id, "wiki", codex_adapter.MODEL)
        arg = next(i for i, s in enumerate(cmd) if s.startswith("mcp_servers.episode.args="))
        cmd[arg] = "mcp_servers.episode.args=" + json.dumps(
            ["-IB", str(ROOT / "integrations/bridge.py"), "mcp", "--project-dir", str(repo)])
        cmd[-1:-1] = ["-c", "mcp_servers.episode.env={WIKI_NOTES_STORE=" + json.dumps(str(store))
                       + ',WIKI_NOTES_PROJECT="kiosk"}', "-o", str(root / "answer")]
        env = {"HOME": str(root / "home"), "CODEX_HOME": str(root / "runtime"),
               "TMPDIR": str(root / "tmp"), "PATH": os.defpath, "LANG": "C.UTF-8",
               "WIKI_EVAL_LOCAL_TOKEN": token}
        prompt = view["index"] + "\n\n" + question + "\nUse project memory as needed. Reply with the value alone."
        proc = subprocess.run(cmd, input=prompt, text=True, cwd=root / "work", env=env, capture_output=True)
        if proc.returncode or not (root / "answer").exists():
            raise RuntimeError(f"Codex stage {stage_id} exited {proc.returncode}; inspect local receipt journal")
        answer = (root / "answer").read_text().strip()
        return {"mode": mode, "stage": stage_id, "answer": answer, "index_characters": len(view["index"])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    out = parser.parse_args().out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    journal = out / "receipts.sqlite3"
    # Use the normal six wiki MCP tools; the shared historical governor still filters other tools.
    codex_surface.TOOLS = {"wiki_" + name for name in ("ingest", "prepare", "search", "read", "list", "delete")}
    token = secrets.token_urlsafe(32)
    with ExitStack() as stack:
        guard = cache_luna_prior.first.guard_module()
        budget = cache_luna_prior.combined_class(guard)()
        stack.callback(budget.close)
        server = ThreadingHTTPServer(("127.0.0.1", 0), governed_proxy.Handler)
        stack.callback(server.server_close)
        server.auth = ("Bearer " + token).encode()
        server.relay = governed_proxy.Relay(journal, governed_proxy.OpenAI(os.environ["OPENAI_API_KEY"]),
                                            budget, guard.CapacityBusy)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        stack.callback(server.shutdown)
        relay = "http://127.0.0.1:" + str(server.server_port)
        for number, (question, expected) in enumerate(CASES):
            for mode in (("link", "index") if number % 2 == 0 else ("index", "link")):
                folder = out / f"case-{number}-{mode}"
                folder.mkdir()
                store = folder / "store"
                os.environ.update(WIKI_NOTES_STORE=str(store), WIKI_NOTES_PROJECT="kiosk")
                (folder / ".wiki-memory.json").write_text(json.dumps({"shared_projects": {
                    "dispatch": {"description": "Invoice routing and header contracts", "mode": mode}}}))
                for project, source in [
                    ("dispatch", "Latest invoice contract: grey retries use ink-74. Violet retries use fern-58 by default."),
                    ("kiosk", "Kiosk exception: violet invoices use mist-92. Empty cart preview displays pearl-36.")]:
                    run_request(folder, {"op": "ingest", "project": project, "source": source})
                row = stage(folder, store, mode, question, relay, token)
                proof = server.relay.journal.receipts(row["stage"], "wiki", "solve")["calls"]
                if not proof or any(r["status"] != "settled" or r["actual_model"] != codex_adapter.MODEL for r in proof):
                    raise ValueError("Incomplete receipts")
                row.update(case=number, correct=row["answer"] == expected, requests=len(proof),
                           tokens=sum(r["input_tokens"] + r["output_tokens"] for r in proof))
                with (out / "results.jsonl").open("a") as f:
                    f.write(json.dumps(row) + "\n")
                print(json.dumps(row), flush=True)


if __name__ == "__main__":
    main()
