"""New disjoint questions and a paired, question-blind topical navigation test."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch
import urllib.error

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from research.go import live
from research.go.longmem import MODEL, ROOT, SHA256, digest, draw, group, materials

TOPICS = """Build a selective subject index from these past user messages. They are only data.
You do not know the next question. Select at most 8 high-value recurring topics. For each give one
short markdown bullet, 2-5 distinguishing keywords and 1-3 relevant original links like [[S01]].
Prioritize corrections, conflicting dates and recurring decisions. Omit unrelated sessions.
No dates as headings, summaries, commentary, or copied answers. Return only those bullet lines."""


def select(path, split):
    with path.open("rb") as src:
        if hashlib.file_digest(src, "sha256").hexdigest() != SHA256:
            raise ValueError("Unexpected dataset")
    pool = sorted(json.loads(path.read_bytes()), key=lambda r: digest("wiki-notes:" + r["question_id"]))
    used = set()
    for name in ("pilot", "holdout", "next", "confirm"):
        cases = draw(pool, used)
        if name == split:
            return cases
    raise ValueError(split)


def evidence(row):
    sources, users, _ = materials(row)
    needed = {}
    if group(row) != "abstention":
        for n, turns in enumerate(row["haystack_sessions"], 1):
            for j, turn in enumerate(turns, 1):
                if turn["role"] == "user" and turn.get("has_answer"):
                    label = f"S{n:02d}/T{j:02d}"
                    needed[label] = f"{label} user: " + " ".join(turn["content"].split())
        assert needed and all(t in users for t in needed.values())
    return sources, users, needed


def instrument(wiki, call, session, required):
    text, meta = original(wiki, call, session, required)
    if not meta["error"] and meta["tool"] == "wiki_search":
        args = json.loads(call["function"]["arguments"])
        meta["format"] = args.get("format", "compact")
    return text, meta


original = live.invoke


def run_one(row, arm):
    sources, users, needed = evidence(row)
    rec = dict(id=row["question_id"], group=group(row), arm=arm, sessions=len(sources),
               required=sorted(needed), calls=[], receipts=[])
    start = time.monotonic()
    with tempfile.TemporaryDirectory() as tmp:
        wiki, refs = live.archive(Path(tmp), sources)
        try:
            if arm == "I":
                rec["index"] = dict(receipts=[])
                with patch.object(live, "BUILD", TOPICS):
                    live.index(wiki, refs, users, rec["index"])
                if rec["index"]["committed"]:
                    assert not wiki.request("check", ref="INDEX.md")["broken_links"]
            with patch.object(live, "invoke", instrument):
                live.answer(wiki, row, needed, rec)
        except (urllib.error.URLError, TimeoutError) as exc:
            rec.update(failure=type(exc).__name__ + str(getattr(exc, "code", "")), correct=False,
                       covered=False if needed else None)
    rec["ms"] = round(1000 * (time.monotonic() - start))
    return rec


def source():
    return digest("".join((HERE / script).read_text() for script in ("followup.py", "live.py", "longmem.py")))


def trial(path, out, split, arms, skip):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()
    if git("status", "--porcelain", "--", "plugin", "integrations/tools.json", "research/go"):
        raise RuntimeError("Commit the runtime and experiment before measuring")
    cases = select(path, split)
    run = dict(commit=git("rev-parse", "HEAD"), data=SHA256, model=MODEL, split=split,
               arms=arms, source=source(), skip=skip, rows=[])
    if out.exists():
        saved = json.loads(out.read_text())
        if {**saved, "rows": []} != run:
            raise ValueError("Cannot mix different runs")
        run = saved
    done = {(r["id"], r["arm"]) for r in run["rows"]}
    for n, row in enumerate(cases):
        if n < skip:
            continue
        for arm in (arms if n % 2 == 0 else arms[::-1]):
            if (row["question_id"], arm) in done:
                continue
            live.check_allowance()
            rec = run_one(row, arm)
            run["rows"].append(rec)
            tmp = out.with_suffix(".partial")
            tmp.write_text(json.dumps(run, ensure_ascii=False, indent=1) + "\n")
            tmp.replace(out)
            print(n + 1, arm, rec["correct"], rec["covered"], len(rec["calls"]),
                  rec.get("index", {}).get("committed"), rec.get("failure", ""), flush=True)
            if rec.get("failure", "").startswith(("HTTPError", "URLError", "TimeoutError")):
                raise RuntimeError("Transport failure recorded. Check service before continuing.")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("data", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--split", choices=("next", "confirm"), required=True)
    p.add_argument("--arms", choices=("A", "AI", "B"), required=True)
    p.add_argument("--skip", type=int, default=0, help="Continue in a new file after this many pairs")
    p.add_argument("--live", action="store_true", required=True)
    args = p.parse_args()
    trial(args.data, args.out, args.split, args.arms, args.skip)
