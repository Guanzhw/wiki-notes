"""Reproduce the paired literal-search gates. No model calls, no generated search logs."""

import argparse
from collections import defaultdict
import gzip
import json
from pathlib import Path
import random
from statistics import median
import tempfile

from plugin import WikiNotes
from .engines import parent


def pair(engines, term, rng):
    from research.compare.latency import timed
    from research.compare.meter import packet

    order = [0, 1]
    rng.shuffle(order)
    out, times = [None] * 2, [None] * 2
    for i in order:
        search = engines[i].search
        result, cost = timed(lambda: search(term, format="passages", snippet_chars=600, limit=8))
        times[i] = round(cost["wall_us"])
        out[i] = packet(result)
    assert out[0] == out[1]
    return times


def scale(previous):
    from research.compare.cases import Doc
    from research.compare.literal import originals, terms
    from research.compare.stores import Store

    for seed in range(3):
        with tempfile.TemporaryDirectory() as tmp:
            s = Store("notes", Path(tmp))
            docs = originals()
            for a in range(0, len(docs), 16):
                s.archive(docs[a : a + 16])
            engines = (previous(Path(tmp), "lab"), s.db)
            assert type(s.db) is WikiNotes
            rng = random.Random(77 + seed)
            for j in range(14):
                workload = list(terms(rng.randrange(len(docs))).items())
                rng.shuffle(workload)
                for name, term in workload:
                    cost = pair(engines, term, rng)
                    if j >= 2:
                        yield [name, seed, j, cost]
            s.archive([Doc("S9999", "extra", "user: new arrival zircon4321")])
            pair(engines, "zircon4321", rng)
            assert s.db.search("zircon4321", format="refs") == [s.refs["S9999"]]
            s.close()
        print("scale", seed, flush=True)


def collections():
    from research.compare.cases import Doc, PROFILES, handover, long_case, select_lme
    from research.compare.meter import RUN, load

    for i in range(len(PROFILES)):
        yield f"h{i + 1}", [(b, d) for b, (d, _) in enumerate(handover(i), 1)]
    for i, item in enumerate(select_lme(), 1):
        yield f"l{i:02d}", [(1, long_case(item)[0])]
    yield (
        "sql",
        [
            (b, [Doc(**load(RUN / "donors" / f"{i}.json")) for i in range(5 * b - 9, 5 * b - 4)])
            for b in range(2, 7)
        ],
    )


def trace(previous):
    from research.compare.audit import data
    from research.compare.cases import digest
    from research.compare.meter import RUN
    from research.compare.sensitivity import Existing
    from research.compare.stores import Store
    from research.compare.trace_search import actual_queries

    assert RUN.name == "main"
    recorded = defaultdict(list)
    for row in data():
        if row["type"] == "answer":
            recorded[row["project"], row["arm"], row["block"]].append(row)
    for project, batches in collections():
        for arm in ("notes", "index"):
            with tempfile.TemporaryDirectory() as tmp:
                s = Store(arm, Path(tmp))
                engines = (previous(Path(tmp), "lab"), s.db)
                for b, docs in batches:
                    s.archive(docs)
                    if arm == "index":
                        s.organize(docs, Existing(f"{project}-{arm}-b{b}-organize"))
                    rng = random.Random(project + arm + str(b))
                    for answer in recorded[project, arm, b]:
                        track = project[0] if answer["cap"] != 2000 else "tight"
                        for term, hit in actual_queries(answer):
                            if not term:
                                continue
                            value = s.search(term)[hit["offset"] :] or "[no matching entry]"
                            assert digest(value[: hit["chars"]]) == hit["result"]
                            costs = [pair(engines, term, rng) for _ in range(6)]
                            yield [track + "-" + arm, project, b, hit["argument"], costs[1:]]
                s.close()
    print("replayed observed queries", flush=True)


def ratio(a, b):
    return dict(before=round(a, 3), after=round(b, 3), change_pct=round(100 * (b / a - 1), 2))


def report(raw):
    bins = defaultdict(list)
    for name, _, _, cost in raw["scale"]:
        bins[name].append(cost)
        if name != "single":
            bins["others"].append(cost)
    assert len(raw["scale"]) == 396 and all(len(v) == 36 for k, v in bins.items() if k != "others")
    table = {
        name: ratio(*(median(v) / 1000 for v in zip(*values, strict=True)))
        for name, values in sorted(bins.items())
    }
    passed = (
        table["single"]["change_pct"] <= -25
        and table["others"]["change_pct"] <= 0
        and all(table[k]["change_pct"] <= 10 for k in ("many", "frequent"))
    )
    out = dict(scale_ms=table, scale_passed=passed)
    if "trace" in raw:
        assert len(raw["trace"]) == 413
        totals = defaultdict(list)
        for track, _, _, _, costs in raw["trace"]:
            cost = [median(v) for v in zip(*costs, strict=True)]
            totals[track].append(cost)
            totals["all"].append(cost)
        t = {
            k: dict(n=len(v), **ratio(*(sum(u) / 1000 for u in zip(*v, strict=True))))
            for k, v in sorted(totals.items())
        }
        assert len(t) == 9
        out.update(observed_ms=t, passed=passed and t["all"]["change_pct"] <= 5)
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--trace", action="store_true", help="Requires the original private replay inputs")
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    path = args.output.with_suffix(".json.gz")
    if args.offline:
        raw = json.loads(gzip.decompress(path.read_bytes()))
    else:
        from research.compare.meter import packet

        with parent("v0.5.4") as baseline:
            raw = {"scale": list(scale(baseline))}
            path.write_bytes(gzip.compress(packet(raw).encode(), mtime=0))
            if args.trace:
                raw["trace"] = list(trace(baseline))
                path.write_bytes(gzip.compress(packet(raw).encode(), mtime=0))
    result = report(raw)
    if args.offline:
        assert result == json.loads(args.output.read_bytes())
    else:
        args.output.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result))
