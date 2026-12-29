"""Private replay checks. This module cannot start generation. Re-export only numeric evidence."""

from collections import Counter
import copy
import gzip

from .cases import Database, Doc, PROFILES, handover, long_case, select_lme, upstream
from .meter import CEILINGS, RUN, digest, load, obj, packet
from .metrics import calls, check, track


def clean(rows):
    data = copy.deepcopy(rows)
    for r in data:
        r.pop("answer_hash", None)
        for c in calls(r):
            c.pop("checks", None)
    return data


def export(path, rows):
    body = "".join(packet(r) + "\n" for r in rows)
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_bytes(gzip.compress(body.encode(), mtime=0))


def answer_value(item, run=RUN):
    final = load(run / "private" / (item["receipts"][-1]["key"] + ".json"))
    if final["receipt"]["finish"] != "stop" or item["failure"] in (
        "timeout",
        "memory_limit",
        "budget",
        "invalid",
    ):
        return ""
    message = obj(final["content"])
    result = message.get("content", "")
    if type(result) not in (int, float, str):
        return ""
    return str(result).strip()


def unit_checks(rows, root):
    from .units import classify

    originals = {f"l{i:02d}": v for i, v in enumerate(select_lme(), 1)}
    codes = []
    for row in rows:
        if row["type"] != "answer" or track(row) != "long":
            continue
        result = "strict" if row["correct"] else "other"
        if not row["correct"] and not row["failure"] and row["required"]:
            case = originals[row["project"]]
            response = answer_value(row, root)
            assert digest(response) == row["answer_hash"]
            result = classify(case["question"], case["answer"], response)
        codes.append(dict(key=row["key"], reason=result))
    return codes


def private_match(rows, root, sealed=True):
    expected = {r["key"]: r for t in rows for r in calls(t)}
    exists = {p.stem for p in (root / "private").glob("*.json")}
    if sealed:
        assert set(expected) == exists, (set(expected) - exists, exists - set(expected))
        failed = [load(p) for p in (root / "failures").glob("*.json")]
        rejected = [e for c in expected.values() for e in c["retries"]]
        assert Counter(packet(e) for e in rejected) == Counter(packet(e) for e in failed)
    for key, c in expected.items():
        assert load(root / "private" / (key + ".json"))["receipt"] == c
        assert all(c["checks"][k] < CEILINGS[k] for k in CEILINGS)
    return dict(receipts=len(expected), total_private=len(exists))


def verify_database():
    db = Database(upstream())
    try:
        stats = Counter()
        for r in db.task.instances:
            cells = db.task._conn.execute(r["sql"]).fetchmany(2)
            assert len(cells) == len(cells[0]) == 1
            assert db.task._evaluate_answer(str(cells[0][0]), r)
            stats[r["answer_type"]] += 1
        return dict(stats)
    finally:
        db.close()


def data(root=RUN):
    return [load(f) for f in sorted((root / "records").glob("*.json"))]


def check_inputs(records, root, include_long):
    reference, keys = {}, {}
    for i in range(len(PROFILES)):
        for b, (docs, items) in enumerate(handover(i), 1):
            reference[f"h{i + 1}", b] = docs
            keys.update({x.key: x for x in items})
    if include_long:
        for i, row in enumerate(select_lme(), 1):
            docs, items = long_case(row)
            reference[f"l{i:02d}", 1] = docs
            keys.update({x.key: x for x in items})
    for w in records:
        if w["type"] != "write" or w["arm"] == "none":
            continue
        b = w["block"]
        if w["project"] == "sql":
            ids = range(5 * (b - 2) + 1, 5 * (b - 1) + 1)
            docs = [Doc(**load(root / "donors" / f"{i}.json")) for i in ids]
            assert [d.key for d in docs] == [f"S{i:02d}" for i in ids]
        else:
            docs = reference[w["project"], b]
        assert [digest(d.text) for d in docs] == w["inputs"]
        assert sum(len(d.text.encode()) for d in docs) == w["bytes_in"]
    return keys


def verify_rows(rows, root=RUN, full=True):
    check(rows, full)
    stats = private_match(rows, root, sealed=full)
    keys = check_inputs(rows, root, any(track(r) == "long" for r in rows))
    db = Database(upstream())
    seen = Counter()
    try:
        for r in rows:
            if r["type"] != "answer":
                continue
            text = answer_value(r, root)
            assert digest(text) == r["answer_hash"], r["key"]
            if track(r) == "sql":
                q = db.task.instances[int(r["id"][1:]) - 1]
                right = db.task._evaluate_answer(text, q)
            else:
                item = keys[r["id"]]
                right = item.grade(text, [], [])["correct"]
                assert r["required_lines"] == len(item.evidence)
                assert r["required"] == sorted(set(k for k, _ in item.evidence))
                assert set(r["shown"]) <= set(r["required"])
            assert right == r["correct"], r["key"]
            seen[track(r)] += 1
    finally:
        db.close()
    stats["rescored"] = dict(seen)
    stats["checked_batches"] = sum(r["type"] == "write" and r["arm"] != "none" for r in rows)
    return stats


