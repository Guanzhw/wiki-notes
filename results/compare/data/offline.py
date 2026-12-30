"""Recompute every table from the exported numeric evidence. Standard library only. No API."""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import date
import hashlib
import json
from pathlib import Path

if __package__:
    from . import metrics as m
else:
    import metrics as m


def assert_track(rows, *names):
    for name in names:
        for arm in m.ARMS:
            s = m.scenario(rows, name, arm)
            q = [x["id"] for x in s if x["type"] == "answer"]
            if name == "sql":
                assert q == [f"q{i:02d}" for i in range(1, 31)]
            assert len(s) == {"sql": 36, "hand": 60, "tight": 60, "long": 40}[name]


def check_timing(samples):
    real = [s for s in samples if "points" not in s]
    scale = [s for s in samples if "points" in s]
    assert {(s["method"], s["repeat"]) for s in scale} == {
        (a, i) for a in ("notes", "notes-single", "r07", "raw") for i in range(3)
    }
    assert len(real) == 150 and len(scale) == 12
    for r in scale:
        assert [p["n"] for p in r["points"]] == [8, 32, 128, 512]
        assert all(len(p[k]) == 30 for k in ("open", "search", "read") for p in r["points"])
    for r in real:
        assert all(len(r[k]) == 24 for k in ("open", "search", "read"))
        assert r["storage"] > 0 and r["doc_count"] >= 15
    assert len({(r["arm"], r["project"]) for r in real}) == 150


def check_replay(replays):
    assert len(replays) == 175 and sum(r["questions"] for r in replays) == 944
    assert len({(r["project"], r["arm"]) for r in replays}) == 175
    return {
        k: sum(len(v[k]) if type(v[k]) is list else v[k] for v in replays)
        for k in (
            "questions",
            "tool_returns",
            "write_prompts",
            "solve_prompts",
            "solve_mismatch",
            "write_mismatch",
            "different_outputs",
            "different_tools",
            "changed_grade",
        )
    }


def check_sql_runs(physical, manifest):
    for tag, records in physical.items():
        if tag not in ("main", "sensitivity", *manifest["repeat_sets"]):
            continue
        info = manifest["runs"][tag]
        assert info["grades"] == 180 and info["control_feedback"] == 30
        reports = info["request_replay"]
        assert [s["arm"] for s in reports] == list(m.ARMS)
        for s in reports:

            def subset(run, kind):
                return [
                    r for r in run if r["project"] == "sql" and r["arm"] == s["arm"] and r["type"] == kind
                ]

            answers = subset(records, "answer")
            writes = subset(physical["main"] if tag == "sensitivity" else records, "write")
            assert s["questions"] == len(answers) == (30 if s["arm"] == "none" else 25)
            assert s["tool_returns"] == sum(len(r["memory"]) for r in answers)
            assert s["write_prompts"] == sum(len(m.calls(r)) for r in writes)
            assert s["solve_prompts"] == sum(len(m.calls(r)) for r in answers)
            assert set(s["solve_mismatch"]) <= {c["key"] for r in answers for c in m.calls(r)}
            assert set(s["write_mismatch"]) <= {c["key"] for r in writes for c in m.calls(r)}
            assert not s["changed_grade"]


def sql_verification(manifest, physical, proof, *, affected=None):
    """Account for the first pass, the exact follow-up matches, and all remaining gaps."""
    rows = []
    assert set(proof) == {k for k, v in manifest["runs"].items() if "request_replay" in v}
    for name, detail in proof.items():
        trial = manifest["runs"][name]
        reports = trial["request_replay"]
        responses = {
            r["key"]: r for r in physical[name] if r.get("project") == "sql" and r["type"] == "answer"
        }
        assert trial["observations"] == sum(len(r["observations"]) for r in responses.values())
        differences = detail["differences"]
        assert Counter((d["key"], d["query"]) for d in differences) == Counter(
            (d["key"], d["query"]) for d in trial["variation"]
        )
        changed_timeouts = {
            (d["key"], d["query"]) for d in trial["variation"] if d["live_timeout"] != d["replay_timeout"]
        }
        for diff in differences:
            r = responses[diff["key"]]
            assert 0 < diff["query"] <= len(r["observations"])
            assert diff["query"] - 1 <= diff["call_index"] < len(r["receipts"])
            assert diff["kind"] in ("timeout", "random_order", "other")
            assert (diff["kind"] == "timeout") == ((diff["key"], diff["query"]) in changed_timeouts)
        writes = {k for s in reports for k in s["write_mismatch"]}
        dates = {v["key"] for v in detail["date_verified"]}
        assert dates <= writes and len(dates) == len(detail["date_verified"])
        assert all("-mem0-" in k for k in dates)
        assert all(date.fromisoformat(v["day"]).isoformat() == v["day"] for v in detail["date_verified"])
        mismatches = {k for s in reports for k in s["solve_mismatch"]}
        outstanding = set(mismatches)
        for check in detail["retry"]:
            r = responses[check["key"]]
            assert {d["kind"] for d in differences if d["key"] == check["key"]} == {"timeout"}
            assert check["initial"]
            assert check["solve_prompts"] == len(r["receipts"])
            assert sum(check["original_inputs"].values()) == len(r["observations"])
            assert set(check["initial"]) == {k for k in outstanding if k.rsplit("-", 1)[0] == check["key"]}
            if not check["still_different"] and not check["solve_mismatch"]:
                outstanding.difference_update(check["initial"])
        random_keys = {
            k
            for k in outstanding
            if any(
                d["kind"] == "random_order"
                and k.rsplit("-", 1)[0] == d["key"]
                and int(k.rsplit("-", 1)[1]) > d["call_index"]
                for d in differences
            )
        }
        kinds = Counter(d["kind"] for d in differences)
        unresolved = {k.rsplit("-", 1)[0] for k in outstanding}
        if affected is not None:
            affected[name] = unresolved
        rows.append(
            dict(
                experiment=name,
                answers=len(responses),
                original_query_returns=trial["observations"],
                different_returns=len(differences),
                random_order=kinds["random_order"],
                timeout_changed=kinds["timeout"],
                other=kinds["other"],
                changed_grades=sum(len(s["changed_grade"]) for s in reports),
                memory_returns=sum(s["tool_returns"] for s in reports),
                different_memory_cases=sum(len(s["different_tools"]) for s in reports),
                inherited_writes=name == "sensitivity",
                write_prompts=sum(s["write_prompts"] for s in reports),
                first_write_mismatch=len(writes),
                date_verified=len(dates),
                remaining_write_mismatch=len(writes - dates),
                solve_prompts=sum(s["solve_prompts"] for s in reports),
                first_solve_mismatch=len(mismatches),
                later_verified=len(mismatches - outstanding),
                remaining_after_random=len(random_keys),
                remaining_other=len(outstanding - random_keys),
                affected_answers=len(unresolved),
            )
        )
    return rows


