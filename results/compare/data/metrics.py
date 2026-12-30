"""Offline, standard-library aggregation of anonymized, per-response evidence."""

from collections import defaultdict
import csv
from decimal import Decimal
import gzip
import json
import math
import random
import statistics

ARMS = ("none", "raw", "cookbook", "mem0", "r07", "notes", "index")
TRACKS = ("sql", "hand", "tight", "long")
BUDGETS = [m * 10**e for e in range(4, 8) for m in (1, 2, 5)] + [100_000_000]


def read_data(file):
    with gzip.open(file, "rt", encoding="utf-8") as stream:
        return [json.loads(line) for line in stream]


def csv_text(rows):
    import io

    f = io.StringIO()
    out = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
    out.writeheader()
    out.writerows(rows)
    return f.getvalue()


def pct(xs, q):
    seq = sorted(xs)
    if not seq:
        return 0
    return round(statistics.median(seq) if q == 0.5 else seq[math.ceil(q * len(seq)) - 1], 4)


def calls(r):
    return r["receipts"] if r["type"] == "answer" else [x for e in r["events"] for x in e["receipts"]]


def tokens(rs):
    return sum(c["input"] + c["output"] for r in rs for c in calls(r))


def usage(rs):
    cs = [c for r in rs for c in calls(r)]
    return dict(
        calls=len(cs),
        tokens=tokens(rs),
        input=sum(c["input"] for c in cs),
        output=sum(c["output"] for c in cs),
        cached=sum(c["cached"] for c in cs),
        reasoning=sum(c["reasoning"] for c in cs),
        list_usd=round(math.fsum(c["list_cost"] for c in cs), 10),
        plan_usd=round(math.fsum(c["allowance"] for c in cs), 10),
        billed_usd=round(math.fsum(c["cost"] for c in cs), 10),
        incomplete=sum(c["finish"] != "stop" for c in cs),
        token_detail_anomalies=sum(c["reasoning"] > c["output"] or c["cached"] > c["input"] for c in cs),
        http_errors=sum(len(c["retries"]) for c in cs),
    )


def service(r):
    return round(
        math.fsum(c["ms"] for c in calls(r))
        + math.fsum(c["ms"] for c in r["memory"])
        + math.fsum(r.get("sql_ms", [])),
        3,
    )


def track(r):
    return {"s": "sql", "h": "hand", "l": "long"}[r["project"][0]]


def scenario(records, name, arm):
    """Replicate costs of common cold starts and shared artifacts only when pricing an arm alone."""
    steps = []
    group = "hand" if name == "tight" else name
    for r in records:
        if track(r) != group:
            continue
        target = "none" if name == "sql" and r["block"] == 1 else arm
        if target != r["arm"]:
            continue
        if r["type"] == "answer" and r["cap"] != (2000 if name == "tight" and arm != "none" else 12000):
            continue
        steps.append(r)
    return sorted(steps, key=lambda r: (r["project"], r["block"], r.get("id", "")))


def check(records, full=True):
    assert len({r["key"] for r in records}) == len(records)
    keys, ids = set(), set()
    hashes, inputs = {}, {}
    tasks = defaultdict(set)
    for r in records:
        a = r["arm"]
        assert a in ARMS
        for c in calls(r):
            assert c["key"] not in keys and c["id"] not in ids, c["key"]
            keys.add(c["key"])
            ids.add(c["id"])
            assert c["model"] == "deepseek-v4.1-flash" and c["billing"] == "go" and c["cost"] == 0
            assert min(c["input"], c["output"], c["cached"], c["reasoning"]) >= 0
            assert c["api_ms"] >= 0 and c["allowance"] >= 0 and c["list_cost"] >= 0
        if r["type"] == "write":
            b = (r["project"], r["block"])
            if a == "none":
                assert not r["events"] and not r["inputs"] and r["stored_bytes"] == 0
                continue
            assert inputs.setdefault(b, r["inputs"]) == r["inputs"]
            assert len(set(r["inputs"])) == len(r["inputs"])
            if track(r) != "long":
                assert len(r["inputs"]) == 5
            labels = [e["label"] for e in r["events"]]
            assert labels[0] == "archive"
            expected = (len(r["inputs"]) if a in ("mem0", "cookbook") else 0) + int(
                a in ("index", "cookbook")
            )
            assert len(calls(r)) == expected
            assert (labels[-1] == "organize") == (a in ("cookbook", "index"))
            if a in ("mem0", "cookbook"):
                assert len(labels) == 1 + expected
            continue
        assert r["type"] == "answer" and len(r["receipts"]) >= 1
        assert r["memory_chars"] == sum(x["chars"] for x in r["memory"]) <= r["cap"]
        assert len(r["memory"]) <= 5 and (not r["memory"]) == (a == "none")
        assert r["correct"] in (True, False)
        t = track(r)
        f = (r["project"], r["block"], r["id"])
        setting = (t, a, r["cap"])
        assert f not in tasks[setting]
        tasks[setting].add(f)
        if r["failure"]:
            assert not r["correct"]
        if t == "sql":
            assert len(r["sql_ms"]) == r["queries"] <= 16
            assert r["regret"] == (r["queries"] if r["correct"] else 15)
            assert r["reward"] == round(1 - r["regret"] / 15, 4)
            assert r["block"] == (int(r["id"][1:]) - 1) // 5 + 1
            assert len(r["observations"]) == min(r["queries"], 15)
        else:
            assert hashes.setdefault(f, [r["kind"], r["required"], r["required_lines"]]) == [
                r["kind"],
                r["required"],
                r["required_lines"],
            ]
            assert r["exact_cites"] == (r["cited"] == r["required"])
            if r["required"]:
                assert r["covered"] == (len(r["shown"]) == r["required_lines"])
                assert r["grounded"] == (r["correct"] and r["covered"])
                assert r["cited_right"] == (r["correct"] and r["exact_cites"])
            else:
                assert r["kind"] == "abstention" and r["covered"] is None and r["grounded"] is None
    if not full:
        return
    assert sum(len(v) for v in tasks.values()) == 944
    assert len(records) == 944 + 36 + 84 + 140
    assert sum(len(v) for (k, b), v in inputs.items() if k.startswith("l")) == 944
    for name, n in zip(TRACKS, (30, 48, 48, 20), strict=True):
        control = None
        for a in ARMS:
            rows = scenario(records, name, a)
            units = [(r["project"], r["block"], r["id"]) for r in rows if r["type"] == "answer"]
            assert len(units) == n and (control is None or control == units)
            control = units
            assert (
                len([r for r in rows if r["type"] == "write"])
                == dict(sql=6, hand=12, tight=12, long=20)[name]
            )


