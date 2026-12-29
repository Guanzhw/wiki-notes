"""Offline counts for the 0.4 comparisons. No host or model is started."""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from research.v04.study import score, total

RESULTS = ROOT / "results/v04"


def load(key):
    return json.loads((RESULTS / f"r{key}.json").read_text(encoding="utf-8"))


def recovery(arm):
    return json.loads((RESULTS / f"recovery-{arm}.json").read_text(encoding="utf-8"))


def comparison(rows):
    return {arm: score([r for r in rows if r["arm"] == arm]) for arm in "AB"}


def pick(a, b):
    for measure in ("correct", "supported"):
        if a[measure] != b[measure]:
            return "B" if b[measure] > a[measure] else "A"
    return "B" if b["tokens"] * 100 <= a["tokens"] * 95 else "A"


def handoffs(rows):
    return dict(**score(rows),
                strict=sum(r["correct"] and all(r["delivered"]) and not r["over_limit"] for r in rows),
                missing=sum(not all(r["delivered"]) for r in rows),
                over=sum(r["over_limit"] for r in rows),
                writes=sum(r.get("write_ok", False) for r in rows),
                write_tokens=sum(total(r) for r in rows if "write_ok" in r),
                first_read=sum(bool(r["calls"]) and r["calls"][0]["tool"] == "wiki_read" for r in rows),
                linked=sum(any(c["args"].get("linked_chars") for c in r["calls"]) for r in rows))


if __name__ == "__main__":
    combined = []
    for i in range(1, 10):
        rows = load(f"{i:02}")["rows"]
        combined.extend(rows)
        print(i, comparison(rows))
    scores = {}
    for arm in "CABFG":
        rows = load(f"10-{arm}")["rows"]
        combined.extend(rows)
        scores[arm] = handoffs(rows)
        print(arm, scores[arm])
        for start in range(0, 100, 10):
            print(start + 1, start + 10, score(rows[start:start+10]))
        print("checkpoints", {i: total(rows[i-1]) for i in (1, 10, 30, 50, 100)})
        for name, condition in (("wrong", lambda r: not r["correct"]),
                                ("missing", lambda r: not all(r["delivered"])),
                                ("over", lambda r: r["over_limit"])):
            print(name, [r["step"] for r in rows if condition(r)])
    print("original navigation choice", pick(scores["A"], scores["B"]))
    for arm in "AFG":
        rows = recovery(arm)["rows"]
        combined.extend(rows)
        print("recovery", arm, {kind: sum(r["kind"] == kind and r["passed"] for r in rows)
                                for kind in ("confirm", "paths", "signed")},
              "missing", sum(not all(r["delivered"]) for r in rows),
              "over", sum(r["over_limit"] for r in rows),
              "tokens", sum(total(r) for r in rows),
              "tools", sum(len(r["calls"]) for r in rows),
              "errors", sum(c["error"] for r in rows for c in r["calls"]))
    receipts = [receipt for row in combined for receipt in row["receipts"]]
    print("all", len(combined), "deliveries", len(receipts), "receipts",
          {k: sum(r[k] for r in receipts) for k in ("input", "output")},
          "tools", sum(len(r["calls"]) for r in combined),
          "errors", sum(c["error"] for r in combined for c in r["calls"]))
    print("estimated USD", round(sum(r["estimate_usd"] for r in receipts), 9))
