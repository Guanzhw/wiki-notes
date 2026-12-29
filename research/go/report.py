"""Recount the 0.5 experiment offline. Optional --data also reselects cases and grades short answers."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from research.go.longmem import GROUPS, MODEL, ROOT, SHA256, correct, digest, group, materials, select

RESULTS = ROOT / "results/v05"
RUNS = {"pilot": ("pilot", "AB"), "candidate": ("pilot", "A"),
        "control": ("holdout", "A"), "final": ("holdout", "A")}


def check(condition, tag):
    if not condition:
        raise ValueError(tag)


def verify(row, receipts, case=None, *, index_arm="B"):
    tag = (row["id"], row["arm"])
    required = set(row["required"])
    if case is not None:
        sources, _, labels = materials(case)
        check((len(sources), sorted(labels), group(case)) ==
              (row["sessions"], row["required"], row["group"]), tag)
        if labels:
            annotated = sum(1 for turns in case["haystack_sessions"] for t in turns
                            if t["role"] == "user" and t.get("has_answer"))
            check(annotated == len(labels), tag)
        check(correct(case, row.get("answer", "")) == row["correct"], tag)
    check(bool(required) == (row["group"] != "abstention"), tag)
    check(len(row["calls"]) <= 6 and ("answer" in row) != ("failure" in row), tag)
    check(not row.get("failure") or not row["correct"], tag)
    seen = set()
    for call in row["calls"]:
        check(call["tool"] in ("wiki_read", "wiki_list", "wiki_search"), tag)
        check(call["clipped"] == (call["chars"] > 24000), tag)
        check(not call["error"] or not call["evidence"], tag)
        for key in ("args_hash", "result_hash"):
            check(re.fullmatch("[a-f0-9]{64}", call[key]), tag)
        seen.update(call["evidence"])
    check(seen <= required and row["covered"] == (seen == required if required else None), tag)
    check(("index" in row) == (row["arm"] == index_arm), tag)
    index = row.get("index", {})
    if index:
        check(len(index["receipts"]) == 1, tag)
        check(not index["committed"] or index["linked"], tag)
    for r in index.get("receipts", []) + row["receipts"]:
        receipt = r["id_hash"]
        check(re.fullmatch("[a-f0-9]{64}", receipt) and receipt not in receipts, tag)
        receipts.add(receipt)
        check((r["model"], r["billing"]) == (MODEL, "go"), tag)
        check(r["input"] >= r["cached"] >= 0 and r["output"] >= 0, tag)


def load(data=None, directory=RESULTS):
    source = digest((HERE / "live.py").read_text() + (HERE / "longmem.py").read_text())
    rows, selected, receipts = {}, {}, set()
    for name, (split, arms) in RUNS.items():
        run = json.loads((directory / f"{name}.json").read_text())
        check((run["data"], run["source"], run["model"], run["split"], run["arms"]) ==
              (SHA256, source, MODEL, split, arms), name)
        if data and split not in selected:
            selected[split] = {r["question_id"]: r for r in select(data, split)}
        check(len(run["rows"]) == 20 * len(arms), name)
        for arm in arms:
            part = [r for r in run["rows"] if r["arm"] == arm]
            check(Counter(r["group"] for r in part) == {k: 4 for k in GROUPS}, name)
            ids = [r["id"] for r in part]
            check(len(set(ids)) == 20, name)
            if data:
                check(ids == list(selected[split]), name)
            for r in part:
                verify(r, receipts, selected[split][r["id"]] if data else None)
            rows[name + arm] = part
    def cases(key):
        return [(r["id"], r["group"], r["sessions"], r["required"]) for r in rows[key]]
    check(cases("pilotA") == cases("pilotB") == cases("candidateA"), "pilot pairs")
    check(cases("controlA") == cases("finalA"), "holdout pairs")
    check(len({r["id"].removesuffix("_abs") for k in ("pilotA", "controlA") for r in rows[k]}) == 40,
          "overlapping cases")
    size = json.loads((directory / "size.json").read_text())
    check([p["id"] for p in size["probes"]] == [r["id"] for r in rows["pilotA"]], "probe IDs")
    for k in ("hits", "grouped", "passages"):
        check(size[k] == sum(p[k] for p in size["probes"]), k)
    check(size["hits"] > 0 and size["passages"] * 100 <= size["grouped"] * 80, "projection")
    return rows


def grounded(row):
    return row["correct"] and row["covered"] is True


def summarize(rows):
    indexes = [r["index"] for r in rows if "index" in r]
    builders = [receipt for i in indexes for receipt in i["receipts"]]
    receipts = builders + [receipt for r in rows for receipt in r["receipts"]]
    calls = [call for r in rows for call in r["calls"]]
    return dict(grounded=sum(map(grounded, rows)), correct=sum(r["correct"] for r in rows),
                covered=sum(r["covered"] is True for r in rows),
                abstain=sum(r["correct"] and r["group"] == "abstention" for r in rows),
                tool_syntax=sum("｜DSML｜" in r.get("answer", "") for r in rows),
                failures=dict(Counter(r["failure"] for r in rows if "failure" in r)),
                calls=len(calls), clipped=sum(c["clipped"] for c in calls), errors=sum(c["error"] for c in calls),
                built=sum(i["committed"] for i in indexes), requests=len(receipts),
                index_tokens=sum(r["input"] + r["output"] for r in builders),
                tokens=sum(r["input"] + r["output"] for r in receipts))


def pairs(before, after):
    """Count gains and losses on the same case. Totals alone can mask regressions."""
    def counts(metric):
        return Counter("gained" if metric(b) else "lost" for a, b in zip(before, after, strict=True)
                       if metric(a) != metric(b))
    return dict(grounded=counts(grounded), correct=counts(lambda r: r["correct"]))


def recommend(before, after):
    def metric(s):
        return s["grounded"], s["correct"]
    return (after["grounded"] > before["grounded"] and after["correct"] >= before["correct"]
            or metric(before) == metric(after) and after["tokens"] * 100 <= before["tokens"] * 95)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path)
    runs = load(parser.parse_args().data)
    summaries = {name: summarize(rows) for name, rows in runs.items()}
    print(json.dumps(dict(runs=summaries, pilot=pairs(runs["pilotA"], runs["candidateA"]),
                          holdout=pairs(runs["controlA"], runs["finalA"]),
                          recommend=recommend(summaries["pilotA"], summaries["candidateA"])), indent=2))
