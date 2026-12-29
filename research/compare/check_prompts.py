"""Diagnose SQL input differences without submitting a prompt or changing any score."""

import tempfile
from pathlib import Path
from unittest.mock import patch

from .answer import solve
from .audit import data, donor_returns, timeout_text
from .cases import BASE, Database, digest, upstream
from .meter import RUN, load, save
from .replay import Playback
from .sensitivity import restore
from .stores import Store


def changed_inputs():
    for report in sorted((RUN / "replay").glob("sql-*.json")):
        yield from load(report)["solve_mismatch"]


def inspect_one(r, mismatch, types):
    db = Database(types)
    n = int(r["id"][1:])
    db.task._current_question_idx = n - 1
    db.task._queries_this_question = 0
    db.task._awaiting_action = True
    outputs = []
    if r["arm"] == "none":
        question = db.task.build_current_query().prompt
        outputs = donor_returns(r, RUN, question)
    counts = {"source": 0, "recorded_timeout": 0, "reexecuted": 0}
    checks = {"solve_prompts": 0, "solve_mismatch": []}
    mismatched_observations = []
    original = db.task._execute_sql

    def verified(sql):
        # The task increments its counter before executing the SQL. Recover a control result from
        # its independently verified history, or a literal timeout only if the original digest matches.
        i = db.task._queries_this_question
        prior = r["observations"][i - 1]
        timeout = timeout_text(i)
        if digest(timeout) == prior:
            counts["recorded_timeout"] += 1
            return timeout.split("\n\n", 1)[1]
        if outputs:
            counts["source"] += 1
            return outputs[i - 1].split("\n\n", 1)[1]
        counts["reexecuted"] += 1
        return original(sql)

    try:
        with tempfile.TemporaryDirectory(dir=BASE) as tmp:
            s = Store(r["arm"], Path(tmp))
            try:
                for b in range(2, r["block"] + 1):
                    restore(s, b, f"sql-{r['arm']}-b{b}")
                m = Playback(r["key"], checks, "solve")
                with patch.object(db.task, "_execute_sql", verified):
                    new, _ = solve(s, r["key"], r["cap"], database=db, meter=m)
            finally:
                s.close()
        assert all(r[k] == new[k] for k in ("answer_hash", "correct", "queries", "regret", "reward"))
        for j, (old, now) in enumerate(zip(r["observations"], new["observations"], strict=True), 1):
            if old != now:
                mismatched_observations.append(j)
        assert len(r["receipts"]) == checks["solve_prompts"]
        return dict(
            key=r["key"],
            initial=mismatch,
            original_inputs=counts,
            still_different=mismatched_observations,
            **checks,
        )
    finally:
        db.close()


def main():
    assert RUN.name == "main"
    types = upstream()
    cases = {r["key"]: r for r in data() if r["type"] == "answer" and r["project"] == "sql"}
    pending = sorted(changed_inputs())
    for key in sorted({i.rsplit("-", 1)[0] for i in pending}):
        final = RUN / "input-check" / (key + ".json")
        if not final.exists():
            subset = [k for k in pending if k.rsplit("-", 1)[0] == key]
            result = inspect_one(cases[key], subset, types)
            save(final, result)
            print(result, flush=True)
    assert sorted(x for p in (RUN / "input-check").glob("*.json") for x in load(p)["initial"]) == pending


if __name__ == "__main__":
    main()