def sql_robustness(manifest, physical, affected):
    """Post hoc only. Omit a (run, question) for every method if any one method is flagged."""
    pairs, drops = {}, {"unresolved": set(), "any_variation": set()}
    for tag in ("main", *manifest["repeat_sets"]):
        changed = {d["key"] for d in manifest["runs"][tag]["variation"]}
        for r in physical[tag]:
            if r["project"] != "sql" or r["type"] != "answer" or r["block"] == 1:
                continue
            pair = tag, r["id"]
            group = pairs.setdefault(pair, {})
            assert r["arm"] not in group
            group[r["arm"]] = r
            if r["key"] in changed:
                drops["any_variation"].add(pair)
            if r["key"] in affected[tag]:
                drops["unresolved"].add(pair)
    assert all(set(g) == set(m.ARMS) for g in pairs.values())
    out = []
    for reason, omitted in drops.items():
        for arm in m.ARMS:
            kept = [group[arm] for pair, group in pairs.items() if pair not in omitted]
            out.append(
                dict(
                    exclude=reason,
                    arm=arm,
                    dropped=len(omitted),
                    n=len(kept),
                    correct=sum(r["correct"] for r in kept),
                    queries=sum(r["queries"] for r in kept),
                    regret=sum(r["regret"] for r in kept),
                )
            )
    return out


