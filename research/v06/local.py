"""Paired service costs on the frozen project libraries. All inference here is local."""

import argparse
import csv
import gzip
import io
import json
from math import ceil
from pathlib import Path
import random
import shutil
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns, process_time_ns

from .engines import parent


OLD = ("old", "old_index")
CURRENT = ("notes", "index")
OTHER = ("raw", "cookbook", "mem0", "r07")
METHODS = OTHER + OLD + CURRENT + ("focus",)
BATCH = ("single", "old_batch", "batch", "each", "pool")
OPERATIONS = ("open", "search", "read")
BASE = {"old": "notes", "old_index": "index", "focus": "notes"}


def timed(fn, *args, **kwargs):
    cpu, wall = process_time_ns(), perf_counter_ns()
    value = fn(*args, **kwargs)
    return value, dict(ns=perf_counter_ns() - wall, cpu=process_time_ns() - cpu)


def exercise(stores, ask, docs, project, rng):
    cases = []
    order = random.Random(project).choices(range(len(docs)), k=26)
    for j, idx in enumerate(order):
        term = ("user", "family", "time", "work")[j % 4]
        doc = docs[idx]
        session = f"paired-{j}"
        row, delivered = {}, {}
        for name in rng.sample(METHODS, len(METHODS)):
            store = stores[name]
            if name == "focus":

                def focus():
                    return store.alias(store.db.prepare(session, ask, focus_chars=2400)["index"])

                view, o = timed(focus)
                row[name] = {"open": dict(o, chars=len(view))}
                continue
            view, o = timed(store.open, ask, session)
            results, q = timed(store.search, term)
            text, r = timed(store.read, doc.key)
            assert text == doc.text
            delivered[name] = (view, results)
            row[name] = {
                op: dict(cost, chars=len(value))
                for op, cost, value in zip(OPERATIONS, [o, q, r], [view, results, text], strict=True)
            }
        for old, new in zip(OLD, CURRENT, strict=True):
            assert delivered[old] == delivered[new], (project, old, j)
        if j >= 2:
            cases.append(row)
    return cases


def packed(value):
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")))


def batches(stores, docs, rng):
    cases = []
    for j in range(8):
        material = rng.sample(docs, 8)
        expected = [doc.text for doc in material]
        row = {}
        for name in rng.sample(BATCH, len(BATCH)):
            engine = stores["old" if name == "old_batch" else "notes"]
            refs = [engine.refs[d.key] for d in material]
            session = f"eight-{name}-{j}"
            args = {"each": {"max_chars": 250}, "pool": {"total_chars": 2000}}.get(name, {})
            if name == "single":
                texts, cost = timed(lambda: [engine.db.read(ref, session=session) for ref in refs])
                chars = sum(map(packed, texts))
            else:
                response, cost = timed(engine.db.read, refs=refs, session=session, **args)
                assert [r["ref"] for r in response] == refs
                texts = [r["text"] for r in response]
                chars = packed(response)
            lengths = [len(text) for text in texts]
            if name in ("each", "pool"):
                assert all(text == full[:n] for text, full, n in zip(texts, expected, lengths, strict=True))
                if name == "pool":
                    assert sum(lengths) == min(2000, sum(map(len, expected)))
                else:
                    assert lengths == [min(len(text), 250) for text in expected]
            else:
                assert texts == expected
            row[name] = dict(cost, chars=chars, text=sum(lengths))
        if j >= 2:
            cases.append(row)
    return cases


def measure(only):
    from research.compare.cases import BASE as ROOT, long_case, select_lme
    from research.compare.stores import Store

    rng = random.Random(50600)
    studies = {}
    with parent("v0.5.0") as previous:
        for i, row in enumerate(select_lme()[:only], 1):
            project = f"l{i:02d}"
            docs, (question,) = long_case(row)
            with TemporaryDirectory() as tmp:
                stores = {}
                try:
                    for name in rng.sample(METHODS, len(METHODS)):
                        arm = BASE.get(name, name)
                        dest = Path(tmp) / name
                        shutil.copytree(ROOT / "main" / "stores" / project / arm, dest)
                        stores[name] = Store(arm, dest)
                        if name in OLD:
                            stores[name].db = previous(dest, "lab")
                    studies[project] = dict(
                        docs=len(docs),
                        trials=exercise(stores, question.ask, docs, project, rng),
                        rows=batches(stores, docs, rng),
                    )
                finally:
                    for store in stores.values():
                        store.close()
            print(f"{project} verified", flush=True)
    return studies


