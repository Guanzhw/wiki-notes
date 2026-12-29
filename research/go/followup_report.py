"""Offline provenance, case pairing and regrading of the second external experiment."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from research.go.followup import evidence, select
from research.go.longmem import GROUPS, MODEL, ROOT, SHA256, correct, digest, group
from research.go.report import RESULTS, check, grounded, load, pairs, recommend, summarize, verify

RUNS = {
    "next-ai": ("4c797d4", "next", "AI", 0, 1),
    "next-rest": ("f73f1b3", "next", "AI", 1, 38),
    "next-b": ("151e075", "next", "B", 0, 20),
    "confirm-a": ("4c797d4", "confirm", "A", 0, 20),
    "confirm-b": ("245fa96", "confirm", "B", 0, 20),
}


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True)


def audit(data=None, directory=RESULTS):
    first = load(directory=directory)
    all_ids = {r["id"].removesuffix("_abs") for part in first.values() for r in part}
    seen = {v["id_hash"] for part in first.values() for row in part
            for v in row["receipts"] + row.get("index", {}).get("receipts", [])}
    parts = defaultdict(list)
    for name, (sha, split, arms, skip, length) in RUNS.items():
        record = json.loads((directory / (name + ".json")).read_text())
        source = digest("".join(git("show", f"{sha}:research/go/{k}.py")
                                for k in ("followup", "live", "longmem")))
        check((record["source"], record["commit"], record["data"], record["model"]) ==
              (source, git("rev-parse", sha).strip(), SHA256, MODEL), name)
        check((record["split"], record["arms"], record.get("skip", 0), len(record["rows"])) ==
              (split, arms, skip, length), name)
        for row in record["rows"]:
            check(row["arm"] in arms, name)
            verify(row, seen, index_arm="I")
            parts[split + row["arm"]].append(row)
    for split in ("next", "confirm"):
        base = parts[split + "A"]
        check(Counter(r["group"] for r in base) == {g: 4 for g in GROUPS}, split)
        for r in base:
            key = r["id"].removesuffix("_abs")
            check(key not in all_ids, key)
            all_ids.add(key)
        if data:
            cases = select(data, split)
            for r, case in zip(base, cases, strict=True):
                sources, _, needed = evidence(case)
                check((r["id"], r["sessions"], r["group"], r["required"]) ==
                      (case["question_id"], len(sources), group(case), sorted(needed)), r["id"])
        for arm in ("AIB" if split == "next" else "AB"):
            offset = int(arm == "I")
            for j, (a, b) in enumerate(zip(base[offset:], parts[split + arm], strict=True), offset):
                check(all(a[k] == b[k] for k in ("id", "group", "sessions", "required")), a["id"])
                if data:
                    check(b["correct"] == correct(cases[j], b.get("answer", "")), b["id"])
    return dict(parts)


def stats(rows):
    return dict(**summarize(rows), attempted=len(rows),
                temporal=sum(grounded(r) for r in rows if r["group"] == "temporal-reasoning"),
                formats=dict(Counter(c["format"] for r in rows for c in r["calls"] if "format" in c)),
                qualified=sum("line_contains" in c["fields"] for r in rows for c in r["calls"]))


def policy(before, after):
    return (recommend(before, after) and after["abstain"] >= before["abstain"]
            and after["temporal"] >= before["temporal"])


def report(parts):
    summaries = {name: stats(rows) for name, rows in parts.items()}
    paired = [(a, b) for a, b in zip(parts["nextA"][1:], parts["nextI"], strict=True)
              if b["index"]["committed"]]
    index = dict(interrupted=1, linked=sum(len(r["index"]["linked"]) for _, r in paired),
                 outcomes=dict(Counter(r["index"]["receipts"][0]["finish"] for r in parts["nextI"])),
                 committed_pairs=[stats(rows) for rows in zip(*paired)])
    by_split = {s: pairs(parts[s+"A"], parts[s+"B"]) for s in ("next", "confirm")}
    return dict(runs=summaries, pairs=by_split, index=index,
                recommend_index=len(paired) >= 18 and policy(summaries["nextA"], summaries["nextI"]),
                recommend_new_defaults=policy(summaries["nextA"], summaries["nextB"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path)
    print(json.dumps(report(audit(parser.parse_args().data)), ensure_ascii=False, indent=2))
