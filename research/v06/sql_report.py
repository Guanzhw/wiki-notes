"""Offline paired SQL report. Publish hashes and measured counters, never SQL or conversation text."""

import argparse
from collections import Counter
import csv
import gzip
import io
import json
from pathlib import Path

from .report import combine, read_rows, redacted, sign_counts, usage


def public(row):
    return redacted(
        row,
        (
            "key",
            "id",
            "kind",
            "repetition",
            "arm",
            "position",
            "cap",
            "memory",
            "memory_chars",
            "failure",
            "correct",
            "regret",
            "queries",
            "reward",
            "sql_ms",
            "cutoff",
            "inputs",
            "observations",
            "answer_hash",
        ),
    )


def stats(r):
    assert r["cap"] == 12000 and 1 <= len(r["receipts"]) <= 20
    denied = int(r["failure"] == "budget")
    assert (r["queries"] == 16) if denied else (0 <= r["queries"] <= 15)
    assert r["regret"] == (r["queries"] if r["correct"] else 15)
    assert r["reward"] == round(1 - r["regret"] / 15, 4)
    assert len(r["observations"]) == r["queries"] - denied
    assert len(r["sql_ms"]) == r["queries"]
    return dict(
        n=1,
        correct=int(r["correct"]),
        regret=int(r["regret"]),
        queries=len(r["observations"]),
        attempts=r["queries"],
        sql_ms=round(sum(r["sql_ms"]), 3),
        **usage(r),
    )


def totals(rows):
    counts = combine([stats(r) for r in rows])
    counts["sql_ms"] = round(counts["sql_ms"], 3)
    counts["reasons"] = dict(Counter(r["failure"] for r in rows if r["failure"]))
    return counts


def summary(rows):
    assert len(rows) == 250
    receipts = [c["id"] for r in rows for c in r["receipts"]]
    assert len(receipts) == len(set(receipts))
    by_key = {r["key"]: r for r in rows}
    deltas = Counter()
    rounds, questions = [], {}
    for rep in range(1, 6):
        seen = []
        for number in range(6, 31):
            q = f"q{number:02d}"
            left, right = (by_key[f"sql-{rep}-{q}-{arm}"] for arm in "AB")
            upto = (number - 1) // 5 * 5
            assert left["inputs"] == right["inputs"] and len(left["inputs"]) == upto
            assert left["inputs"][: len(seen)] == seen
            seen = left["inputs"]
            assert left["kind"] == right["kind"]
            for arm, r in zip("AB", (left, right), strict=True):
                assert r["repetition"] == rep and r["id"] == q and r["cutoff"] == upto
                assert r["arm"] == arm and r["position"] == ((rep + number + (arm == "A")) % 2)
                assert r["memory"][0]["argument"] == questions.setdefault(q, r["memory"][0]["argument"])
            deltas[q] += int(left["regret"] - right["regret"])
        assert len(set(seen)) == 25
        rounds.append(
            {arm: totals([r for r in rows if r["arm"] == arm and r["repetition"] == rep]) for arm in "AB"}
        )
    a, b = [totals([r for r in rows if r["arm"] == arm]) for arm in "AB"]
    wins = sum(r["A"]["regret"] > r["B"]["regret"] for r in rounds)
    assert len(deltas) == 25 and sum(deltas.values()) == a["regret"] - b["regret"]
    passed = (
        10 * b["regret"] <= 9 * a["regret"]
        and b["correct"] >= a["correct"]
        and b["tokens"] <= a["tokens"]
        and wins >= 4
    )
    return dict(
        A=a,
        B=b,
        rounds=rounds,
        lower_regret_rounds=wins,
        regret_saved_by_question=deltas,
        sign_test=sign_counts(list(deltas.values())),
        recommend=passed,
    )


def csv_rows(rows):
    text = io.StringIO()
    writer = None
    for r in rows:
        brief = {k: r[k] for k in ("repetition", "id", "kind", "cutoff", "arm", "position", "failure")}
        brief.update(stats(r))
        if writer is None:
            writer = csv.DictWriter(text, fieldnames=list(brief), lineterminator="\n")
            writer.writeheader()
        writer.writerow(brief)
    return text.getvalue()


def export(folder, source):
    rows = [public(json.loads(f.read_text())) for f in sorted(source.glob("*.json"))]
    data = summary(rows)
    raw = "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in rows)
    (folder / "sql.jsonl.gz").write_bytes(gzip.compress(raw.encode(), mtime=0))
    (folder / "sql.csv").write_text(csv_rows(rows))
    (folder / "sql.json").write_text(json.dumps(data, indent=2) + "\n")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", type=Path, help="Private paired records, for explicit export only")
    ap.add_argument("--folder", type=Path, default=Path("results/v06"))
    args = ap.parse_args()
    if args.source:
        export(args.folder, args.source)
    rows = read_rows(args.folder, "sql")
    result = summary(rows)
    assert result == json.loads((args.folder / "sql.json").read_text())
    assert (args.folder / "sql.csv").read_text() == csv_rows(rows)
    print("SQL recommendation gate", result["recommend"], result["sign_test"])
    for name in "AB":
        print(
            name,
            {k: result[name][k] for k in ("correct", "regret", "queries", "tokens", "calls", "failures")},
        )
