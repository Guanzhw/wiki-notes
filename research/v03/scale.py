"""Offline reproduction: python3 research/v03/scale.py v0.2.8 v0.2.9"""
from contextlib import contextmanager
import hashlib
import io
import json
from pathlib import Path
from statistics import median
import subprocess
import sys
import tarfile
import tempfile
from time import perf_counter_ns

ROOT = Path(__file__).resolve().parents[2]


def measure(runtime, store, ref):
    sys.path.insert(0, runtime)
    from plugin import WikiNotes
    from plugin.store import Project
    original = Project.transaction
    steps = 0

    def tick():
        nonlocal steps
        steps += 1

    @contextmanager
    def counted(project, **kwargs):
        with original(project, **kwargs) as db:
            db.set_progress_handler(tick, 1)
            yield db

    notes = WikiNotes(store, "scale")
    args = dict(query="核准编号", ref=ref, format="grouped", limit=1)
    Project.transaction = counted
    result = notes.search(**args)
    Project.transaction = original
    times = []
    for _ in range(9):
        start = perf_counter_ns()
        actual = notes.search(**args)
        times.append(perf_counter_ns() - start)
        assert actual == result
    return dict(steps=steps, median_us=round(median(times) / 1000),
                output_sha256=hashlib.sha256(json.dumps(result, sort_keys=True).encode()).hexdigest())


def compare(base, candidate):
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        code = [root / "A", root / "B"]
        for location, commit in zip(code, (base, candidate)):
            snapshot = subprocess.check_output(["git", "archive", commit, "plugin"], cwd=ROOT)
            with tarfile.open(fileobj=io.BytesIO(snapshot)) as src:
                src.extractall(location, filter="data")
        sys.path.insert(0, str(code[0]))
        from plugin import WikiNotes
        notes = WikiNotes(root / "store", "scale")
        ref = notes.request("create", title="工作表", text="核准编号 Q87")["ref"]
        before = 0
        result = {}
        for size in (100, 10000):
            for first in range(before, size, 500):
                batch = notes.batch([dict(op="create", title=f"页 {i}", text=f"核准编号 Z{i}")
                                     for i in range(first, min(first + 500, size))])
                assert batch["ok"]
            before = size
            a, b = [json.loads(subprocess.check_output(
                [sys.executable, "-B", __file__, "--worker", directory, root / "store", ref]))
                for directory in code]
            assert a["output_sha256"] == b["output_sha256"]
            result[size] = {"A": a, "B": b}
        return result


if __name__ == "__main__":
    if sys.argv[1] == "--worker":
        print(json.dumps(measure(*sys.argv[2:])))
    else:
        print(json.dumps(compare(*sys.argv[1:]), indent=2))
