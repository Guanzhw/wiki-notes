"""Repeat the original and search comparisons in three fresh processes."""

import json
import subprocess
import sys

from . import transcript_cost, transcript_search


def merge(runs):
    first = runs[0]
    if isinstance(first, dict):
        assert all(item.keys() == first.keys() for item in runs)
        return {k: merge([item[k] for item in runs]) for k in first}
    return [row for run in runs for row in run]


def both(data, repeat=1):
    cost = transcript_cost.summary(data["cost"], repeat)
    search = transcript_search.summary(data["search"], repeat)
    return dict(cost=cost, search=search, passed=cost["passed"] and search["passed"])


def summary(runs):
    assert len(runs) == 3
    trials = [both(r) for r in runs]
    aggregate = both(merge(runs), len(runs))
    return dict(
        aggregate=aggregate,
        trials=trials,
        passed=aggregate["passed"] and sum(t["passed"] for t in trials) >= 2,
    )


def run():
    if not __debug__:
        raise SystemExit("Do not use optimized mode")
    if sys.argv[1:] == ["--single"]:
        print(json.dumps(dict(cost=transcript_cost.measure(), search=transcript_search.measure())))
        return
    assert not sys.argv[1:]
    trials = []
    for i in range(3):
        data = subprocess.check_output(
            [sys.executable, "-B", "-m", "research.v06.transcript_trial", "--single"]
        )
        trials.append(json.loads(data))
        print("Experiment", i + 1, "complete", file=sys.stderr)
    print(json.dumps(dict(samples=trials, summary=summary(trials))))


if __name__ == "__main__":
    run()
