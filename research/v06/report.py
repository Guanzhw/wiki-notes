"""Export only measurements, evidence locations and hashes. Verify them without network access."""

import argparse
import csv
import gzip
import json
from math import ceil, comb
from pathlib import Path
from statistics import median


SIZES = {"dev": {"engineering": 48, "long": 20}, "sealed": {"held": 46, "transfer": 24}}
MODEL = "deepseek-v4.1-flash"


def public(row):
    fields = (
        "key",
        "arm",
        "cap",
        "memory",
        "memory_chars",
        "failure",
        "id",
        "kind",
        "correct",
        "required",
        "required_lines",
        "shown",
        "cited",
        "covered",
        "grounded",
        "answer_hash",
        "track",
        "sequence",
        "opening",
    )
    return redacted(row, fields)


def redacted(row, fields):
    out = {key: row[key] for key in fields}
    out["receipts"] = []
    for receipt in row["receipts"]:
        keep = (
            "id",
            "model",
            "billing",
            "input",
            "output",
            "cached",
            "reasoning",
            "cost",
            "allowance",
            "list_cost",
            "finish",
            "request",
            "ms",
            "api_ms",
            "queued_ms",
        )
        out["receipts"].append({**{k: receipt[k] for k in keep}, "retries": len(receipt["retries"])})
    return out


