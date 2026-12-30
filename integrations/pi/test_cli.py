"""Verify independent Pi CLI sessions and RPC compaction against a loopback-only fixture."""
import argparse
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
from queue import Queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from time import monotonic
from uuid import uuid4


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from image_fixture import check_read, sample_png
LINK = re.compile(r"\[\[source-archive/originals/[^\]\n]+\]\]")
WRITE = "Store the observation supplied by the fixture."
READ = "What was recorded in the other session? Open the original."


def message_text(message):
    content = message["content"]
    if isinstance(content, str):
        return content
    return "\n".join(block["text"] for block in content if block["type"] == "text")


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        if self.path != "/v1/chat/completions":
            self.send_error(404)
            return
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append(body)
        msgs = body["messages"]
        last = msgs[-1]
        call = None
        if last["role"] == "user":
            latest = message_text(last)
            if latest == WRITE:
                call = ("wiki_create", {"kind":"source","text": self.server.source})
            elif latest == "fixture-directory":
                call = ("wiki_list", self.server.page_args)
            elif latest == "fixture-scoped":
                call = ("wiki_search", {"query":"台架", "format":"refs", "refs":["INDEX.md", "objects/missing"]})
            elif latest == "fixture-search":
                call = ("wiki_search", {"queries":["台架", "随机标记"], "kind":"source",
                                        "limit":1, "format":"refs"})
            elif "fixture-upload" in latest:
                call = ("wiki_create", {"attachment_number": 1})
            elif latest == "fixture-save-image":
                call = ("wiki_create", {"attachment_path": "sample.png"})
            elif latest == "fixture-read-image":
                call = ("wiki_read", {"ref": self.server.image_ref})
            elif latest.startswith("Run the scheduled wiki-notes gardener"):
                call = ("wiki_read", {"ref": "wiki-notes://guides/gardener"})
            elif latest == READ:
                links = LINK.findall("\n".join(message_text(m) for m in msgs if m["role"] == "user"))
                if links:
                    call = ("wiki_read", {"ref": links[0]})
        elif last["role"] == "tool" and any("Run the scheduled wiki-notes gardener" in message_text(m)
                                             for m in msgs if m["role"] == "user"):
            if sum(m["role"] == "tool" for m in msgs) == 1:
                ref = LINK.search("\n".join(message_text(m) for m in msgs if m["role"] == "user"))
                call = ("wiki_read", {"ref": ref.group()})
        if call:
            name, args = call
            data = {"tool_calls": [{"id": "call_" + name, "index": 0, "type": "function",
                                    "function": {"name": name, "arguments": json.dumps(args)}}]}
            reason = "tool_calls"
        else:
            data = {"content": "Fixture completed."}
            reason = "stop"
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for delta, finish in [({"role": "assistant", **data}, None), ({}, reason)]:
            event = {"id": "local", "object": "chat.completion.chunk", "model": "replay", "created": 1,
                     "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
            self.wfile.write(b"data: " + json.dumps(event).encode() + b"\n\n")
        self.wfile.write(b"data: [DONE]\n\n")


def manual_compaction(binary, project, env, fixture):
    with ExitStack() as stack:
        p = stack.enter_context(subprocess.Popen(
            [str(binary), "--mode", "rpc", "--no-session", "--model", "wiki-fixture/replay",
             "--thinking", "off", "--no-mcp"], cwd=project, env=env, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, encoding="utf-8"))
        stack.callback(p.kill)
        events = Queue()

        def read_events():
            for line in p.stdout:
                events.put(json.loads(line))
            events.put(None)

        threading.Thread(target=read_events, daemon=True).start()

        def rpc(command, **fields):
            key = uuid4().hex
            p.stdin.write(json.dumps({"id": key, "type": command, **fields}) + "\n")
            p.stdin.flush()
            reply, settled = None, False
            deadline = monotonic() + 30
            while reply is None or (command == "prompt" and not settled):
                event = events.get(timeout=max(0, deadline - monotonic()))
                assert event is not None, f"Pi closed RPC during {command}"
                if event.get("id") == key and event["type"] == "response":
                    assert event["success"], event
                    reply = event.get("data", {})
                settled |= event["type"] == "agent_settled"
            return reply

        session = rpc("get_state")["sessionId"]
        start = len(fixture.requests)
        for turn in range(2):
            rpc("prompt", message=f"Compaction setup {turn}." + " Synthetic history." * 30)
        marker = "Compaction marker " + uuid4().hex
        for req in fixture.requests[start:]:
            assert fixture.source in json.dumps(req, ensure_ascii=False) and marker not in json.dumps(req)
        bridge = [sys.executable, "-B", str(HERE.parent / "bridge.py"), "--project-dir", str(project)]
        saved = subprocess.run(bridge, input=json.dumps({"op": "ingest", "source": marker}) + "\n",
                               cwd=project, env=env, encoding="utf-8", capture_output=True, check=True)
        assert json.loads(saved.stdout)["result"]["created"]
        before = len(fixture.requests)
        compacted = rpc("compact")
        assert compacted["firstKeptEntryId"] and "Fixture completed." in compacted["summary"]
        after = len(fixture.requests)
        assert after > before and all(marker not in json.dumps(req) for req in fixture.requests[before:after])
        rpc("prompt", message="Review the current project history.")
        first = fixture.requests[after]
        indexes = [message_text(m) for m in first["messages"] if m["role"] == "user"
                   and "# Project INDEX" in message_text(m)]
        assert len(indexes) == 1 and fixture.source in indexes[0] and marker in indexes[0]
        assert rpc("get_state")["sessionId"] == session
        print(f"Pi RPC: same session after compact, {after-before} summary request(s); "
              "next user prompt included the concurrently saved observation in its index.")


def run(binary):
    with tempfile.TemporaryDirectory() as scratch, ExitStack() as cleanup:
        root = Path(scratch)
        project, agent = root / "demo project", root / "pi-profile"
        agent.mkdir()
        subprocess.run(["git", "init", "-q", str(project)], check=True)
        fixture = ThreadingHTTPServer(("127.0.0.1", 0), Fixture)
        fixture.source = "本次台架的随机标记为 " + uuid4().hex + "。"
        fixture.requests = []
        worker = threading.Thread(target=fixture.serve_forever, daemon=True)
        worker.start()
        cleanup.callback(fixture.server_close)
        cleanup.callback(worker.join)
        cleanup.callback(fixture.shutdown)
        (agent / "models.json").write_text(json.dumps({"providers": {"wiki-fixture": {
            "api": "openai-completions", "baseUrl": f"http://127.0.0.1:{fixture.server_port}/v1",
            "apiKey": "loopback-fixture", "models": [{"id": "replay", "reasoning": False, "input": ["text", "image"]}]
        }}}), encoding="utf-8")
        (agent / "settings.json").write_text(json.dumps({"compaction": {"keepRecentTokens": 4},
                                                         "retry": {"enabled": False}}), encoding="utf-8")
        node = shutil.which("node")
        if not node:
            raise RuntimeError("Pi requires Node on PATH")
        env = {"PATH": os.path.dirname(node) + os.pathsep + os.defpath, "HOME": str(root),
               "PI_OFFLINE": "1", "PI_CODING_AGENT_DIR": str(agent),
               "WIKI_MEMORY_PYTHON": sys.executable, "WIKI_MEMORY_STORE": str(root / "store"),
               "NO_PROXY": "127.0.0.1,localhost", "HTTP_PROXY": "http://127.0.0.1:1",
               "HTTPS_PROXY": "http://127.0.0.1:1", "NODE_COMPILE_CACHE": str(root / "node-cache")}

        def invoke(*args):
            p = subprocess.run([str(binary), *args], cwd=project, env=env, capture_output=True,
                               stdin=subprocess.DEVNULL, encoding="utf-8", timeout=40)
            if p.returncode:
                raise RuntimeError(f"Pi exited {p.returncode}: {p.stderr[-1200:]}")
            return p.stdout

        def one_session(prompt, name, *attachments):
            before = len(fixture.requests)
            out = invoke("--mode", "json", "--model", "wiki-fixture/replay", "--thinking", "off",
                         "--tools", "wiki_create,wiki_read,wiki_search,wiki_list", "--no-mcp", *attachments, prompt)
            events = [json.loads(line) for line in out.splitlines() if line.startswith("{")]
            session, = [event["id"] for event in events if event["type"] == "session"]
            tool_events = [event for event in events if event["type"] == "tool_execution_end"]
            assert len(tool_events) == 1 and tool_events[0]["toolName"] == name and not tool_events[0]["isError"], (
                f"Pi emitted these tool results: {[(e['toolName'], e['isError']) for e in tool_events]}; "
                f"provider saw {len(fixture.requests)-before} requests")
            first, followup = fixture.requests[before:]
            assert first["model"] == followup["model"] == "replay"
            assert not any(msg["role"] == "tool" for msg in first["messages"])
            result = tool_events[0]["result"]["content"][0]["text"]
            if prompt == "fixture-read-image":
                return session, first, result
            replayed = followup["messages"][-1]
            assert replayed["role"] == "tool" and message_text(replayed) == result
            return session, first, result

        version = invoke("--version").strip()
        invoke("install", str(HERE))
        assert not fixture.requests, "Installation sent a provider request"
        writer, empty, receipt = one_session(WRITE, "wiki_create")
        assert fixture.source not in json.dumps(empty, ensure_ascii=False)
        receipt = json.loads(receipt)
        assert receipt["created"] and receipt["source_path"].endswith(".md")
        reader, first, original = one_session(READ, "wiki_read")
        assert writer != reader
        assert message_text(first["messages"][-1]) == READ and fixture.source not in READ
        indexes = [message_text(m) for m in first["messages"] if m["role"] == "user"
                   and "# Project INDEX" in message_text(m)]
        assert len(indexes) == 1 and fixture.source in indexes[0] and LINK.search(indexes[0])
        assert original == fixture.source
        print(f"Pi {version}: two CLI sessions {writer}, {reader}; four loopback requests; "
              f"wiki_create receipt {receipt['source_path']}, fresh dispatch index and wiki_read original verified.")
        _, _, refs = one_session("fixture-search", "wiki_search")
        assert json.loads(refs) == [receipt["ref"]]
        _, _, scoped = one_session("fixture-scoped", "wiki_search")
        assert json.loads(scoped) == []
        print("Pi CLI: ranked search returned the original source ref and scoped search excluded it.")
        fixture.page_args = {"limit": 1, "format": "refs"}
        _, _, page = one_session("fixture-directory", "wiki_list")
        assert json.loads(page)["items"] == ["INDEX.md"]
        fixture.page_args["cursor"] = json.loads(page)["next_cursor"]
        _, _, page = one_session("fixture-directory", "wiki_list")
        assert json.loads(page) == {"items": [receipt["source_path"]], "next_cursor": None}
        print("Pi CLI: followed the directory cursor from INDEX to the original source.")
        scheduled = [sys.executable, "-B", str(HERE.parent / "gardener.py"),
                     "--project", str(project), "--host", "pi", "--executable", str(binary),
                     "--model", "wiki-fixture/replay"]
        before = len(fixture.requests)
        first_tick = subprocess.run(scheduled, env=env, capture_output=True, text=True, timeout=40, check=True)
        assert "review completed" in first_tick.stdout and len(fixture.requests) == before + 3
        assert 'before=""' in message_text(fixture.requests[-2]["messages"][-1])
        assert fixture.source == message_text(fixture.requests[-1]["messages"][-1])
        idle_tick = subprocess.run(scheduled, env=env, capture_output=True, text=True, timeout=40, check=True)
        assert "unchanged" in idle_tick.stdout and len(fixture.requests) == before + 3
        print("PASS scheduled gardener launched Pi, read the built-in guide, then skipped the unchanged project")
        for seed in (7, 31):
            original_png = sample_png(seed)
            path = project / "sample.png"
            path.write_bytes(original_png)
            writer, _, receipt = (one_session("fixture-upload", "wiki_create", "@sample.png") if seed == 31
                                  else one_session("fixture-save-image", "wiki_create"))
            fixture.image_ref = json.loads(receipt)["ref"]
            path.unlink()
            start = len(fixture.requests)
            reader, _, _ = one_session("fixture-read-image", "wiki_read")
            assert writer != reader
            check_read(fixture.requests[start:], original_png)
        print("PASS two cross-session PNGs reached the Pi provider as native images")
        fixture.page_args = {"format":"changes"}
        _, _, diff = one_session("fixture-directory", "wiki_list")
        changed = json.loads(diff)
        assert changed["review_version"] is not None
        assert [r["change"] for r in changed["items"]] == ["added", "added"]
        assert changed["items"][-1]["ref"] == fixture.image_ref
        print("PASS Pi discovered only the two post-review attachments")
        for filename in ("tone.wav","red.mp4"):
            start = len(fixture.requests)
            proc = subprocess.run([sys.executable, str(HERE.parent/"bridge.py"), "--project-dir", str(project)],
                input=json.dumps({"op":"create", "attachment_path":str(HERE.parent/"fixtures"/filename)}),
                text=True,env=env,capture_output=True,check=True)
            fixture.image_ref = json.loads(proc.stdout)["result"]["ref"]
            _, _, receipt = one_session("fixture-read-image","wiki_read")
            assert json.loads(receipt)["representation"] == "description"
            assert receipt in message_text(fixture.requests[start+1]["messages"][-1])
        manual_compaction(binary, project, env, fixture)
        proc = subprocess.run([sys.executable, str(HERE.parent / "bridge.py"), "--project-dir", str(project)],
            input=json.dumps(dict(op="create", title="Transport", text="Search fixture ID is QZ47.")),
            text=True, env=env, capture_output=True, check=True)
        ref = json.loads(proc.stdout)["result"]["ref"].split("/")[-1]
        (project / ".wiki-notes.json").write_text(json.dumps(dict(focus_chars=600, max_title_chars=5)))
        _, first, _ = one_session("fixture-search", "wiki_search")
        entry = next(message_text(m) for m in first["messages"] if m["role"]=="user"
                     and "# Project INDEX" in message_text(m))
        assert "QZ47" in entry and ref+"#L1" in entry
        assert "Tran…" in entry and "Transport" not in entry
        print("PASS Pi provider received bounded task evidence and line reference")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True, help="Path to the real Pi CLI executable")
    run(parser.parse_args().binary.resolve())
