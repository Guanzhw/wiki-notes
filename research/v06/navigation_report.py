"""Recompute the contrasts for four verification strategies from redacted receipts."""

import argparse
from collections import Counter
import gzip
import json
from pathlib import Path

from .report import MODEL, combine, compare, counters, public, read_rows, write_rows

METHODS = "ABCD"
ORDERS = ("ABDC", "BCAD", "CDBA", "DACB")
SUPPORT = ("complete", "grounded", "cited_grounded")


def relative(a, b, name):
    return round(100 * (b[name] / a[name] - 1), 2)


def measure(row):
    needed = set(row["required"])
    selected = row["opening"]["selected"]
    assert len(selected) == len(set(selected)) <= 3
    if row["arm"] in "AB":
        assert not selected
    return dict(
        **counters(row),
        supplied=len(selected),
        relevant=len(set(selected) & needed),
        opening_shown=row["opening"]["count"],
        opening_chars=row["opening"]["chars"],
        selected_all=int(bool(needed) and needed.issubset(selected)),
    )


def summarize(rows, historical):
    assert len(rows) == 192 and len(historical) == 12
    assert sum(r["valid"] for r in historical) == 11
    assert all(r["billing"] == "go" and r["model"] == MODEL and r["cost"] == 0 for r in historical)
    ids = [c["id"] for row in rows for c in row["receipts"]] + [r["id"] for r in historical]
    assert len(ids) == len(set(ids))
    table = {
        arm: sorted((r for r in rows if r["arm"] == arm), key=lambda r: r["sequence"]) for arm in METHODS
    }
    by_arm = {k: combine([measure(r) for r in side]) for k, side in table.items()}
    assert all(v["required"] == 40 and v["missing"] == 8 and v["n"] == 48 for v in by_arm.values())
    orders = Counter()
    for seq, items in enumerate(zip(*table.values(), strict=True)):
        for k in ("sequence", "id", "kind", "cap", "required_lines", "required"):
            assert all(r[k] == items[0][k] for r in items)
        assert items[0]["sequence"] == seq and items[0]["cap"] == 2000
        assert len({r["memory"][0]["argument"] for r in items}) == 1
        assert len({r["opening"]["nav_hash"] for r in items[1:]}) == 1
        assert items[1]["opening"]["chars"] <= 500
        assert sorted(r["position"] for r in items) == [0, 1, 2, 3]
        order = "".join(r["arm"] for r in sorted(items, key=lambda r: r["position"]))
        orders[order] += 1
        assert order == ORDERS[(seq // 12 + seq % 4) % 4]
    assert orders == Counter({o: 12 for o in ORDERS})
    assert len({r["id"] for r in table["A"]}) == 48
    analyses = {}
    for pair in ("BC", "DC", "AC", "BD"):
        x, y = pair
        pairs = list(zip(table[x], table[y], strict=True))
        answerable = [(a, b) for a, b in pairs if a["required"]]
        same = [(a, b) for a, b in pairs if a["memory"][0]["result"] == b["memory"][0]["result"]]
        a, b = by_arm[x], by_arm[y]
        analyses[pair] = dict(
            correct=compare(pairs, "correct"),
            **{stat: compare(answerable, stat) for stat in SUPPORT},
            abstention=compare([(p, q) for p, q in pairs if not p["required"]], "abstained_correct"),
            identical_entry=dict(n=len(same), correct=compare(same, "correct")),
            tokens_pct=relative(a, b, "tokens"),
            allowance_pct=relative(a, b, "allowance"),
        )
    by_project = [
        {
            arm: {
                k: sum(counters(r)[k] for r in side[i : i + 12])
                for k in ("correct", "grounded", "cited_grounded", "tokens")
            }
            for arm, side in table.items()
        }
        for i in range(0, 48, 12)
    ]
    b, c, d = [by_arm[k] for k in "BCD"]
    overlap = [
        len(set(x["opening"]["selected"]) & set(y["opening"]["selected"]))
        for x, y in zip(table["C"], table["D"], strict=True)
    ]

    def at_least(arm):
        return all(c[stat] >= arm[stat] for stat in ("correct", "abstained_correct"))

    prefer_links = (
        at_least(b)
        and c["cited_grounded"] >= b["cited_grounded"] + 4
        and c["tokens"] * 10 <= b["tokens"] * 11
    )
    beats_search = prefer_links and at_least(d) and c["cited_grounded"] > d["cited_grounded"]
    return dict(
        methods=by_arm,
        comparisons=analyses,
        by_project=by_project,
        common_sources=[overlap.count(i) for i in range(4)],
        prefer_links=prefer_links,
        prefer_links_to_search=beats_search,
        common_maintenance=dict(
            calls=12,
            accepted=11,
            tokens=sum(r["input"] + r["output"] for r in historical),
            allowance=round(sum(r["allowance"] for r in historical), 10),
        ),
    )


def export(root, source):
    rows = []
    for path in sorted((source / "records").glob("*.json")):
        raw = json.loads(path.read_bytes())
        rows.append(dict(**public(raw), position=raw["position"]))
    historical = json.loads((source / "maintenance.json").read_bytes())
    out = summarize(rows, historical)
    payload = "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in rows).encode()
    (root / "navigation.jsonl.gz").write_bytes(gzip.compress(payload, mtime=0))
    write_rows(root / "navigation.csv", rows)
    for name, data in (("navigation", out), ("navigation-maintenance", historical)):
        (root / (name + ".json")).write_text(json.dumps(data, indent=2) + "\n")


def check(root):
    rows = read_rows(root, "navigation")
    historical = json.loads((root / "navigation-maintenance.json").read_bytes())
    out = summarize(rows, historical)
    assert out == json.loads((root / "navigation.json").read_bytes())
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path)
    parser.add_argument("--folder", type=Path, default=Path("results/v06"))
    args = parser.parse_args()
    if args.source:
        export(args.folder, args.source)
    summary = check(args.folder)
    for name, arm in summary["methods"].items():
        print(
            name,
            {
                k: arm[k]
                for k in (
                    "correct",
                    "opening_complete",
                    "complete",
                    "grounded",
                    "cited_grounded",
                    "tokens",
                    "failures",
                )
            },
        )
    print("Link gates", summary["prefer_links"], summary["prefer_links_to_search"])