def stats(rows):
    ms = sorted(r["ns"] / 1e6 for r in rows)
    assert min(ms) > 0 and min(r["cpu"] for r in rows) > 0
    out = dict(
        n=len(ms),
        ms=round(median(ms), 4),
        p95=round(ms[ceil(0.95 * len(ms)) - 1], 4),
        cpu_ms=round(median(r["cpu"] for r in rows) / 1e6, 4),
        chars=median(r["chars"] for r in rows),
    )
    if "text" in rows[0]:
        out["text"] = median(r["text"] for r in rows)
    return out


def summarize(studies):
    assert list(studies) == [f"l{i:02d}" for i in range(1, 21)]
    assert sum(p["docs"] for p in studies.values()) == 944
    for p in studies.values():
        assert len(p["trials"]) == 24 and len(p["rows"]) == 6
        for trial in p["trials"]:
            assert set(trial) == set(METHODS)
            assert len({v["read"]["chars"] for name, v in trial.items() if name != "focus"}) == 1
            for old, new in zip(OLD, CURRENT, strict=True):
                assert all(trial[old][op]["chars"] == trial[new][op]["chars"] for op in OPERATIONS)
        for batch in p["rows"]:
            assert set(batch) == set(BATCH)
            assert len({batch[n]["text"] for n in BATCH[:3]}) == 1
            assert batch["each"]["text"] <= batch["pool"]["text"] == min(batch["batch"]["text"], 2000)
    observations = {}
    paired = {}
    for op in (*OPERATIONS, "eight"):
        if op == "eight":
            names, pairs = BATCH, [("single", "batch"), ("old_batch", "batch"), ("each", "pool")]
        else:
            names = METHODS if op == "open" else METHODS[:-1]
            pairs = list(zip(OLD, CURRENT, strict=True))
        observations[op], projects = {}, []
        for p in studies.values():
            data = p["rows"] if op == "eight" else p["trials"]
            projects.append({n: [r[n] if op == "eight" else r[n][op] for r in data] for n in names})
        for n in names:
            observations[op][n] = stats([obs for project in projects for obs in project[n]])
        paired[op] = {}
        for before, after in pairs:
            ratios = [
                median(r["ns"] for r in v[after]) / median(r["ns"] for r in v[before]) for v in projects
            ]
            paired[op][before] = dict(
                after=after,
                lower_ms=sum(r < 1 for r in ratios),
                median_change_pct=round(100 * (median(ratios) - 1), 2),
            )
    return dict(stats=observations, paired=paired)


def table(data):
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    fields = ["n", "ms", "p95", "cpu_ms", "chars", "text"]
    w.writerow(["operation", "method", *fields])
    for op, methods in data["stats"].items():
        for name, values in methods.items():
            w.writerow([op, name, *(values.get(k, "") for k in fields)])
    return buf.getvalue()


def main():
    if not __debug__:
        raise SystemExit("Verification requires assertions")
    parser = argparse.ArgumentParser()
    parser.add_argument("path", type=Path)
    parser.add_argument("--pilot", action="store_true")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    samples = args.path / "local.json.gz"
    results = args.path / "local.json"
    csv_path = args.path / "local.csv"
    if args.check:
        data = summarize(json.loads(gzip.decompress(samples.read_bytes())))
        assert data == json.loads(results.read_bytes())
        assert table(data) == csv_path.read_text()
        print("Verified 20 projects, 480 tasks, 120 eight-source comparisons")
    else:
        rows = measure(1 if args.pilot else 20)
        if args.pilot:
            return
        data = summarize(rows)
        samples.write_bytes(gzip.compress(json.dumps(rows, separators=(",", ":")).encode(), mtime=0))
        results.write_text(json.dumps(data, indent=2) + "\n")
        csv_path.write_text(table(data))


if __name__ == "__main__":
    main()
