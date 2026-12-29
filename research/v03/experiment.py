"""Paired, public synthetic workloads. Only 'run --live' can call a model."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tarfile
import tempfile
import time
from unittest.mock import patch
from uuid import UUID

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
RESULTS = ROOT / "results" / "v03"
MODEL = "openai/gpt-6-luna"
PREFIX = ("只依据本项目笔记完成任务，最多用六次工具。证据不足只答 UNKNOWN。"
          "没有要求修改时只读。遵守指定输出格式。\n")
TOOLS = "wiki_list,wiki_search,wiki_read,wiki_check"
WRITE = ",wiki_create,wiki_edit,wiki_delete,wiki_batch"


def digest(value):
    return hashlib.sha256(value).hexdigest()


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def seed(runtime, store, case):
    # Run in a fresh interpreter so neither host ever imports the other version.
    sys.path.insert(0, str(runtime))
    from plugin import WikiNotes
    from plugin import writes
    notes = WikiNotes(store, "lab")
    refs = {}

    def fixture_id():
        return UUID(bytes=hashlib.sha256(f"{case['name']}/{len(refs)}".encode()).digest()[:16])

    with patch.object(writes, "uuid4", fixture_id), patch.object(writes, "now", lambda: "2026-01-01T00:00:00+00:00"):
        for alias, title, text, *kind in case["notes"]:
            refs[alias] = notes.request("create", title=title, text=text.format_map(refs),
                                        kind=kind[0] if kind else "page")["ref"]
        if case.get("index"):
            notes.request("edit", ref="INDEX.md", before="", after=case["index"].format_map(refs))


def collect(output, expected, evidence):
    receipts, tools, texts, answer = [], [], [], None
    pending = {}
    for line in output.splitlines():
        if not line.startswith("{"):
            continue
        event = json.loads(line)
        if event["type"] == "tool_execution_start":
            call = {"tool": event["toolName"], "args": event["args"]}
            pending[event["toolCallId"]] = call
            tools.append(call)
        if event["type"] == "tool_execution_end":
            call = pending.pop(event["toolCallId"])
            call["error"] = event["isError"]
            content = event["result"]["content"]
            call["delivered"] = [any(w in item.get("text", "") for item in content)
                                 and not event["isError"] for w in evidence]
            call["output_hash"] = digest(json.dumps(content, sort_keys=True).encode())
        if event["type"] == "tool_execution_end" and not event["isError"]:
            texts.extend(item["text"] for item in event["result"]["content"] if item["type"] == "text")
        if event["type"] != "message_end" or event["message"]["role"] != "assistant":
            continue
        msg = event["message"]
        if msg.get("stopReason") not in ("stop", "toolUse") or msg["model"] != MODEL.split("/")[-1]:
            raise ValueError("Incomplete model turn or wrong model")
        usage = msg["usage"]
        assert sum(usage[k] for k in ("input", "cacheRead", "cacheWrite", "output")) == usage["totalTokens"] > 0
        receipts.append({"id_hash": digest(msg["responseId"].encode()),
                         "input": usage["totalTokens"] - usage["output"], "output": usage["output"],
                         "estimate_usd": round(usage["cost"]["total"], 9)})
        if msg["stopReason"] == "stop":
            answer = "".join(t["text"] for t in msg["content"] if t["type"] == "text").strip()
    if answer is None or not receipts or pending:
        raise ValueError("Missing final response")
    return dict(answer=answer, correct=answer == expected, calls=tools, over_limit=len(tools) > 6,
                delivered=[any(w in text for text in texts) for w in evidence],
                tool_chars=sum(map(len, texts)), receipts=receipts)


def session(binary, runtime, temp, store, question, expected, evidence, write):
    with tempfile.TemporaryDirectory(dir=temp) as d:
        cwd = Path(d)
        profile = cwd / "profile"
        profile.mkdir()
        (profile / "settings.json").write_text('{"retry":{"enabled":false}}')
        env = {key: os.environ[key] for key in ("PATH", "OPENAI_API_KEY", "SSL_CERT_FILE", "NODE_EXTRA_CA_CERTS",
                                               "LANG", "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY") if key in os.environ}
        env.update(HOME=d, PI_CODING_AGENT_DIR=str(profile), PI_OFFLINE="1", WIKI_NOTES_PYTHON=sys.executable,
                   WIKI_NOTES_PROJECT="lab", WIKI_NOTES_STORE=str(store))
        start = time.monotonic()
        result = subprocess.run([binary, "--no-extensions", "-e", str(runtime / "integrations/pi/index.js"),
                                 "--no-mcp", "--no-context-files", "--no-skills", "--mode", "json", "--no-session",
                                 "--model", MODEL, "--thinking", "low", "--tools", TOOLS + (WRITE if write else ""),
                                 PREFIX + question], stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8",
                                cwd=cwd, env=env, timeout=100, check=True)
        return {**collect(result.stdout, expected, evidence), "ms": round(1000 * (time.monotonic() - start))}


def snapshot(runtime, store):
    cmd = [sys.executable, "-B", runtime / "plugin/wiki_notes.py", "--store", store, "--project", "lab"]

    def call(op, **fields):
        response = subprocess.check_output(cmd, input=json.dumps(dict(op=op, **fields))+"\n", text=True)
        value = json.loads(response)
        assert value["ok"]
        return value["result"]

    page = call("list", limit=25, structured=True)
    assert not page["has_more"]
    return [{k: item.get(k) for k in ("ref", "title", "kind", "text", "description", "arxiv", "revision")}
            for item in call("read", refs=page["items"], structured=True)]


def load_cases(path):
    module = runpy.run_path(str(path))
    return {arm: list(module["cases"](arm)) for arm in ("ABC" if "postcondition" in module else "AB")}


def run(args, path, file):
    before = json.loads(file.read_text()) if file.exists() else {}
    out = args.out or file
    binary = os.environ.get("PI_BIN", "pi")
    host = subprocess.check_output([binary, "--version"], text=True).strip()
    assert host == "1.7.0"
    specs = load_cases(path)
    commits = {arm: git("rev-parse", (ref or before["commits"][arm]) + "^{commit}").decode().strip()
               for arm, ref in zip("AB", (args.base, args.candidate))}
    if "C" in specs:
        commits["C"] = git("rev-parse", "v0.2.0^{commit}").decode().strip()
    grade = runpy.run_path(str(path)).get("postcondition")
    data = dict(round=args.number, fixture=digest(path.read_bytes()), commits=commits, pi=host, model=MODEL,
                harness=digest(Path(__file__).read_bytes()), results=[])
    checkpoint = out.with_suffix(".partial")
    if out.exists():
        raise FileExistsError("Choose a new output with --out")
    if checkpoint.exists():
        previous = json.loads(checkpoint.read_text())
        assert {**previous, "results": []} == data
        data = previous
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        for arm, commit in commits.items():
            with tarfile.open(fileobj=io.BytesIO(git("archive", commit, "plugin", "integrations", "package.json"))) as src:
                src.extractall(root / arm, filter="data")
        for i in range(len(specs["A"])):
            for arm in (list(specs) if i % 2 == 0 else list(reversed(specs))):
                case = specs[arm][i]
                name = case["name"]
                if any(r["case"] == name and r["arm"] == arm for r in data["results"]):
                    continue
                code = root / arm
                store = root / f"store-{i}-{arm}"
                subprocess.run([sys.executable, "-B", __file__, "seed", str(code), str(store)], check=True,
                               input=json.dumps(case), text=True)
                if grade:
                    before_state = snapshot(code, store)
                for turn, (prompt, expected, evidence) in enumerate(case["turns"]):
                    row = session(binary, code, root, store, prompt, expected, evidence,
                                  turn in case.get("writes", []))
                    row.update(arm=arm, case=name, turn=turn)
                    if grade:
                        after = snapshot(code, store)
                        ok = grade(name, turn, before_state, after)
                        row.update(state_ok=ok, correct=(row["correct"] and ok))
                        if not turn:
                            row["initial"] = before_state
                        if before_state != after:
                            row["state"] = after
                        before_state = after
                    data["results"].append(row)
                    print(arm, name, turn, repr(row["answer"])[:110], row["correct"], row["delivered"],
                          [c["tool"] for c in row["calls"]], total(row), flush=True)
                checkpoint.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    verify(data, path)
    checkpoint.rename(out)


def total(row):
    return sum(r["input"] + r["output"] for r in row["receipts"])


def verify(data, path):
    assert data["fixture"] == digest(path.read_bytes())
    assert data["pi"] == "1.7.0" and data["model"] == MODEL
    specs = load_cases(path)
    grade = runpy.run_path(str(path)).get("postcondition")
    assert set(data["commits"]) == set(specs)
    assert len(data["results"]) == sum(len(c["turns"]) for cases in specs.values() for c in cases)
    assert [c["name"] for c in specs["A"]] == [c["name"] for c in specs["B"]]
    assert [c["turns"] for c in specs["A"]] == [c["turns"] for c in specs["B"]]
    seen = set()
    for arm, cases in specs.items():
        rows = [r for r in data["results"] if r["arm"] == arm]
        keys = [(c["name"], t, expected, evidence) for c in cases
                for t, (_, expected, evidence) in enumerate(c["turns"])]
        assert len(rows) == len(keys)
        for row, (name, t, answer, evidence) in zip(rows, keys):
            assert (row["case"], row["turn"]) == (name, t)
            ok = True
            if grade:
                if not t:
                    state = row["initial"]
                after = row.get("state", state)
                ok = grade(name, t, state, after)
                assert row["state_ok"] == ok
                state = after
            assert row["correct"] == (row["answer"] == answer and ok)
            assert len(row["delivered"]) == len(evidence)
            if data["round"] != "01":
                assert row["delivered"] == [any(c["delivered"][j] for c in row["calls"])
                                            for j in range(len(evidence))]
            assert row["over_limit"] == (len(row["calls"]) > 6)
            assert total(row) > 0
            for item in row["receipts"]:
                assert item["id_hash"] not in seen and item["input"] > 0 and item["output"] > 0
                seen.add(item["id_hash"])
        print(data["round"], arm, f'{sum(r["correct"] for r in rows)}/{len(rows)}',
              "supported", sum(r["correct"] and all(r["delivered"]) for r in rows),
              "tools", sum(len(r["calls"]) for r in rows), "over", sum(r["over_limit"] for r in rows),
              "tokens", sum(map(total, rows)), "chars", sum(r["tool_chars"] for r in rows))


if __name__ == "__main__":
    if sys.argv[1:2] == ["seed"]:
        seed(*sys.argv[2:], json.load(sys.stdin))
    elif sys.argv[1:] == ["verify"]:
        for file in sorted(RESULTS.glob("r??.json")):
            verify(json.loads(file.read_text()), HERE / (file.stem + ".py"))
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("command", choices=["run"])
        parser.add_argument("number", choices=[f"{n:02}" for n in range(1, 11)])
        parser.add_argument("--base")
        parser.add_argument("--candidate")
        parser.add_argument("--out", type=Path)
        parser.add_argument("--live", action="store_true", required=True)
        args = parser.parse_args()
        run(args, HERE / f"r{args.number}.py", RESULTS / f"r{args.number}.json")
