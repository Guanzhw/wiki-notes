"""The pooled output should not keep all unabridged bodies live at once."""

import argparse
from collections import defaultdict
import gc
import json
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns
import tracemalloc

from plugin import WikiNotes
from .engines import parent

MIB = 2**20


def measure(w, req, allocations):
    if allocations:
        gc.collect()
        tracemalloc.start()
    start = perf_counter_ns()
    result = w.read(**req)
    time = perf_counter_ns() - start
    if allocations:
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
    return result, peak if allocations else time


def case(old, style, n=12):
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        a, b = old(root, "lab"), WikiNotes(root, "lab")
        refs = []
        leaf = a.request("create", text="short evidence")["ref"]
        for i in range(n):
            head = f"fact {i:02d}"
            if style == "linked":
                head += f" [[{leaf}]]"
            if style == "lines":
                head = "# Preamble\r\n# Rules\n" + head + "!" * 240 + "\r\n# Appendix\n"
            value = head + "." * (2 * MIB - len(head))
            assert len(value.encode()) == 2 * MIB
            refs.append(
                a.request(
                    "create", text=value, title=f"item {i}", kind="page" if style == "linked" else "source"
                )["ref"]
            )
        del value
        req = dict(refs=refs, total_chars=2000, format="report")
        if style == "linked":
            req["linked_chars"] = 100
        elif style == "lines":
            req.update(section="Rules", start_line=3, end_line=3)
        records = defaultdict(list)
        order = [0, 1]
        for unit, repetitions in [
            ("warmup", 1),
            ("ns", 5 if n == 12 else 1),
            ("bytes", 3 if n == 12 else 1),
        ]:
            for _ in range(repetitions):
                results = [None, None]
                pair = [0, 0]
                for j in order:
                    results[j], pair[j] = measure((a, b)[j], req, unit == "bytes")
                order.reverse()
                assert results[0] == results[1]
                items = results[1]["items"]
                assert sum(len(row["text"]) for row in items) == 2000
                for i, row in enumerate(items):
                    assert row["text"].startswith(f"fact {i:02d}") and row["has_more"]
                    if style == "linked":
                        assert [r["ref"] for r in row["linked"]] == [leaf]
                if unit != "warmup":
                    records[unit].append(pair)
        return dict(items=n, bytes_in=n * 2 * MIB, delivered=2000, **records)


def assess(data):
    out = {}
    accepted = True
    for name in ("plain", "linked", "lines", "scale"):
        large = name == "scale"
        row = data[name]
        assert row["items"] == (64 if large else 12)
        assert row["bytes_in"] == row["items"] * 2 * MIB and row["delivered"] == 2000
        assert len(row["ns"]) == (1 if large else 5) and len(row["bytes"]) == (1 if large else 3)
        a, b = [median(values) for values in zip(*row["bytes"], strict=True)]
        x, y = [median(values) for values in zip(*row["ns"], strict=True)]
        out[name] = dict(
            peak_bytes=[a, b],
            peak_saved_pct=round(100 * (1 - b / a), 2),
            ms=[round(v / 1e6, 3) for v in (x, y)],
            time_change_pct=round(100 * (y / x - 1), 2),
        )
        if not large:
            accepted &= b * 2 <= a and (name == "lines" or y <= 1.15 * x)
    return dict(results=out, passed=accepted)


def run():
    with parent("v0.5.14") as old:
        samples = {}
        for name in ("plain", "linked", "lines", "scale"):
            samples[name] = case(old, "plain" if name == "scale" else name, 64 if name == "scale" else 12)
            print(name, flush=True)
    return dict(summary=assess(samples), samples=samples)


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