def quality(items):
    req = [r for r in items if r.get("required")]
    absent = [r for r in items if r["kind"] == "abstention"]
    return dict(
        n=len(items),
        correct=sum(r["correct"] for r in items),
        eligible=len(req),
        eligible_correct=sum(r["correct"] for r in req),
        covered=sum(r["covered"] for r in req),
        grounded=sum(r["grounded"] for r in req),
        cited_correct=sum(r["cited_right"] for r in req),
        strict=sum(r["grounded"] and r["exact_cites"] for r in req),
        absent=len(absent),
        refused=sum(r["correct"] for r in absent),
        queries=sum(r.get("queries", 0) for r in items),
        regret=sum(r.get("regret", 0) for r in items),
        reward=round(statistics.mean(r.get("reward", 0) for r in items), 5) if items else 0,
        failed=sum(bool(r["failure"]) for r in items),
    )


def summary(steps):
    answers = [r for r in steps if r["type"] == "answer"]
    writes = [r for r in steps if r["type"] == "write"]
    c = [x for r in steps for x in calls(r)]
    e = [x for r in writes for x in r["events"]]
    tool = [x for r in answers for x in r["memory"]]
    storage = {}
    for r in writes:
        storage[r["project"]] = r["stored_bytes"]
    v = [r["vectors"] for r in answers + e]
    out = quality(answers)
    active = [service(r) for r in answers]
    api = [x["api_ms"] for x in c]
    wall = [r["ms"] for r in answers]
    local = [math.fsum(z["ms"] for z in r["memory"]) for r in answers]
    n = out["correct"]
    return dict(
        **out,
        **usage(steps),
        write_tokens=tokens(writes),
        answer_tokens=tokens(answers),
        write_calls=sum(len(calls(r)) for r in writes),
        write_usd=usage(writes)["list_usd"],
        write_plan_usd=usage(writes)["plan_usd"],
        tokens_per_right=round(tokens(steps) / n, 1) if n else "",
        source_bytes=sum(r["bytes_in"] for r in writes),
        final_bytes=sum(storage.values()),
        stores=len(storage),
        prepare_ms=round(math.fsum(r["init_ms"] for r in writes), 3),
        write_wall_ms=round(math.fsum(r["elapsed"] for r in writes), 3),
        write_api_ms=round(math.fsum(t["api_ms"] for r in writes for t in calls(r)), 3),
        write_generations=sum(x["label"] != "archive" for x in e),
        write_invalid=sum(bool(x["result"] and not x["result"]["valid"]) for x in e),
        write_refused=sum((x["result"] or {}).get("refused", 0) for x in e),
        answer_service_ms=round(math.fsum(active), 3),
        answer_p50_ms=pct(active, 0.5),
        answer_p95_ms=pct(active, 0.95),
        queue_incl_p50_ms=pct(wall, 0.5),
        queue_incl_p95_ms=pct(wall, 0.95),
        api_p50_ms=pct(api, 0.5),
        api_p95_ms=pct(api, 0.95),
        local_p50_ms=pct(local, 0.5),
        local_p95_ms=pct(local, 0.95),
        local_sql_ms=round(math.fsum(t for r in answers for t in r.get("sql_ms", [])), 3),
        memory_calls=sum(x["action"] != "OPEN" for x in tool),
        memory_chars=sum(r["memory_chars"] for r in answers),
        clipped=sum(x["clipped"] for x in tool),
        tool_errors=sum(x["error"] for x in tool),
        embeddings=sum(x.get("embeddings", 0) for x in v),
        embedding_ms=round(math.fsum(x.get("embedding_ms", 0) for x in v), 3),
    )


