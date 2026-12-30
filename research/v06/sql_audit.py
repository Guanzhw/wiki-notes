"""Independently regrade recorded actions, classify varying SQL observations and recheck prompt hashes."""

from contextlib import closing
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from research.compare.audit import replay_sql
from research.compare.cases import Database, digest, upstream
from research.compare.meter import RUN, load
from research.compare.postcheck import query_steps, variation_kind
from research.compare.replay import Playback
from .engines import parent
from .sql import LiveView, donors, select, solve
from .sql_report import public, summary, totals


def memory(row):
    return [{k: v for k, v in call.items() if k != "ms"} for call in row["memory"]]


def play(engine, types, history, record, returns):
    """Use the recorded answer even when re-executing a random query changes what preceded it."""
    key = record["key"]
    checks = dict(solve_mismatch=[], solve_prompts=0)
    with TemporaryDirectory() as folder, closing(Database(types)) as db:
        select(db, int(record["id"][1:]))
        docs = history[record["repetition"] - 1][: record["cutoff"]]
        assert record["inputs"] == [digest(d.text) for d in docs]
        view = LiveView(Path(folder), docs, 3000, record["arm"], engine)

        def verified(_statement):
            number = db.task._queries_this_question
            return returns[number - 1].split("\n\n", 1)[1]

        meter = Playback(key, checks, "solve")
        with patch.object(db.task, "_execute_sql", verified):
            again, _ = solve(view, key, 12000, database=db, meter=meter)
    for name in (
        "id",
        "kind",
        "cap",
        "queries",
        "regret",
        "reward",
        "correct",
        "failure",
        "answer_hash",
        "memory_chars",
        "receipts",
    ):
        assert again[name] == record[name], (key, name)
    assert memory(again) == memory(record)
    assert checks["solve_prompts"] == len(record["receipts"])
    differences = [
        i
        for i, (live, replayed) in enumerate(
            zip(record["observations"], again["observations"], strict=True), 1
        )
        if live != replayed
    ]
    mismatched = [int(x.rsplit("-", 1)[1]) for x in checks["solve_mismatch"]]
    if mismatched:
        steps = query_steps(RUN, record)
        assert differences and min(mismatched) > min(steps[d - 1][0] for d in differences), key
    return dict(key=key, observations=differences, mismatched_prompts=mismatched)


def sensitivity(rows, keys):
    """Exclude both members of a pair if either arm had a replay difference."""
    omit = {(r["repetition"], r["id"]) for r in rows if r["key"] in keys}
    kept = [r for r in rows if (r["repetition"], r["id"]) not in omit]
    out = dict(excluded_pairs=len(omit))
    if kept:
        for arm in "AB":
            out[arm] = totals([r for r in kept if r["arm"] == arm])
    return out


def verify(records):
    returns = {}
    grading = replay_sql([{**r, "type": "answer", "project": "sql"} for r in records], for_prompts=returns)
    assert grading["grades"] == len(records) and set(returns) == {r["key"] for r in records}
    events = []
    indexed = {r["key"]: r for r in records}
    for v in grading.pop("variation"):
        pos, statement = query_steps(RUN, indexed[v["key"]])[v["query"] - 1]
        events.append({**v, "turn": pos, "kind": variation_kind(v, statement)})
    history = list(donors())
    types = upstream()
    with parent("v0.5.6") as previous:
        checks = [play(previous, types, history, r, returns[r["key"]]) for r in records]
    residual = [c for c in checks if c["observations"] or c["mismatched_prompts"]]
    clean = [public(row) for row in records]
    return dict(
        grading=grading,
        observations=events,
        prompts=sum(len(r["receipts"]) for r in records),
        memory_actions=sum(len(r["memory"]) for r in records),
        mismatched_prompts=sum(len(c["mismatched_prompts"]) for c in residual),
        residual=residual,
        excluding_prompt_changes=sensitivity(
            clean, {c["key"] for c in residual if c["mismatched_prompts"]}
        ),
        excluding_any_variation=sensitivity(clean, {e["key"] for e in events}),
    )


def main():
    if RUN.name != "v06-sql" or (RUN / "enabled").is_file():
        raise ValueError("Run only against the disabled SQL study")
    records = [load(p) for p in sorted((RUN / "records").glob("*.json"))]
    summary([public(row) for row in records])
    report = verify(records)
    path = Path("results/v06/sql-audit.json")
    path.write_text(json.dumps(report, indent=2) + "\n")
    print(report["grading"], "mismatched prompts", report["mismatched_prompts"])


if __name__ == "__main__":
    main()