def usage(r):
    met = r["receipts"]
    observed = r["memory"]
    costs = [c["api_ms"] for c in met]
    assert r["memory_chars"] == sum(item["chars"] for item in observed) <= r["cap"]
    assert 1 <= len(observed) <= 5 and observed[0]["action"] == "OPEN"
    assert observed[0]["chars"] <= min(3000, r["cap"] // 2)
    assert all(x["model"] == MODEL and x["billing"] == "go" and x["cost"] == 0 for x in met)
    return dict(
        failures=int(bool(r["failure"])),
        calls=len(met),
        searches=sum(i["action"] == "SEARCH" for i in observed),
        reads=sum(i["action"] == "READ" for i in observed),
        history_chars=r["memory_chars"],
        input=sum(c["input"] for c in met),
        output=sum(c["output"] for c in met),
        cached=sum(c["cached"] for c in met),
        tokens=sum(c["input"] + c["output"] for c in met),
        retries=sum(c["retries"] for c in met),
        api_ms=round(sum(costs), 3),
        local_ms=round(sum(i["ms"] for i in observed), 3),
        allowance=round(sum(c["allowance"] for c in met), 10),
    )


def counters(r):
    has_evidence = bool(r["required"])
    complete = has_evidence and len(r["shown"]) == r["required_lines"]
    grounded = bool(complete and r["correct"])
    exact = sorted(set(r["cited"])) == r["required"]
    assert not has_evidence or (complete == r["covered"] and grounded == r["grounded"])
    assert (r["kind"] == "abstention") == (not has_evidence)
    assert r["memory"][0]["chars"] == r["opening"]["chars"]
    assert 1 <= len(r["receipts"]) <= 5
    return dict(
        n=1,
        required=int(has_evidence),
        missing=int(not has_evidence),
        correct=int(r["correct"]),
        unseen_correct=int(r["correct"] and has_evidence and not complete),
        abstained_correct=int(not has_evidence and r["correct"]),
        complete=int(complete),
        grounded=int(grounded),
        cited_grounded=int(grounded and exact),
        temporal_grounded=int(grounded and r["kind"] == "temporal-reasoning"),
        opening_complete=int(r["opening"]["complete"] is True),
        needed_lines=r["required_lines"],
        shown=len(r["shown"]),
        **usage(r),
    )


def totals(rows):
    return combine([counters(r) for r in rows])


def combine(cs):
    result = {k: sum(c[k] for c in cs) for k in cs[0]}
    for k in ("api_ms", "local_ms", "allowance"):
        result[k] = round(result[k], 8)
        if k.endswith("ms"):
            times = sorted(c[k] for c in cs)
            result[k + "_p50"] = round(median(times), 3)
            result[k + "_p95"] = times[ceil(0.95 * len(times)) - 1]
    return result


def compare(pairs, stat):
    return sign_counts([counters(b)[stat] - counters(a)[stat] for a, b in pairs])


def sign_counts(deltas):
    wins = losses = 0
    for delta in deltas:
        wins += delta > 0
        losses += delta < 0
    n = wins + losses
    p = min(1, 2 * sum(comb(n, i) for i in range(min(wins, losses) + 1)) / 2**n)
    return dict(wins=wins, losses=losses, ties=len(deltas) - n, paired_sign_p=round(p, 6))


def default_gate(a, b):
    correct = b["correct"] >= a["correct"]
    more = b["grounded"] > a["grounded"]
    tied = b["grounded"] == a["grounded"] and b["correct"] == a["correct"]
    safer = all(b[k] >= a[k] for k in ("abstained_correct", "temporal_grounded"))
    return correct and safer and (more or (tied and 100 * b["tokens"] <= 95 * a["tokens"]))


def summary(rows, split):
    table = {}
    ids = set()
    for row in rows:
        for r in row["receipts"]:
            assert r["id"] not in ids
            ids.add(r["id"])
    assert len(rows) == 2 * sum(SIZES[split].values())
    for group, n in SIZES[split].items():
        a, b = [
            sorted(
                [r for r in rows if r["track"] == group and r["arm"] == arm], key=lambda r: r["sequence"]
            )
            for arm in "AB"
        ]
        assert len(a) == len(b) == n and len({r["id"] for r in a}) == n
        pairs = list(zip(a, b, strict=True))
        for i, (left, right) in enumerate(pairs):
            assert i == left["sequence"] == right["sequence"]
            assert left["memory"][0]["argument"] == right["memory"][0]["argument"]
            assert all(left[k] == right[k] for k in ("id", "kind", "cap", "required", "required_lines"))
        before, after = totals(a), totals(b)
        table[group] = dict(
            A=before,
            B=after,
            pairs={k: compare(pairs, k) for k in ("correct", "grounded", "cited_grounded")},
            token_pct=round((after["tokens"] / before["tokens"] - 1) * 100, 2),
            default_gate=default_gate(before, after),
        )
    return table


def write_rows(path, rows):
    with path.open("w", encoding="utf8", newline="") as f:
        writer = None
        for row in rows:
            brief = {k: row[k] for k in ("track", "sequence", "id", "arm", "kind", "failure")}
            brief.update(counters(row))
            if writer is None:
                writer = csv.DictWriter(f, fieldnames=list(brief), lineterminator="\n")
                writer.writeheader()
            writer.writerow(brief)


def read_rows(folder, split):
    src = folder / f"{split}.jsonl.gz"
    return [json.loads(line) for line in gzip.decompress(src.read_bytes()).splitlines()]


def export(folder, split, source):
    data = [json.loads(f.read_text()) for f in sorted(source.glob("*.json"))]
    rows = [public(r) for r in data if r["track"] in SIZES[split]]
    summary(rows, split)
    raw = "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in rows)
    (folder / f"{split}.jsonl.gz").write_bytes(gzip.compress(raw.encode(), mtime=0))
    write_rows(folder / f"{split}.csv", rows)
    (folder / f"{split}.json").write_text(json.dumps(summary(rows, split), indent=2) + "\n")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("split", choices=("dev", "sealed"))
    ap.add_argument("--source", type=Path, help="Private paired records, for explicit export only")
    ap.add_argument("--folder", type=Path, default=Path("results/v06"))
    args = ap.parse_args()
    if args.source:
        export(args.folder, args.split, args.source)
    output = summary(read_rows(args.folder, args.split), args.split)
    assert output == json.loads((args.folder / f"{args.split}.json").read_text())
    for track, values in output.items():
        print(track, "default quality gate", values["default_gate"])
        for name in "AB":
            print(
                name,
                {
                    k: values[name][k]
                    for k in (
                        "correct",
                        "grounded",
                        "cited_grounded",
                        "abstained_correct",
                        "temporal_grounded",
                        "calls",
                        "tokens",
                        "failures",
                    )
                },
            )