def prefixes(steps):
    used, correct, grounded, finished, prices = 0, 0, 0, 0, 0.0
    result = []
    for row in steps:
        used += tokens([row])
        prices += math.fsum(c["list_cost"] for c in calls(row))
        if row["type"] == "answer":
            finished += 1
            correct += int(row["correct"])
            grounded += int(bool(row.get("grounded")))
        result.append(
            dict(spent=used, done=finished, correct=correct, grounded=grounded, list_usd=round(prices, 9))
        )
    return result


def budgets(steps):
    rows = prefixes(steps)
    for cap in BUDGETS:
        best = next((r for r in reversed(rows) if r["spent"] <= cap), None)
        yield dict(budget=cap, **(best or dict(spent=0, done=0, correct=0, grounded=0, list_usd=0)))


def allowance_curve(steps):
    """Use the actual decimal allowance per receipt. A partially paid step earns no credit."""
    points = []
    cost, used, finished, correct, grounded = Decimal(0), 0, 0, 0, 0
    for row in steps:
        cost += sum(Decimal(str(c["allowance"])) for c in calls(row))
        used += tokens([row])
        if row["type"] == "answer":
            finished += 1
            correct += int(row["correct"])
            grounded += int(bool(row.get("grounded")))
        points.append((cost, used, finished, correct, grounded))
    for cap in (m * 10**e for e in range(4) for m in (1, 2, 5)):
        yield cap, next((v for v in reversed(points) if v[0] * 1000 <= cap), (Decimal(0), 0, 0, 0, 0))


def allowance_budgets(runs):
    """A fresh plan allowance in every SQL repetition, charging the full cold block each time."""
    out = []
    for name in (*TRACKS, "sql-pooled"):
        track_name, trials = ("sql", runs) if name == "sql-pooled" else (name, runs[:1])
        for arm in ARMS:
            streams = [scenario(t, track_name, arm) for t in trials]
            n = sum(r["type"] == "answer" for stream in streams for r in stream)
            for group in zip(*(allowance_curve(s) for s in streams), strict=True):
                (limit,) = {g[0] for g in group}
                paid, used, done, correct, grounded = [
                    sum(x) for x in zip(*(g[1] for g in group), strict=True)
                ]
                out.append(
                    dict(
                        track=name,
                        arm=arm,
                        runs=len(streams),
                        n=n,
                        cap_milliusd=limit,
                        plan_usd=float(paid),
                        tokens=used,
                        done=done,
                        correct=correct,
                        grounded=grounded,
                    )
                )
    return out


def targets(steps):
    rows = prefixes(steps)
    for score in ("correct", "grounded"):
        n = len([r for r in steps if r["type"] == "answer" and (score == "correct" or r.get("required"))])
        if not n:
            continue
        for pct_target in (50, 80):
            target = math.ceil(n * pct_target / 100)
            first = next((r for r in rows if r[score] >= target), None)
            yield dict(
                measure=score,
                percent=pct_target,
                target=target,
                **{k: first[k] if first else "" for k in ("spent", "done", "list_usd")},
            )


def paired(name, notes, other, field="correct"):
    def keep(r):
        return (
            r["type"] == "answer"
            and (name != "sql" or r["block"] > 1)
            and (field != "grounded" or r["required"])
        )

    left, right = [r for r in notes if keep(r)], [r for r in other if keep(r)]
    assert [r["id"] for r in left] == [r["id"] for r in right]
    groups = defaultdict(list)
    delta = []
    for a, b in zip(left, right, strict=True):
        d = a[field] - b[field]
        if field == "regret":
            d = -d
        k = a["kind"] if name == "long" else a["block"] if name == "sql" else a["project"]
        groups[k].append(d)
        delta.append(d)
    if name == "long":
        rng = random.Random(20261229)
        samples = [
            sum(sum(rng.choices(values, k=len(values))) for values in groups.values()) / len(delta)
            for _ in range(10000)
        ]
        lo, hi = pct(samples, 0.025), pct(samples, 0.975)
    else:
        samples = [(sum(delta) - sum(v)) / (len(delta) - len(v)) for v in groups.values()]
        lo, hi = min(samples), max(samples)
    return dict(
        measure=field,
        pairs=len(delta),
        notes_win=sum(v > 0 for v in delta),
        tie=delta.count(0),
        other_win=sum(v < 0 for v in delta),
        mean_gain=round(statistics.mean(delta), 6),
        lo=round(lo, 6),
        hi=round(hi, 6),
        diagnostic="stratified_bootstrap" if name == "long" else "leave_one_cluster_out",
    )


