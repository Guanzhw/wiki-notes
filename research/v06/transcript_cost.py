"""Compare work on an original attachment with and without a supplied search copy."""

from base64 import b64decode
import gc
import json
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns
import tracemalloc

from plugin import WikiNotes
from .engines import parent


TASKS = ("bytes", "lines", "conflict", "links", "preview")


def fixture(previous, root, mib):
    old, current = previous(root, "lab"), WikiNotes(root, "lab")
    fields = {"attachment": {"filename": "source.txt", "base64": "YWJjCmRlZg=="}}
    if mib:
        fields.update(search_text="other\n" + "T" * (mib * 2**20 - 6))
    ref = old.request("create", **fields)["ref"]
    link = f"[[{ref}#L1]]"
    refs = [old.request("create", text=f"# Page {i}\n{link}")["ref"] for i in range(8)]
    ops = [dict(op="edit", ref=target, before=link, after="fixed " + link) for target in refs]
    tasks = dict(
        bytes=lambda w: w.read(ref),
        lines=lambda w: w.read(ref + "#L1", max_chars=2),
        conflict=lambda w: w.read(ref, expected_revision=2),
        links=lambda w: w.read(refs=refs, linked_chars=24),
        preview=lambda w: w.batch(ops, validate_links=True, dry_run=True),
    )
    assert b64decode(tasks["bytes"](old)["data"]) == b"abc\ndef"
    assert tasks["lines"](old)["text"] == "ab"
    assert tasks["conflict"](old)["conflict"]
    checks = tasks["links"](old)
    assert len(checks) == 8 and all(item["linked"][0]["text"] == "abc" for item in checks)
    check = tasks["preview"](old)
    assert check["ok"] and not check["committed"] and all(row["ok"] for row in check["items"])
    return (old, current), tasks


def run_pair(engines, calls, index, *, peak=False, count=1):
    samples = [0, 0]
    replies = []
    for arm in (0, 1) if index % 2 == 0 else (1, 0):
        engine = engines[arm]
        if peak:
            gc.collect()
            tracemalloc.start()
        try:
            then = perf_counter_ns()
            for _ in range(count):
                results = [call(engine) for call in calls]
            samples[arm] = tracemalloc.get_traced_memory()[1] if peak else perf_counter_ns() - then
        finally:
            if peak:
                tracemalloc.stop()
        replies.append(results)
    assert replies[0] == replies[1]
    return samples


def measure():
    data = {}
    with parent("v0.5.19") as previous:
        for mib in (0, 1, 8):
            with TemporaryDirectory() as temp:
                engines, tasks = fixture(previous, Path(temp), mib)
                rows = data[str(mib)] = {}
                for i in range(2):
                    run_pair(engines, tuple(tasks.values()), i)
                for name, fn in tasks.items():
                    rows[name] = dict(
                        ns=[run_pair(engines, [fn], i) for i in range(9)],
                        peak=[run_pair(engines, [fn], i, peak=True) for i in range(3)],
                    )
                if not mib:
                    rows["mixed"] = [
                        run_pair(engines, tuple(tasks.values()), i, count=10) for i in range(9)
                    ]
    return data


def summary(data, repeat=1):
    def compare(pairs, count):
        assert len(pairs) == count * repeat and all(len(p) == 2 and min(p) > 0 for p in pairs)
        a, b = map(median, zip(*pairs, strict=True))
        return dict(before=a, after=b, saving_pct=round((1 - b / a) * 100, 2))

    assert set(data) == {"0", "1", "8"}
    out = {}
    for size, cases in data.items():
        out[size] = {
            key: dict(ns=compare(cases[key]["ns"], 9), peak=compare(cases[key]["peak"], 3)) for key in TASKS
        }
    mixed = out["mixed"] = compare(data["0"]["mixed"], 9)
    passed = 10 * mixed["after"] <= 11 * mixed["before"]
    for key in TASKS:
        large = out["8"][key]
        mem = large["peak"]
        passed &= 10 * mem["after"] <= mem["before"]
        passed &= mem["after"] <= out["1"][key]["peak"]["after"] + 100 * 1024
        if key in ("links", "preview"):
            passed &= 2 * large["ns"]["after"] <= large["ns"]["before"]
    out["passed"] = passed
    return out


if __name__ == "__main__":
    samples = measure()
    print(json.dumps(dict(samples=samples, summary=summary(samples)), indent=2))
