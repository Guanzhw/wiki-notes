"""Offline acceptance checks. Requires only the repository and Python's standard library."""

import argparse
from collections import Counter
import gzip
from hashlib import sha256
import json
from pathlib import Path
import re
from statistics import median
from tempfile import TemporaryDirectory

from . import (
    column_cost,
    evidence,
    guard_cost,
    guarded_evidence,
    impact,
    incremental,
    local,
    navigation_report,
    prefix_cost,
    rank_cost,
    report,
    retained,
    scan,
    sql_report,
    transcript_cost,
    transcript_search,
    transcript_trial,
)

ROOT = Path(__file__).resolve().parents[2] / "results" / "v06"


def load(folder, name):
    return json.loads((folder / (name + ".json")).read_bytes())


def compressed(folder, name):
    return json.loads(gzip.decompress((folder / (name + ".json.gz")).read_bytes()))


def saving(a, b):
    return round(100 * (1 - b / a), 2)


def gates(folder):
    def get(name):
        return load(folder, name)

    budget = get("budget")
    for x in budget.values():
        assert sum(x["sizes"]) == x["returned"] and x["usable"] == min(2000, x["returned"])
    assert budget["shared"]["facts"] == 8 and budget["shared"]["returned"] == 2000
    assert budget["per_item"]["returned"] < 2000 and budget["sequential"]["facts"] == 1

    first, links = get("links-first"), get("links")
    for source in ("read", "passages"):
        name = source + "-100"
        assert links[source + "-default"]["facts"] == 1 and links[name]["facts"] == 4
        assert (
            links[name]["link_text"] == 400
            and first[name]["linked_json_chars"] >= 2 * links[name]["linked_json_chars"]
        )
    cursor = get("cursors")
    assert len(cursor["before_after"]) == 7
    assert [sum(values) for values in zip(*cursor["before_after"].values(), strict=True)] == cursor["total"]
    assert saving(*cursor["total"]) >= 35 and cursor["linked_json_chars"] <= 2000
    sections = get("sections")
    for k, row in sections.items():
        assert row["total"] == row["read_chars"] + row["edit_chars"]
        assert row["version_delta"] == int(row["ok"]) == int(k != "unscoped")
    assert sections["scoped"]["total"] * 2 < sections["whole"]["total"]

    trace = None
    for name in ("scan-a", "scan-b", "scan-final"):
        raw = compressed(folder, name)
        result = scan.report(raw)
        assert result == get(name) and result["passed"] == (name != "scan-a")
        assert all(len(r[-1]) == 5 for r in raw["trace"])
        ids = Counter(tuple(row[:4]) for row in raw["trace"])
        if trace is None:
            trace = ids
        assert ids == trace

    for label in ("a", "b"):
        rows = get("evidence-" + label)
        assert len(rows["rows"]) == 68 and evidence.summary(rows["rows"]) == rows["summary"]
        assert rows["summary"]["passed"]

    evidence_view = get("open-a")
    cohort = report.read_rows(folder, "dev")
    records = {(r["track"], r["id"], r["arm"]): r for r in cohort}
    assert len(records) == len(evidence_view["rows"]) == 136
    seen = set()
    for row in evidence_view["rows"]:
        key = row["track"], row["id"], row["arm"]
        assert key not in seen
        seen.add(key)
        rec = records[key]
        assert rec["memory"][0]["result"] == row["digest"]
        assert len(rec["required"]) <= row["required"] == rec["required_lines"]
        assert all(row[k] == v for k, v in rec["opening"].items())
    for track, min_complete in (("engineering", 12), ("long", 5)):
        counts = evidence_view["summary"][track]
        for arm in "AB":
            items = [r for r in evidence_view["rows"] if r["track"] == track and r["arm"] == arm]
            assert counts[arm] == dict(
                complete=sum(r["complete"] is True for r in items),
                shown=sum(r["count"] for r in items),
                clipped=sum(r["clipped"] for r in items),
                chars=sum(r["chars"] for r in items),
            )
        assert counts["B"]["complete"] >= min_complete and counts["B"]["complete"] > counts["A"]["complete"]
    assert evidence_view["passed"]
    dev = get("dev")
    assert sum(track["B"]["grounded"] - track["A"]["grounded"] for track in dev.values()) >= 0
    jump = get("jump")
    windows = jump["sequential"]["per_item"]
    assert sum(r[0] for r in windows) == jump["sequential"]["windows"]
    assert len(windows) == jump["jump"]["windows"] == 8 and jump["jump"]["batch_rounds"] == 1
    graph = get("impact")
    assert len(graph["ms"]) == 21 and impact.statistics(graph["ms"]) == graph["median_ms"]
    assert graph["median_ms"]["passed"] and graph["reads"] == dict(separate=760, together=95)
    assert graph["recovered"] == 3
    for item in get("titles").values():
        assert saving(item["full"], item["short"]) == item["reduction_pct"] >= 90
    review = get("changes")
    assert review["changes"]["calls"] == review["recovered_owners"] == 1
    assert sorted(review["classifications"]) == ["added", "missing", "updated", "updated"]
    assert saving(review["full"]["chars"], review["changes"]["chars"]) == review["reduction_pct"] >= 90

    for label in "abc":
        data = get("rank-" + label)
        measured = rank_cost.assess(data)
        assert measured == data["metrics"] and measured["passed"]
        before, after = measured["peak_bytes"]
        if label != "a":
            assert before >= 2 * after and measured["mixed"]["saving_pct"] >= (10 if label == "c" else 0)
    for name, path in get("linked-search").items():
        total = 8 if name == "absolute160" else 16
        assert path["direct"]["facts"] == 0
        assert path["read_after_search"]["facts"] == path["multihop"]["facts"] == total
        assert path["multihop"]["requests"] == 1 and path["after_edit"] == dict(warnings=1, facts=total - 1)
    trials = compressed(folder, "incremental")
    assert incremental.report(trials) == get("incremental") and not get("incremental")["passed"]
    for trial in trials:
        assert Counter(tuple(row[:4]) for row in trial["observed"]) == trace
    scope = get("scope")
    assert scope["verified_hits"] == scope["subset"]["first_hits"] == 16
    assert scope["subset"]["bodies"] == 8 and scope["subset"]["calls"] == 1
    assert len(scope["paired_ns"]) == 30
    a, b = map(median, zip(*scope["paired_ns"], strict=True))
    assert [round(t / 1e6, 4) for t in [a, b]] == scope["median_ms"]
    assert saving(a, b) == scope["time_reduction_pct"] >= 25
    assert saving(scope["single"]["chars"], scope["subset"]["chars"]) == scope["char_reduction_pct"] >= 20
    assert scope["passed"]
    concurrency = get("contention")
    assert concurrency["processes"] == 8 and concurrency["rounds"] == 32
    assert concurrency["snapshots"] == sum(concurrency["reads"].values()) == 224
    assert concurrency["guarded_conflicts"] == concurrency["replayed"] == 224
    assert concurrency["guarded_commits"] == 32 and concurrency["created"] == 64
    assert concurrency["current_files"] == 80

    for candidate in "ab":
        sample = get("retained-" + candidate)
        result = retained.assess(sample["samples"])
        assert result == sample["summary"] and result["passed"] == (candidate == "b")
        if candidate == "b":
            assert result["results"]["linked"]["time_change_pct"] <= -25
    parity = get("window-parity")
    assert parity["items"] > parity["resumed"] > parity["requests"] > 0
    assert parity["links"] and parity["deferred"]
    focus = get("focus-window")
    cases = focus["cases"]
    assert len(cases) == len({(r["language"], r["position"], r["cap"]) for r in cases}) == 60
    for group in ("before", "after"):
        assert sum(row[group]["found"] for row in cases) == focus["matches"][group]
        assert all(row[group]["chars"] <= row["cap"] for row in cases)
    assert focus["matches"]["after"] == 60 > focus["matches"]["before"]
    assert all(row["after"]["neighbor"] for row in cases if row["cap"] == 400)
    columns = get("columns-a")
    assert column_cost.assess(columns["samples"]) == columns["summary"] and columns["summary"]["passed"]
    for candidate in "ab":
        prefix = get("prefix-" + candidate)
        decision = prefix_cost.metrics(prefix["samples"])
        assert prefix["summary"] == decision and decision["passed"] == (candidate == "b")
    guarded_evidence.validate(get("guarded-evidence"))
    guard_cost.validate(get("guard-cost"))
    for tag, module, expected in (
        ("transcript-cost-a", transcript_cost, True),
        ("transcript-search-b", transcript_search, False),
        ("transcript-cost-c", transcript_cost, False),
        ("transcript-search-c", transcript_search, True),
        ("transcript-d", transcript_trial, False),
        ("transcript-e", transcript_trial, True),
    ):
        trial = get(tag)
        decision = module.summary(trial["samples"])
        assert trial["summary"] == decision and decision["passed"] == expected
    print("20 feature gates, including rejected alternatives and incremental-index costs: OK")
    timing(folder)
    timing(folder / "v0.5.18")


