"""Compare local batch path imports in an isolated interpreter for each Git revision."""
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import tracemalloc

ROOT = Path(__file__).resolve().parents[2]


def measure(engine, source):
    sys.path.insert(0, str(engine))
    from plugin import WikiNotes
    from plugin.store import Project
    with tempfile.TemporaryDirectory() as directory:
        store = Path(directory)
        wiki = WikiNotes(store, "lab")
        wiki.prepare("setup")
        ops = [dict(op="create", attachment_path=str(source))]
        tracemalloc.start()
        result = wiki.batch(ops, idempotency_key="file")
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        assert result["committed"]
        assert wiki.batch(ops, idempotency_key="file")["replayed"]
        project = Project(store, "lab")
        with project.transaction() as db:
            file, = db.execute("SELECT file FROM objects WHERE media_type!=''").fetchone()
        with source.open("rb") as src, (project.root / file).open("rb") as copied:
            assert hashlib.file_digest(src, "sha256").digest() == hashlib.file_digest(copied, "sha256").digest()
        return peak


def compare(old, new):
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        versions = {}
        for version in (old, new):
            commit = subprocess.check_output(["git", "rev-parse", version+"^{commit}"], cwd=ROOT, text=True).strip()
            engine = tmp / commit
            with tarfile.open(fileobj=io.BytesIO(subprocess.check_output(
                    ["git", "archive", commit, "plugin"], cwd=ROOT))) as src:
                src.extractall(engine, filter="data")
            versions[commit] = engine
        results = []
        for size in (1, 32, 128):
            source = tmp / "bulk.bin"
            with source.open("wb") as output:
                for i in range(size):
                    output.write(bytes([i]) * (1024 * 1024))
            peaks = [int(subprocess.check_output([sys.executable, "-IB", __file__, "--measure", path, source]))
                     for path in versions.values()]
            results.append(dict(mib=size, old=peaks[0], new=peaks[1]))
        return dict(commits=list(versions), results=results)


if __name__ == "__main__":
    if sys.argv[1] == "--measure":
        print(measure(Path(sys.argv[2]), Path(sys.argv[3])))
    else:
        print(json.dumps(compare(*sys.argv[1:]), indent=2))