def assemble(directory):
    manifest = json.loads((directory / "audit.json").read_text())
    read = lambda key: m.read_data(directory / (key + ".jsonl.gz"))
    main = read("main")
    m.check(main)
    assert_track(main, *m.TRACKS)
    tables = m.table_set(main)
    tables["reuse"] = m.reuse_table(tables["summary"])
    tables["units"] = m.unit_table(main, read("units"))
    replays = read("replay")
    checked = check_replay(replays)
    differences = sorted(c for r in replays if r["project"] == "sql" for c in r["solve_mismatch"])
    supplementary = manifest["sql_input_check"]
    assert sorted(c for r in supplementary for c in r["initial"]) == differences
    original = {r["key"]: r for r in main if r["type"] == "answer" and r["project"] == "sql"}
    for row in supplementary:
        record = original[row["key"]]
        assert row["solve_prompts"] == len(record["receipts"])
        assert set(row["initial"]) <= {c["key"] for c in record["receipts"]}
        assert sum(row["original_inputs"].values()) == len(record["observations"])
    checked["sql_followup_mismatches"] = sum(len(r["solve_mismatch"]) for r in supplementary)
    tables["discovery"] = m.evidence_table(main, replays)
    tables["links"] = m.link_table(main, read("links"))
    assert checked["write_prompts"] + checked["solve_prompts"] == m.usage(main)["calls"]
    assert checked["tool_returns"] == sum(len(r.get("memory", [])) for r in main)
    timing = read("timing")
    check_timing(timing)
    tables["local"] = m.timed_table(timing)
    tables["literal"] = m.literal_table(read("literal"))
    tables["compact"] = m.literal_table(read("compact"))
    traces = read("trace")
    assert len(traces) == (5 + 12 + 20) * 2
    seen_queries = Counter(
        (r["key"], x["argument"])
        for r in main
        if r["arm"] in ("notes", "index")
        for x in r.get("memory", [])
        if x["action"] == "SEARCH" and not x["error"]
    )
    replayed = Counter((q["key"], q["argument"]) for row in traces for q in row["queries"])
    assert seen_queries == replayed
    tables["trace"] = m.trace_table(traces)
    physical = {"main": main}
    assert manifest["index_cutoffs"] == m.index_limit_count(main)
    if manifest["index_cap"]:
        extra = read("index-cap")
        m.check(extra, full=False)
        tables["index-cap"] = m.index_cap_table(main, extra, read("index-cap-replay"))
        tables["units"].extend(m.unit_table(extra, read("index-units"), diagnostic=True))
        tables["links"].extend(m.link_table(extra, read("index-links"), diagnostic=True))
        physical["index-cap"] = extra
    series = [main]
    for tag in manifest["repeat_sets"]:
        cases = read(tag)
        m.check(cases, full=False)
        assert len(cases) == 216
        assert_track(cases, "sql")
        physical[tag] = cases
        series.append(cases)
    tables["repetitions"] = m.repeated_sql(series)
    tables["sql-totals"] = m.sql_totals(series)
    tables["sql-stability"] = m.sql_stability(series)
    tables["sql-budgets"] = m.sql_budgets(series)
    tables["go-budgets"] = m.allowance_budgets(series)
    tables["sql-index"] = m.sql_index(series)
    if manifest["higher_limit"]:
        high = read("sensitivity")
        m.check(high, full=False)
        assert_track(high, "sql")
        assert all(r.get("inherited") == True for r in high if r["type"] == "write")
        baseline = {r["key"]: r for r in main if m.track(r) == "sql"}
        assert all(
            {k: v for k, v in r.items() if k != "inherited"} == baseline[r["key"]]
            for r in high
            if r["type"] == "write"
        )
        physical["sensitivity"] = [r for r in high if r["type"] == "answer"]
        rows = []
        for arm in m.ARMS:
            s = m.scenario(high, "sql", arm)
            q = [r for r in s if r["type"] == "answer"]
            rows.append(
                dict(
                    arm=arm,
                    opening_changes=sum(not r["opening_matched"] for r in q),
                    correct_gain=sum(r["correct"] - baseline[r["key"]]["correct"] for r in q),
                    newly_correct=sum(r["correct"] and not baseline[r["key"]]["correct"] for r in q),
                    newly_wrong=sum(not r["correct"] and baseline[r["key"]]["correct"] for r in q),
                    prior_cutoffs=sum(baseline[r["key"]]["failure"] == "incomplete" for r in q),
                    answer_cutoffs=sum(r["failure"] == "incomplete" for r in q),
                    **m.summary(s),
                )
            )
        tables["sensitivity"] = rows
    for tag, limit in (("trajectory", 4096), ("trajectory-high", 16384)):
        if not manifest[tag]:
            continue
        extra = read(tag)
        assert len(extra) == len(m.ARMS)
        assert {r["arm"] for r in extra} == set(m.ARMS)
        tables[tag] = m.trajectory_table(extra, limit)
        tables["deliveries"].extend(
            dict(arm=r["arm"], limit=limit, **row) for r in extra for row in r["grades"]
        )
        physical[tag] = [dict(type="answer", receipts=s["receipts"]) for r in extra for s in r["stages"]]
    check_sql_runs(physical, manifest)
    affected = {}
    tables["sql-verification"] = sql_verification(
        manifest, physical, json.loads((directory / "sql-postcheck.json").read_text()), affected=affected
    )
    tables["sql-robustness"] = sql_robustness(manifest, physical, affected)
    tables["physical"] = [dict(experiment=tag, **m.usage(rows)) for tag, rows in physical.items()]
    all_rows = [row for rows in physical.values() for row in rows]
    receipts = [c for row in all_rows for c in m.calls(row)]
    assert len(receipts) == len({c["id"] for c in receipts})
    assert all(
        c["model"] == "deepseek-v4.1-flash" and c["billing"] == "go" and c["cost"] == 0 for c in receipts
    )
    total = m.usage(all_rows)
    assert manifest["physical"] == total
    tables["physical"].append(dict(experiment="measured_total", **total))
    tables["physical"].append(dict(experiment="calibration", **manifest["calibration"]))
    assert "OPENCODE_API_KEY" not in json.dumps(physical, ensure_ascii=False)
    return tables, checked


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check_files(directory):
    with (directory / "SHA256SUMS").open() as f:
        for line in f:
            expected, name = line.strip().split("  ", 1)
            p = directory / name
            if name != p.name or checksum(p) != expected:
                raise ValueError(f"Digest mismatch for {name}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", nargs="?", type=Path, default=Path(__file__).resolve().parent)
    args = parser.parse_args()
    if not __debug__:
        raise RuntimeError("Run without optimization so all checks execute")
    check_files(args.directory)
    tables, replay = assemble(args.directory)
    for name, rows in tables.items():
        compare = args.directory / (name + ".csv")
        if compare.read_text() != m.csv_text(rows):
            raise ValueError("Recomputed data differs for " + name)
    print("PASS", len(tables), "tables", replay)
    print(json.dumps(tables["physical"][-2], sort_keys=True))


if __name__ == "__main__":
    main()