def timing(folder):
    timings = compressed(folder, "local")
    costs = local.summarize(timings)
    assert costs == load(folder, "local")
    assert local.table(costs) == (folder / "local.csv").read_text()
    batch = [r for p in timings.values() for r in p["rows"]]
    assert sum(row["pool"]["text"] > row["each"]["text"] for row in batch) == 1
    assert sum(row["pool"]["text"] - row["each"]["text"] for row in batch) == 12
    print(folder.name, "20 local libraries, 480 same-source tasks, 120 paired batch reads: OK")


def digest(value):
    return isinstance(value, str) and bool(re.fullmatch("[a-f0-9]{64}", value))


def check_receipts(rows, seen):
    for row in rows:
        assert digest(row["answer_hash"])
        assert row["memory"][0]["action"] == "OPEN"
        assert all(c["action"] in ("READ", "SEARCH") for c in row["memory"][1:])
        for i, call in enumerate(row["memory"]):
            assert digest(call["argument"]) and digest(call["result"])
            assert 0 <= call["chars"] <= (min(row["cap"] // 2, 3000) if i == 0 else 6000)
            assert call["ms"] >= 0
        if "track" in row:
            assert len(row["memory"]) == len(row["receipts"])
            assert row["cap"] == (12000 if row["track"] in ("held", "long") else 2000)
            assert row["required"] == sorted(set(row["required"]))
            assert set(row["shown"]) <= set(row["required"])
            assert 0 <= row["opening"]["count"] <= len(row["shown"]) <= row["required_lines"]
            if row["required"]:
                assert row["opening"]["complete"] == (row["opening"]["count"] == row["required_lines"])
            else:
                assert row["covered"] is None and row["grounded"] is None
        else:
            assert all(digest(v) for v in row["inputs"] + row["observations"])
        for c in row["receipts"]:
            assert digest(c["request"]) and digest(c["id"]) and c["id"] not in seen
            assert c["ms"] >= 0 and c["api_ms"] >= 0 and c["queued_ms"] >= 0 and c["retries"] >= 0
            assert c["allowance"] >= 0 and c["input"] >= 0 and c["output"] >= 0
            seen.add(c["id"])


def csv(folder, split, rows):
    with TemporaryDirectory() as tmp:
        target = Path(tmp) / "table.csv"
        report.write_rows(target, rows)
        assert target.read_text(encoding="utf8") == (folder / (split + ".csv")).read_text(encoding="utf8")


def timeouts(rows):
    """Recompute the 10 s timeout observations from the public response digests."""

    def expected(ordinal):
        text = (
            f"Query result ({ordinal}/15 queries used, {15 - ordinal} remaining):"
            "\n\nERROR: query exceeded 10s timeout"
        )
        return sha256(text.encode()).hexdigest()

    return {
        (r["key"], i) for r in rows for i, token in enumerate(r["observations"], 1) if expected(i) == token
    }


def audit_sql(data, rows):
    live = timeouts(rows)
    replay = live.copy()
    grades = data["grading"]
    assert grades["grades"] == len(rows) and grades["observations"] == sum(
        len(r["observations"]) for r in rows
    )
    assert data["prompts"] == sum(len(r["receipts"]) for r in rows)
    assert data["memory_actions"] == sum(len(r["memory"]) for r in rows)
    changed = {r["key"] for r in data["observations"]}
    assert changed == set(grades["nonidentical_observations"])
    by_key = {r["key"]: r for r in rows}
    differences = set()
    for event in data["observations"]:
        row = by_key[event["key"]]
        pair = (event["key"], event["query"])
        assert pair not in differences
        differences.add(pair)
        assert (pair in live) == event["live_timeout"]
        assert event["kind"] in ("timeout", "random_order")
        assert (event["kind"] == "timeout") == (event["live_timeout"] != event["replay_timeout"])
        if event["kind"] == "timeout":
            replay.symmetric_difference_update([pair])
        assert 1 <= event["query"] <= len(row["observations"])
        assert event["turn"] < len(row["receipts"])
        assert event["live_ms"] == row["sql_ms"][event["query"] - 1]
    assert grades["live_query_timeouts"] == len(live)
    assert grades["replay_query_timeouts"] == len(replay)
    assert changed == {r["key"] for r in data["residual"]}
    assert len(changed) == len(data["residual"]) == len(grades["nonidentical_observations"])
    for record in data["residual"]:
        key = record["key"]
        events = [v for v in data["observations"] if v["key"] == key]
        assert record["observations"] == [v["query"] for v in events]
        first = min(v["turn"] for v in events)
        turns = record["mismatched_prompts"]
        assert turns == sorted(set(turns))
        assert all(first < n < len(by_key[key]["receipts"]) for n in turns)
    assert data["mismatched_prompts"] == sum(len(r["mismatched_prompts"]) for r in data["residual"])
    prompts = {r["key"] for r in data["residual"] if r["mismatched_prompts"]}
    assert prompts <= changed <= {r["key"] for r in rows}
    for name, keys in (("excluding_prompt_changes", prompts), ("excluding_any_variation", changed)):
        omit = {(r["repetition"], r["id"]) for r in rows if r["key"] in keys}
        assert len(omit) == data[name]["excluded_pairs"]
        for arm in "AB":
            kept = [r for r in rows if r["arm"] == arm and (r["repetition"], r["id"]) not in omit]
            assert sql_report.totals(kept) == data[name][arm]


def answers(folder, names):
    receipts = set()
    count = 0
    for name in names:
        rows = report.read_rows(folder, name)
        check_receipts(rows, receipts)
        count += len(rows)
        if name == "sql":
            assert sql_report.summary(rows) == load(folder, "sql")
            assert sql_report.csv_rows(rows) == (folder / "sql.csv").read_text()
            for label in ("sql-audit", "sql-replay"):
                audit = load(folder, label)
                audit_sql(audit, rows)
                kinds = dict(Counter(r["kind"] for r in audit["observations"]))
                print(label, kinds, "prompts affected", audit["mismatched_prompts"])
        else:
            csv(folder, name, rows)
            if name == "navigation":
                navigation_report.check(folder)
            else:
                assert report.summary(rows, name) == load(folder, name)
        print(f"{name}: {len(rows)} answers, tables, receipts and budgets OK")
    print(f"{count} answers, {len(receipts)} distinct generation receipts. No model requests made.")


def main():
    if not __debug__:
        raise SystemExit("Run Python without -O so checks are enabled")
    parser = argparse.ArgumentParser()
    parser.add_argument("--folder", type=Path, default=ROOT)
    parser.add_argument(
        "--studies",
        nargs="+",
        default=["dev", "sealed", "sql", "navigation"],
        choices=("dev", "sealed", "sql", "navigation"),
    )
    args = parser.parse_args()
    gates(args.folder)
    answers(args.folder, args.studies)


if __name__ == "__main__":
    main()