def table_set(records, tracks=TRACKS):
    out = defaultdict(list)
    for name in tracks:
        baseline = scenario(records, name, "notes")
        for arm in ARMS:
            steps = scenario(records, name, arm)
            args = dict(track=name, arm=arm)
            out["summary"].append(dict(**args, **summary(steps)))
            out["budgets"].extend(dict(**args, **r) for r in budgets(steps))
            out["targets"].extend(dict(**args, **r) for r in targets(steps))
            if arm != "notes":
                for field in ("correct", "regret" if name == "sql" else "grounded"):
                    out["pairs"].append(dict(**args, **paired(name, baseline, steps, field)))
            groups = defaultdict(list)
            for r, prefix in zip(steps, prefixes(steps), strict=True):
                if r["type"] == "answer":
                    groups[r["kind"]].append(r)
                    out["answers"].append(
                        dict(
                            **args,
                            project=r["project"],
                            block=r["block"],
                            id=r["id"],
                            kind=r["kind"],
                            correct=int(r["correct"]),
                            grounded=r.get("grounded"),
                            covered=r.get("covered"),
                            cited_right=r.get("cited_right"),
                            failure=r["failure"],
                            queries=r.get("queries", ""),
                            regret=r.get("regret", ""),
                            calls=len(calls(r)),
                            tokens=tokens([r]),
                            chars=r["memory_chars"],
                            service_ms=service(r),
                            cumulative_tokens=prefix["spent"],
                            cumulative_correct=prefix["correct"],
                            cumulative_grounded=prefix["grounded"],
                        )
                    )
            for kind, rows in sorted(groups.items()):
                out["categories"].append(dict(**args, kind=kind, **quality(rows), answer_tokens=tokens(rows)))
            for project, block in sorted({(r["project"], r["block"]) for r in steps}):
                rows = [r for r in steps if r["project"] == project and r["block"] == block]
                out["blocks"].append(dict(**args, project=project, block=block, **summary(rows)))
    return out


def unit_table(records, tags, diagnostic=False):
    by_key = {item["key"]: item["reason"] for item in tags}
    questions = [r for r in records if r["type"] == "answer" and track(r) == "long"]
    assert len(by_key) == len(tags) == len(questions)
    assert set(by_key) == {r["key"] for r in questions}
    outputs = []
    changes = ("equivalent", "question_unit", "implicit", "approximate")
    for r in questions:
        reason = by_key[r["key"]]
        assert reason in ("strict", "other", *changes)
        assert r["correct"] == (reason == "strict")
        assert reason not in changes or (r["required"] and not r["failure"])
    for arm in ("index",) if diagnostic else ARMS:
        items = scenario(questions, "long", arm)
        assert len(items) == 20
        reasons = [by_key[r["key"]] for r in items]
        expanded = sum(t in ("strict", *changes[:2]) for t in reasons)
        outputs.append(
            dict(
                arm="index-high" if diagnostic else arm,
                n=len(items),
                strict_correct=reasons.count("strict"),
                equivalent=reasons.count("equivalent"),
                question_unit=reasons.count("question_unit"),
                explicit_correct=expanded,
                implicit=reasons.count("implicit"),
                assumed_correct=expanded + reasons.count("implicit"),
                approximate=reasons.count("approximate"),
                lenient_correct=len(items) - reasons.count("other"),
                explicit_grounded=sum(
                    1 for r in items if r["covered"] and by_key[r["key"]] in ("strict", *changes[:2])
                ),
            )
        )
    return outputs