def timeout_text(ordinal):
    return (
        f"Query result ({ordinal}/15 queries used, {15 - ordinal} remaining):"
        "\n\nERROR: query exceeded 10s timeout"
    )


def donor_returns(record, root, question, feedback=None):
    """Check the control history against actual submissions and return hashes, without re-querying."""
    n = int(record["id"][1:])
    original = Doc(**load(root / "donors" / f"{n}.json"))
    assert (original.key, original.title) == (f"S{n:02d}", f"Database exploration {n}")
    prefix = "USER: " + question
    assert original.body.startswith(prefix)
    rest = original.body[len(prefix) :]
    outputs = []
    for i, call in enumerate(calls(record), 1):
        last = i == len(calls(record))
        if last and record["failure"] not in (None, "budget", "empty"):
            break
        msg = obj(load(root / "private" / (call["key"] + ".json"))["content"])
        action = str(msg["action"]).upper()
        value = msg.get("content")
        content = str(value).strip() if type(value) in (int, float, str) else ""
        step = f"\nAGENT {action}: {content}"
        assert rest.startswith(step), (record["key"], i)
        rest = rest[len(step) :]
        if not last:
            marker = "\nTOOL RESULT:\n"
            assert action == "QUERY" and rest.startswith(marker)
            rest = rest[len(marker) :]
            ends = [k for c in ("\nAGENT ", "\nFEEDBACK:\n") if (k := rest.find(c)) >= 0]
            split = min(ends)
            out, rest = rest[:split], rest[split:]
            assert digest(out) == record["observations"][len(outputs)], (record["key"], i)
            outputs.append(out)
    assert len(outputs) == len(record["observations"])
    assert rest.startswith("\nFEEDBACK:\n")
    if feedback is not None:
        assert rest == "\nFEEDBACK:\n" + feedback
    return outputs


def replay_sql(rows, root=RUN, *, for_prompts=None):
    """Repeat the official task offline from actual JSON actions, independently of the solve loop."""
    db = Database(upstream())
    stats = Counter()
    changed = []
    variations = []
    try:
        for r in rows:
            if r["type"] != "answer" or r["project"] != "sql":
                continue
            n = int(r["id"][1:])
            db.task._current_question_idx = n - 1
            db.task._queries_this_question = 0
            db.task._awaiting_action = True
            if r["arm"] == "none":
                question = db.task.build_current_query().prompt
            obs, response_text = [], []
            for i, c in enumerate(calls(r)):
                end = i == len(calls(r)) - 1
                candidate = obj(load(root / "private" / (c["key"] + ".json"))["content"])
                if end and r["failure"] not in (None, "budget"):
                    result = db.step("ANSWER", "", timeout=r["failure"] == "timeout")
                    break
                action = str(candidate["action"]).upper()
                if action in ("SEARCH", "READ"):
                    continue
                value = str(candidate["content"]).strip()
                result = db.step(action, value)
                if result.observation.instance_complete:
                    break
                obs.append(digest(result.observation.content))
                response_text.append(result.observation.content)
            assert result.observation.instance_complete
            assert result.instance_outcome.success == r["correct"]
            assert result.instance_outcome.reward == r["reward"]
            assert result.instance_outcome.metadata["num_queries"] == r["queries"]
            stats["grades"] += 1
            stats["observations"] += len(obs)
            if obs != r["observations"]:
                changed.append(r["key"])
            for j, (old, new) in enumerate(zip(r["observations"], obs, strict=True), 1):
                cutoff = digest(timeout_text(j))
                stats["live_query_timeouts"] += int(old == cutoff)
                stats["replay_query_timeouts"] += int(new == cutoff)
                if old != new:
                    variations.append(
                        dict(
                            key=r["key"],
                            query=j,
                            live_ms=r["sql_ms"][j - 1],
                            live_timeout=old == cutoff,
                            replay_timeout=new == cutoff,
                        )
                    )
            if r["arm"] == "none":
                observed = donor_returns(r, root, question, result.observation.content)
                stats["control_observations"] += len(observed)
                stats["control_feedback"] += 1
            if for_prompts is not None:
                # Keep private SQL returns in memory only. Use a control transcript or canonical
                # timeout iff its digest matches the live record. Otherwise retain the fresh result,
                # even if it differs, so the second check reports the discrepancy.
                results = observed if r["arm"] == "none" else response_text
                for_prompts[r["key"]] = [
                    timeout_text(j) if digest(timeout_text(j)) == expected else text
                    for j, (expected, text) in enumerate(zip(r["observations"], results, strict=True), 1)
                ]
    finally:
        db.close()
    return {**stats, "nonidentical_observations": changed, "variation": variations}


def check_scale(rows):
    seen = set()
    for r in rows:
        name = r["method"], r["repeat"]
        assert name not in seen
        seen.add(name)
        prev = 0
        for j, b in enumerate(r["points"]):
            assert b["n"] == (8, 32, 128, 512)[j] and b["added"] == b["n"] - prev
            assert all(len(b[key]) == 30 for key in ("open", "search", "read"))
            assert len(b["archive"]) == (b["added"] if name[0] == "notes-single" else (b["added"] + 15) // 16)
            assert b["storage"] > 0
            prev = b["n"]
    assert len(seen) == 12
