"""Replay observed SEARCH actions on their original batch. Never runs a model."""

import argparse
from pathlib import Path
import random
import tempfile

from .audit import data
from .cases import BASE, Doc, PROFILES, digest, handover, long_case, select_lme
from .latency import timed
from .literal import Membership, probe
from .meter import RUN, load, obj, packet, save
from .sensitivity import Existing
from .stores import Store, size


def actual_queries(answer):
    emitted = []
    for c in answer["receipts"]:
        if c["finish"] != "stop":
            continue
        raw = obj(load(RUN / "private" / (c["key"] + ".json"))["content"])
        if str(raw.get("action")).upper() == "SEARCH":
            emitted.append(str(raw.get("content", "")).strip())
    hits = [v for v in answer["memory"] if v["action"] == "SEARCH"]
    for hit, term in zip(hits, emitted, strict=False):
        assert hit["argument"] == digest(term)
        yield term, hit
    assert len(emitted) >= len(hits)


def test_one(project, arm, batches, rows, b):
    with tempfile.TemporaryDirectory(dir=BASE) as temp:
        root = Path(temp)
        s = Store(arm, root)
        for block, docs in batches:
            if block > b:
                break
            s.archive(docs)
            if arm == "index":
                s.organize(docs, Existing(f"{project}-{arm}-b{block}-organize"))
        base = size(root)
        snapshot = Membership(root)
        _, build = timed(snapshot.build)
        result = dict(
            project=project,
            arm=arm,
            block=b,
            source_storage=base,
            index_bytes=size(root) - base,
            build=build,
            queries=[],
        )
        rng = random.Random(project + arm + str(b))
        try:
            for index, row in enumerate(rows):
                for term, hit in actual_queries(row):
                    if not term:
                        continue
                    actual = s.search(term)
                    assert (
                        digest(
                            actual[hit["offset"] :][: hit["chars"]]
                            if actual[hit["offset"] :]
                            else "[no matching entry]"[: hit["chars"]]
                        )
                        == hit["result"]
                    )
                    timings = []
                    for j in range(6):
                        order = [True, False]
                        rng.shuffle(order)
                        costs, outputs = {}, {}
                        snapshot.candidates = None
                        for fast in order:
                            response, t = timed(probe, s, snapshot, term, fast)
                            outputs[fast] = packet(response)
                            costs["filtered" if fast else "stock"] = t
                        assert outputs[True] == outputs[False]
                        if j:
                            timings.append(costs)
                    result["queries"].append(
                        dict(
                            key=row["key"],
                            cap=row["cap"],
                            argument=hit["argument"],
                            candidates=snapshot.candidates,
                            items=timings,
                        )
                    )
        finally:
            snapshot.close()
            s.close()
        return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("tracks", nargs="+", choices=("hand", "long", "sql"))
    args = parser.parse_args()
    assert RUN.name == "main"
    rows = data()
    sources = {}
    if "hand" in args.tracks:
        for i in range(len(PROFILES)):
            sources[f"h{i + 1}"] = [(b, d) for b, (d, _) in enumerate(handover(i), 1)]
    if "long" in args.tracks:
        for i, row in enumerate(select_lme(), 1):
            sources[f"l{i:02d}"] = [(1, long_case(row)[0])]
    if "sql" in args.tracks and (RUN / "donors/25.json").exists():
        sources["sql"] = [
            (b, [Doc(**load(RUN / "donors" / f"{i}.json")) for i in range(5 * b - 9, 5 * b - 4)])
            for b in range(2, 7)
        ]
    for project, batches in sources.items():
        for arm in ("notes", "index"):
            for b, docs in batches:
                dest = RUN / "trace" / f"{project}-{arm}-b{b}.json"
                sample = [
                    r for r in rows if r["project"] == project and r["block"] == b and r["arm"] == arm
                ]
                answers = [r for r in sample if r["type"] == "answer"]
                if dest.exists() or len(answers) != {"s": 5, "h": 8, "l": 1}[project[0]]:
                    continue
                (original,) = [r for r in sample if r["type"] == "write"]
                assert original["inputs"] == [digest(d.text) for d in docs]
                out = test_one(project, arm, batches, answers, b)
                save(dest, out)
                print("search", project, arm, b, len(out["queries"]), flush=True)


if __name__ == "__main__":
    main()