def reuse_cost(writes, answers, reference, projects):
    """One paid build, then k times the observed answer work per frozen corpus. No quality projection."""
    assert projects > 0 and min(writes, answers, reference) >= 0
    saving = reference - answers
    first = ""
    if saving > 0:
        first = max(1, (writes + saving - 1) // saving)
    elif saving == 0 and writes == 0:
        first = 1
    return {
        "projects": projects,
        "observed_maintenance": writes,
        "observed_answers": answers,
        "observed_per_question": round((writes + answers) / projects, 2),
        "projected_per_question_10": round((writes + 10 * answers) / (10 * projects), 2),
        "projected_per_question_100": round((writes + 100 * answers) / (100 * projects), 2),
        "first_not_above_default": first,
    }


def reuse_table(summary_rows):
    long = [s for s in summary_rows if s["track"] == "long"]
    (default,) = [s for s in long if s["arm"] == "notes"]
    assert default["write_tokens"] == 0
    result = []
    for s in long:
        assert s["n"] == s["stores"] == default["n"]
        calc = reuse_cost(s["write_tokens"], s["answer_tokens"], default["answer_tokens"], s["stores"])
        result.append({"arm": s["arm"], "observed_correct": s["correct"], **calc})
    return result


def index_limit_count(records):
    writes = [r for r in scenario(records, "long", "index") if r["type"] == "write"]
    assert [r["project"] for r in writes] == [f"l{i:02d}" for i in range(1, 21)]
    assert all(len(calls(r)) == 1 for r in writes)
    return sum(calls(r)[0]["finish"] == "length" for r in writes)


def index_cap_table(primary, diagnostic, checks):
    assert index_limit_count(primary) >= 10
    assert len(diagnostic) == 40 and len(checks) == 20
    original = scenario(primary, "long", "index")
    baseline = {r["key"]: r for r in original}
    assert baseline.keys() == {r["key"] for r in diagnostic}
    replayed = {c["project"]: c for c in checks}
    assert len(replayed) == 20
    for r in diagnostic:
        old = baseline[r["key"]]
        verification = replayed[r["project"]]
        assert not any(
            verification[k] for k in ("write_mismatch", "solve_mismatch", "different_tools", "changed_grade")
        )
        if r["type"] == "write":
            assert old["inputs"] == r["inputs"]
            assert verification["original_request"] == calls(old)[0]["request"]
            assert calls(old)[0]["request"] != calls(r)[0]["request"]
            assert calls(r)[0]["output"] <= 8192
        else:
            assert r["id"] == old["id"]
            assert r["cap"] == 12000 and all(c["output"] <= 1200 for c in calls(r))
    output = []
    for cap, rows in ((3400, original), (8192, scenario(diagnostic, "long", "index"))):
        w = [r for r in rows if r["type"] == "write"]
        a = [r for r in rows if r["type"] == "answer"]
        assert len(w) == len(a) == 20
        output.append(
            dict(
                write_limit=cap,
                accepted=sum(r["events"][-1]["result"]["valid"] for r in w),
                cutoff=index_limit_count(rows),
                changed_open=sum(
                    r["memory"][0]["result"] != baseline[r["key"]]["memory"][0]["result"] for r in a
                ),
                newly_correct=sum(r["correct"] and not baseline[r["key"]]["correct"] for r in a),
                newly_wrong=sum(not r["correct"] and baseline[r["key"]]["correct"] for r in a),
                **summary(rows),
            )
        )
    return output


def evidence_table(records, replays):
    """Prefer missing diagnostics to attributing a path reconstructed from different returns."""
    by_key = {x["key"]: x for r in replays for x in r["evidence"]}
    assert len(by_key) == sum(len(r["evidence"]) for r in replays)
    questions = [r for r in records if r["type"] == "answer" and track(r) != "sql"]
    assert set(by_key) == {r["key"] for r in questions}
    rows = []
    for name in ("hand", "tight", "long"):
        for arm in ARMS:
            selected = scenario(questions, name, arm)
            if not selected:
                continue
            parts = [(r, by_key[r["key"]]) for r in selected]
            missing = [(r, p) for r, p in parts if not r["required"]]
            assert all(p["unknown"] == r["correct"] for r, p in missing)
            eligible = [(r, p) for r, p in parts if r["required"]]
            confirmed = [(r, p) for r, p in eligible if p["same_returns"]]
            for r, p in confirmed:
                assert bool(p["originals_complete"]) == r["covered"]
                assert all(
                    p[f] is None or p[f] in {z["action"] for z in r["memory"]}
                    for f in ("originals_complete", "ids_complete")
                )
            rows.append(
                dict(
                    track=name,
                    arm=arm,
                    eligible=len(eligible),
                    verified=len(confirmed),
                    all_ids_open=sum(p["ids_complete"] == "OPEN" for _, p in confirmed),
                    all_ids_any=sum(bool(p["ids_complete"]) for _, p in confirmed),
                    requested_from_open=sum(p["requested_from_open"] for _, p in confirmed),
                    requested_from_search=sum(p["requested_from_search"] for _, p in confirmed),
                    originals_open=sum(p["originals_complete"] == "OPEN" for _, p in confirmed),
                    originals_search=sum(p["originals_complete"] == "SEARCH" for _, p in confirmed),
                    originals_read=sum(p["originals_complete"] == "READ" for _, p in confirmed),
                    covered_wrong=sum(r["covered"] and not r["correct"] for r, _ in eligible),
                    uncovered_right=sum(not r["covered"] and r["correct"] for r, _ in eligible),
                    requested_unknown=sum(p["unknown"] for _, p in eligible),
                    failed=sum(bool(r["failure"]) for r, _ in eligible),
                    absent=len(missing),
                    refused=sum(r["correct"] for r, _ in missing),
                    absent_failed=sum(bool(r["failure"]) for r, _ in missing),
                    false_assertions=sum(not r["correct"] and not r["failure"] for r, _ in missing),
                    searches=sum(s["action"] == "SEARCH" for r in selected for s in r["memory"]),
                    reads=sum(s["action"] == "READ" for r in selected for s in r["memory"]),
                )
            )
    return rows


def link_table(records, proofs, diagnostic=False):
    wanted = ("index",) if diagnostic else ("notes", "index")
    tracks = ("long",) if diagnostic else ("hand", "tight", "long")
    by_key = {x["key"]: x for proof in proofs for x in proof["evidence"]}
    assert len(by_key) == sum(len(p["evidence"]) for p in proofs) == (20 if diagnostic else 232)
    assert len(proofs) == (20 if diagnostic else 48)
    for p in proofs:
        assert not any(
            p[k]
            for k in (
                "solve_mismatch",
                "write_mismatch",
                "different_outputs",
                "different_tools",
                "changed_grade",
            )
        )
        assert len(p["evidence"]) == p["questions"]
    result = []
    matched = set()
    for name in tracks:
        for arm in wanted:
            items = [r for r in scenario(records, name, arm) if r["type"] == "answer"]
            pairs = [(r, by_key[r["key"]]) for r in items if r["required"]]
            matched.update(r["key"] for r in items)
            assert len(pairs) == (16 if name == "long" else 40)
            for r, p in pairs:
                assert p["same_returns"] and bool(p["originals_complete"]) == r["covered"]
                assert 0 <= p["new_evidence"] <= p["only_in_links"] <= p["requested"] <= p["linked"]
                assert p["linked"] <= len(r["required"])
                assert not p["requested"] or p["requested_from_open"]
                assert not p["new_evidence"] or r["shown"]
            direct = [r for r, p in pairs if p["new_evidence"]]
            result.append(
                dict(
                    track=name,
                    arm="index-high" if diagnostic else arm,
                    eligible=len(pairs),
                    any_link=sum(bool(p["linked"]) for _, p in pairs),
                    all_linked=sum(p["linked"] == len(r["required"]) for r, p in pairs),
                    requested=sum(bool(p["requested"]) for _, p in pairs),
                    only_in_links=sum(bool(p["only_in_links"]) for _, p in pairs),
                    new_evidence=len(direct),
                    grounded=sum(r["grounded"] for r in direct),
                    strict=sum(r["grounded"] and r["exact_cites"] for r in direct),
                )
            )
    assert matched == set(by_key)
    return result


def timed_table(samples):
    grouped = defaultdict(list)
    for r in samples:
        if "points" in r:
            cumulative = 0
            for p in r["points"]:
                cumulative += math.fsum(x["wall_us"] for x in p["archive"])
                grouped["scale", r["method"], p["n"]].append(
                    dict(**p, cumulative=cumulative, source_bytes=p["n"] * 4096)
                )
        else:
            grouped[track(r), r["arm"], 0].append(r)
    rows = []
    for (name, method, n), batch in sorted(grouped.items()):
        rec = dict(
            group=name,
            arm=method,
            documents=n or round(statistics.mean(p["doc_count"] for p in batch), 2),
            repeats=len(batch),
            samples=len(batch) * len(batch[0]["read"]),
            storage_mid_bytes=pct([p["storage"] for p in batch], 0.5),
            source_mid_bytes=pct([p["source_bytes"] for p in batch], 0.5),
            disk_ratio=round(sum(r["storage"] for r in batch) / sum(r["source_bytes"] for r in batch), 4),
            archive_p50_ms=pct([p["cumulative"] / 1000 for p in batch], 0.5) if n else "",
            marginal_ms_per_doc=pct(
                [math.fsum(part["wall_us"] for part in p["archive"]) / 1000 / p["added"] for p in batch], 0.5
            )
            if n
            else "",
        )
        for key in ("open", "search", "read"):
            ops = [op for p in batch for op in p[key]]
            for attr in ("wall", "cpu"):
                for q in (50, 95):
                    rec[f"{key}_{attr}_p{q}_ms"] = pct([op[attr + "_us"] / 1000 for op in ops], q / 100)
            rec[key + "_chars_p50"] = pct([op["chars"] for op in ops], 0.5) if not n else ""
        rows.append(rec)
    return rows


def delivery_score(grades, seals):
    expected = {"continuous": 4, "feedback": 4, "travel": 5}
    assert len(grades) == sum(expected.values())
    result = {}
    for family, count in expected.items():
        rows = [g for g in grades if g["project"] == family]
        assert len(rows) == len({g["pos"] for g in rows}) == count
        assert all(r["status"] in ("pass", "wrong", "missing", "malformed") for r in rows)
        verified = bool(seals[family])
        assert all(g["verified_family"] == verified for g in rows)
        assert verified == all(g["status"] in ("pass", "wrong") for g in rows)
        result[family] = (
            sum(g["status"] == "pass" and g["event_id"] != "before" for g in rows) if verified else ""
        )
    (pilot,) = [r for r in grades if r["project"] == "feedback" and r["event_id"] == "before"]
    eligible = all(seals.values())
    return dict(
        **result,
        pilot=int(pilot["status"] == "pass") if seals["feedback"] else "",
        primary=sum(result.values()) if eligible else "",
        all_13=sum(r["status"] == "pass" for r in grades) if eligible else "",
        complete=eligible,
        delivered=sum(g["status"] in ("pass", "wrong") for g in grades),
        missing=sum(g["status"] == "missing" for g in grades),
        malformed=sum(g["status"] == "malformed" for g in grades),
    )


def trajectory_table(trajectories, limit=4096):
    out = []
    for run in trajectories:
        grades = run["grades"]
        actions = run["actions"]
        events = run["stages"]
        result = delivery_score(grades, run["seals"])
        assert result["complete"] == bool(run["ledger"])
        assert len(events) == len(actions)
        assert all(x["status"] == "ok" for x in actions)
        assert all(not s["dry"] and s["arm"] == run["arm"] for s in events)
        assert sum(bool(s["failure"]) for s in events) == result["missing"]
        assert run["binding"]["public_receipt_matches"] == bool(run["seals"]["feedback"])
        assert len(run["binding"]["checks"]) == (2 if run["seals"]["feedback"] else 0)
        solve = [s for s in events if s["phase"] == "solve"]
        assert len(solve) == 13 and all(s["memory_chars"] <= 12000 and len(s["memory"]) <= 5 for s in solve)
        assert all(c["output"] <= limit for s in solve for c in s["receipts"])
        for stamp in run["binding"]["checks"].values():
            assert stamp["chronology_verified"]
            assert stamp["ingest_available"] == (run["arm"] != "none")
        c0 = [dict(type="answer", receipts=r["receipts"]) for r in events]
        write = [a for a, e in zip(c0, events, strict=True) if e["phase"] == "ingest"]
        total = usage(c0)
        for field in ("input", "output"):
            assert total[field] == sum(r["metrics"][field + "_tokens"] for r in actions)
        row = dict(arm=run["arm"], answer_limit=limit, **result)
        row.update(
            solve_cutoffs=sum(c["finish"] == "length" for s in solve for c in s["receipts"]),
            write_tokens=tokens(write),
            solver_tokens=total["tokens"] - tokens(write),
            bound_posts=len(run["binding"]["checks"]),
            tool_calls=sum(a["metrics"]["tool_calls"] for a in actions),
            end_to_end_s=round(math.fsum(a["elapsed"] for a in actions), 3),
            **total,
        )
        out.append(row)
    return out


def repeated_sql(runs):
    output = []
    for i, data in enumerate(runs, 1):
        for method in ARMS:
            rows = scenario(data, "sql", method)
            warm = [r for r in rows if r["block"] > 1]
            assert len([r for r in warm if r["type"] == "answer"]) == 25
            full = summary(rows)
            output.append(
                dict(
                    repeat=i,
                    arm=method,
                    cold_incl_correct=full["correct"],
                    cold_incl_tokens=full["tokens"],
                    cold_incl_regret=full["regret"],
                    cold_incl_queries=full["queries"],
                    cold_incl_answer_service_ms=full["answer_service_ms"],
                    cold_incl_p50_ms=full["answer_p50_ms"],
                    cold_incl_p95_ms=full["answer_p95_ms"],
                    **summary(warm),
                )
            )
    return output


def sql_stability(runs):
    """Keep 25 distinct post-cold tasks. Remove the same five-task block in every repeat."""
    lookup = {}
    for i, data in enumerate(runs):
        for arm in ARMS:
            group = scenario(data, "sql", arm)
            warm = [r for r in group if r["type"] == "answer" and r["block"] > 1]
            assert [r["id"] for r in warm] == [f"q{n:02d}" for n in range(6, 31)]
            lookup[i, arm] = warm
    results = []
    for arm in ARMS:
        candidate = [lookup[i, arm] for i in range(len(runs))]
        same_question = list(zip(*candidate, strict=True))
        always = sum(all(r["correct"] for r in q) for q in same_question)
        never = sum(not any(r["correct"] for r in q) for q in same_question)
        for reference in ("none", "notes"):
            if arm == reference:
                continue
            base = [lookup[i, reference] for i in range(len(runs))]
            for field in ("correct", "regret"):
                pair = paired(
                    "sql",
                    [r for batch in candidate for r in batch],
                    [r for batch in base for r in batch],
                    field,
                )
                direction = 1 if field == "correct" else -1
                per_run = [
                    direction * sum(a[field] - b[field] for a, b in zip(left, right, strict=True))
                    for left, right in zip(candidate, base, strict=True)
                ]
                results.append(
                    dict(
                        arm=arm,
                        reference=reference,
                        measure=field,
                        runs=len(runs),
                        distinct_questions=len(same_question),
                        always_correct=always,
                        never_correct=never,
                        mixed=len(same_question) - always - never,
                        pairs=pair["pairs"],
                        wins=pair["notes_win"],
                        ties=pair["tie"],
                        losses=pair["other_win"],
                        runs_better=sum(n > 0 for n in per_run),
                        runs_equal=per_run.count(0),
                        runs_worse=sum(n < 0 for n in per_run),
                        net_gain=sum(per_run),
                        mean_gain=pair["mean_gain"],
                        omit_block_min=pair["lo"],
                        omit_block_max=pair["hi"],
                    )
                )
    return results


def sql_totals(runs):
    """Pool per-question latencies, never the medians of individual trials."""
    output = []
    for a in ARMS:
        blocks = [scenario(run, "sql", a) for run in runs]
        for start in (1, 6):
            data = [r for stream in blocks for r in stream if start == 1 or r["block"] > 1]
            answers = [r for r in data if r["type"] == "answer"]
            elapsed = [service(r) for r in answers]
            assert len(answers) == len(blocks) * (31 - start)
            writes = [r for r in data if r["type"] == "write"]
            counts = quality(answers)
            output.append(
                dict(
                    arm=a,
                    first_question=start,
                    runs=len(blocks),
                    distinct_questions=len({r["id"] for r in answers}),
                    n=counts["n"],
                    correct=counts["correct"],
                    queries=counts["queries"],
                    regret=counts["regret"],
                    reward=counts["reward"],
                    failed=counts["failed"],
                    answer_cutoffs=sum(r["failure"] == "incomplete" for r in answers),
                    write_tokens=tokens(writes),
                    answer_tokens=tokens(answers),
                    answer_service_ms=round(math.fsum(elapsed), 3),
                    answer_p50_ms=pct(elapsed, 0.5),
                    answer_p95_ms=pct(elapsed, 0.95),
                    **usage(data),
                )
            )
    return output


def sql_budgets(runs):
    """A fresh, identical per-run cap, including that run's shared cold block and all prior writes."""
    return [
        dict(repeat=i, arm=arm, **point)
        for i, run in enumerate(runs, 1)
        for arm in ARMS
        for point in budgets(scenario(run, "sql", arm))
    ]


def sql_index(runs):
    """Describe what the solver actually saw, including earlier INDEX text retained on a failed edit."""
    rows = []
    for i, run in enumerate(runs, 1):
        prior = None
        streams = {a: scenario(run, "sql", a) for a in ("index", "notes", "none")}
        for block in range(2, 7):
            groups = {a: [r for r in v if r["block"] == block] for a, v in streams.items()}
            write, *cases = groups["index"]
            assert write["type"] == "write" and write["events"][-1]["label"] == "organize"
            assert write["inputs"] == groups["notes"][0]["inputs"]
            (receipt,) = calls(write)
            accepted = write["events"][-1]["result"]["valid"]
            if accepted:
                prior = block
            status = "updated" if accepted else "default" if prior is None else "retained"
            paired_rows = list(zip(cases, groups["notes"][1:], groups["none"][1:], strict=True))
            assert len(paired_rows) == 5 and all(x["id"] == y["id"] == z["id"] for x, y, z in paired_rows)
            matching = []
            for x, y, _ in paired_rows:
                same = x["memory"][0]["result"] == y["memory"][0]["result"]
                assert same == (x["receipts"][0]["request"] == y["receipts"][0]["request"])
                if same:
                    matching.append((x, y))
            row = dict(
                repeat=i,
                block=block,
                state=status,
                last_accepted=prior if prior is not None else "",
                batches_since_update=block - prior if prior is not None else "",
                write_finish=receipt["finish"],
                write_tokens=tokens([write]),
                same_prompt=len(matching),
                same_prompt_correct_disagrees=sum(x["correct"] != y["correct"] for x, y in matching),
                same_prompt_regret_disagrees=sum(x["regret"] != y["regret"] for x, y in matching),
            )
            for a, items in groups.items():
                for key in ("correct", "queries", "regret"):
                    row[f"{a}_{key}"] = sum(t[key] for t in items[1:])
                row[f"{a}_tokens"] = tokens(items)
            rows.append(row)
    return rows


def literal_table(studies):
    assert len(studies) == 3
    groups = defaultdict(list)
    for r in studies:
        assert r["checks"] == 154 and r["stale_fallback"]
        for row in r["queries"]:
            groups[row["kind"]].append(row)
    assert len(groups) == 11
    rows = []
    for k, v in sorted(groups.items()):
        assert len(v) == 36
        base = pct([r["stock"]["wall_us"] / 1000 for r in v], 0.5)
        fast = pct([r["filtered"]["wall_us"] / 1000 for r in v], 0.5)
        rows.append(
            dict(
                kind=k,
                n=len(v),
                stock_p50_ms=base,
                filtered_p50_ms=fast,
                stock_p95_ms=pct([r["stock"]["wall_us"] / 1000 for r in v], 0.95),
                filtered_p95_ms=pct([r["filtered"]["wall_us"] / 1000 for r in v], 0.95),
                speed_ratio=round(base / fast, 3),
                candidate_p50=pct([q["candidates"] for q in v], 0.5)
                if v[0]["candidates"] is not None
                else "",
                index_bytes=studies[0]["increment"],
                build_ms=pct([x["build"]["wall_us"] / 1000 for x in studies], 0.5),
            )
        )
    return rows


def trace_table(rows):
    groups = defaultdict(list)
    for row in rows:
        name = track(row)
        groups[name, row["arm"]].append(row)
        if name == "hand":
            groups["tight", row["arm"]].append(row)
    output = []
    for (name, arm), parts in sorted(groups.items()):
        cap = 2000 if name == "tight" else 12000
        sample = [q for p in parts for q in p["queries"] if q["cap"] == cap]
        stock = [pct([e["stock"]["wall_us"] / 1000 for e in q["items"]], 0.5) for q in sample]
        fast = [pct([e["filtered"]["wall_us"] / 1000 for e in q["items"]], 0.5) for q in sample]
        builds = math.fsum(p["build"]["wall_us"] / 1000 for p in parts)
        delta = math.fsum(stock) - math.fsum(fast)
        output.append(
            dict(
                track=name,
                arm=arm,
                batches=len(parts),
                queries=len(sample),
                median_extra_bytes=pct([p["index_bytes"] for p in parts], 0.5),
                stock_p50_ms=pct(stock, 0.5),
                filtered_p50_ms=pct(fast, 0.5),
                stock_ms=round(math.fsum(stock), 3),
                filtered_ms=round(math.fsum(fast), 3),
                build_ms=round(builds, 3),
                combined_ms=round(math.fsum(fast) + builds, 3),
                net_saved_ms=round(delta - builds, 3),
                break_even_queries_per_batch=round(builds * len(sample) / (delta * len(parts)), 2)
                if delta > 0
                else "",
            )
        )
    return output
