"""Time identical question retrieval against v0.5.11. No model or private responses required."""

import argparse
from collections import defaultdict
import gc
import json
from pathlib import Path
import random
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns
import tracemalloc

from .engines import parent


def workloads():
    from research.compare.cases import Doc
    from .evidence import development

    for name, _, docs, question in development():
        yield name, docs, question.ask
    for seed in range(8):
        rng = random.Random(923 + seed)
        vocabulary = [
            "温度",
            "电压",
            "昨日",
            "送货",
            "门店",
            "中转",
            "已改",
            "区域",
            "変更",
            "𠀋",
            "哈哈哈",
            "物流",
            "QZ_49",
            "STß42",
            "ﬀ—账目",
            "粤Z-198",
            "予算",
            "パイプ",
            "🏔️",
            "80€",
        ]
        sources = []
        for i in range(12):
            lines = ["".join(rng.choices(vocabulary, k=45)) for _ in range(45)]
            sources.append(Doc(f"S{i:02d}", "样本", "\n".join(lines)))
        yield "mixed", sources, " ".join(rng.choices(vocabulary, k=5))


def query(engine, text):
    return engine.search(text, match="terms", limit=8, snippet_chars=600, format="passages")


def run(previous):
    from research.compare.cases import Doc
    from research.compare.stores import Store

    rng = random.Random(10511)
    cases = defaultdict(list)
    for name, docs, text in workloads():
        with TemporaryDirectory() as tmp:
            s = Store("notes", Path(tmp))
            s.archive(docs)
            engines = (previous(Path(tmp), "lab"), s.db)
            samples = []
            order = [0, 1]
            rng.shuffle(order)
            for n in range(12):
                results = [None, None]
                times = [0, 0]
                for j in order:
                    start = perf_counter_ns()
                    results[j] = query(engines[j], text)
                    times[j] = perf_counter_ns() - start
                assert results[0] == results[1]
                if n >= 2:
                    samples.append(times)
                order.reverse()
            for focus in (0, 800 if name == "engineering" else 2400):
                a, b = [engine.prepare("same", text, focus_chars=focus) for engine in engines]
                assert a == b
            cases[name].append(samples)
    with TemporaryDirectory() as tmp:
        s = Store("notes", Path(tmp))
        s.archive([Doc("S01", "Long line", "园林风向" * 25000 + "钒壳复核")])
        engines = previous(Path(tmp), "lab"), s.db
        a = b = None
        peaks = []
        for engine in engines:
            gc.collect()
            tracemalloc.start()
            b = query(engine, "钒壳复核")
            peaks.append(tracemalloc.get_traced_memory()[1])
            tracemalloc.stop()
            if a is None:
                a = b
            else:
                assert a == b
    return dict(ns=cases, peak_bytes=peaks)


def assess(data):
    before, after = data["peak_bytes"]
    metrics = dict(peak_bytes=data["peak_bytes"])
    passed = after <= 1.05 * before
    for track, target in [("engineering", 48), ("long", 20), ("mixed", 8)]:
        samples = data["ns"][track]
        assert len(samples) == target and all(len(row) == 10 for row in samples)
        first, last = [median(median(pair[arm] for pair in row) for row in samples) / 1e6 for arm in (0, 1)]
        metrics[track] = dict(
            pairs=10 * target,
            old_ms=round(first, 5),
            new_ms=round(last, 5),
            saving_pct=round(100 * (1 - last / first), 2),
        )
        passed &= last <= first * (0.80 if track == "long" else 1.05)
    return metrics | dict(passed=passed)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=Path)
    ap.add_argument("--offline", action="store_true")
    args = ap.parse_args()
    if args.offline:
        report = json.loads(args.out.read_text())
        assert report["metrics"] == assess(report)
    else:
        with parent("v0.5.11") as previous:
            data = run(previous)
        report = {"metrics": assess(data), **data}
        args.out.write_text(json.dumps(report, separators=(",", ":")) + "\n")
    print(json.dumps(report["metrics"], indent=2))
