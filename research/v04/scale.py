"""Offline scaling comparison for versions 0.3.8 and 0.3.9. No model or network."""
import io
import json
from pathlib import Path
from statistics import median
import subprocess
import sys
import tarfile
import tempfile
from time import perf_counter
from unittest.mock import patch


def measure(root):
    sys.path.insert(0, root)
    from plugin import WikiNotes
    from plugin.store import Project
    notes = WikiNotes(Path(root)/"library", "lab")
    count = 0
    original = Project.body

    def read(self, row):
        nonlocal count
        count += 1
        return original(self, row)

    def timer(task, repeat=1):
        samples = []
        for _ in range(repeat):
            start = perf_counter()
            task()
            samples.append(perf_counter() - start)
        return round(1000*median(samples), 2)

    ops = [dict(op="create", kind="source", title=f"批号 {i:04}", text=f"验收代码 {i:04}") for i in range(1000)]
    ids = []

    def add():
        result = notes.batch(ops)
        assert result["ok"]
        ids.extend(row["ref"] for row in result["items"])
        assert len(set(ids)) == 1000

    def reimport():
        subset = list(range(965, 1000))
        result = notes.batch([ops[i] for i in subset], dry_run=True)
        assert result["ok"] and [r["ref"] for r in result["items"]] == [ids[i] for i in subset]
        assert all(not r["created"] for r in result["items"])

    with patch.object(Project, "body", read):
        create = timer(add)
        initial, count = count, 0
        repeat = timer(reimport, 3)
        reread = count//3
    for first in range(0, 9000, 500):
        assert notes.batch([dict(op="create", title=str(i), text=f"协作约定 {i}\n[[{ids[i%1000]}]]")
                            for i in range(first, first+500)])["ok"]
    def full():
        assert notes.search("验收代码 0999", format="refs") == [ids[-1]]
    def reverse():
        assert len(notes.request("check", ref=ids[-1], backlinks_only=True)["backlinks"]) == 9
    return dict(import_ms=create, original_reads=initial, repeat35_ms=repeat, repeated_reads=reread,
                full_10000_ms=timer(full, 3), reverse_10000_ms=timer(reverse, 3))


if __name__ == "__main__":
    if sys.argv[1] == "--worker":
        print(json.dumps(measure(sys.argv[2])))
    else:
        results = {}
        for arm, commit in zip("AB", sys.argv[1:3], strict=True):
            with tempfile.TemporaryDirectory() as tmp:
                archive = subprocess.check_output(["git", "archive", commit, "plugin"])
                with tarfile.open(fileobj=io.BytesIO(archive)) as src:
                    src.extractall(tmp, filter="data")
                results[arm] = json.loads(subprocess.check_output([sys.executable, "-B", __file__, "--worker", tmp]))
        print(json.dumps(results, indent=2))
