"""Allocation and real-time comparisons for bounded snippets on long lines."""

import argparse
import gc
import json
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns
import tracemalloc

from plugin import WikiNotes
from .engines import parent

LONG = {
    "digits": ("0," * 262144, "0", "literal"),
    "expanded": ("ß42," * 131072, "ss", "literal"),
    "word": ("X " * 262144, "X", "terms"),
    "tail": ("A" * 524283 + "ß/ok", "ok", "literal"),
    "long_words": ("clockwork " * 52428, "clockwork", "terms"),
}
SHORT = {"short_literal": "literal", "short_word": "terms", "full": "literal"}


def sample(engines, req, long):
    rows = {"ns": [], "bytes": []}
    order = [0, 1]
    for unit, rounds in (("warmup", 2), ("ns", 7 if long else 20), ("bytes", 3 if long else 0)):
        for _ in range(rounds):
            order.reverse()
            pair = [None, None]
            answers = [None, None]
            for i in order:
                if unit == "bytes":
                    gc.collect()
                    tracemalloc.start()
                start = perf_counter_ns()
                answers[i] = engines[i].search(**req)
                pair[i] = perf_counter_ns() - start
                if unit == "bytes":
                    pair[i] = tracemalloc.get_traced_memory()[1]
                    tracemalloc.stop()
            assert answers[0] == answers[1]
            hits = answers[0]["groups"][0]["hits"]
            assert len(hits) == req["limit"]
            if unit in rows:
                rows[unit].append(pair)
    return dict(returned_columns=sum(len(h["columns"]) for h in hits), **rows)


def assess(samples):
    assert set(samples) == set(LONG) | set(SHORT)
    out = {}
    passed = True
    for name, values in samples.items():
        assert len(values["ns"]) == (7 if name in LONG else 20)
        assert len(values["bytes"]) == (3 if name in LONG else 0)
        x, y = map(median, zip(*values["ns"], strict=True))
        out[name] = dict(ms=[round(t / 1e6, 3) for t in (x, y)], time_pct=round(100 * (y / x - 1), 2))
        passed &= 10 * y <= 11 * x
        if name in LONG:
            a, b = map(median, zip(*values["bytes"], strict=True))
            assert 0 < values["returned_columns"] <= 160
            out[name].update(peak_bytes=[a, b], saved_pct=round(100 * (1 - b / a), 2))
            if name != "long_words":
                passed &= 2 * b <= a
    return dict(results=out, passed=passed)


def run():
    samples = {}
    with parent("v0.5.16") as old, TemporaryDirectory() as tmp:
        w = WikiNotes(Path(tmp), "lab")
        targets = (old(Path(tmp), "lab"), w)
        for name, (text, query, match) in LONG.items():
            ref = w.request("create", kind="source", title="data", text=text)["ref"]
            req = dict(ref=ref, format="grouped", match=match, query=query, snippet_chars=160, limit=1)
            samples[name] = sample(targets, req, True)
            print(name, flush=True)
    with TemporaryDirectory() as tmp:
        w = WikiNotes(Path(tmp), "lab")
        targets = (old(Path(tmp), "lab"), w)
        for i in range(32):
            lines = [f"#{n} section project {i} Straße 配置 ß beta !!" for n in range(20)]
            w.request("create", text="\n".join(lines), title=f"guide {i}")
        for name, match in SHORT.items():
            req = dict(format="grouped", match=match, queries=["beta", "配置", "STRASSE"], limit=20)
            if name != "full":
                req["snippet_chars"] = 16
            samples[name] = sample(targets, req, False)
    return dict(samples=samples, summary=assess(samples))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    if args.offline:
        values = json.loads(args.output.read_bytes())
        assert assess(values["samples"]) == values["summary"]
    else:
        values = run()
        args.output.write_text(json.dumps(values, indent=2) + "\n")
    print(json.dumps(values["summary"]))
