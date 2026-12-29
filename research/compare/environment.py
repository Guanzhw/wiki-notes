"""Record comparable local conditions without host names, account data or raw dataset contents."""

import hashlib
import io
import os
import subprocess
import tarfile
from importlib import metadata
from pathlib import Path

from .cases import BASE, DB, LME, PIN, SHA256, verify
from .learned import TEMPLATES
from .run import PIN_CL, PIN_NOTES, PIN_R07, ROOT

WEIGHTS = {
    "bge-small-en-v1.5-onnx-Q": "aa8f8b060edb00e03bfdd08813a2949946c8ba55",
    "bm25": "22b8d2af71a76161e18dd432d2cee0eefa66e412",
}


def check_code(path, commit, *parts):
    """Compare the whole exported module trees, including all the R07 implementation imports."""
    raw = subprocess.check_output(["git", "archive", commit, *parts], cwd=ROOT)
    digest = hashlib.sha256()
    count = 0
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as archive:
        for member in archive:
            if not member.isfile():
                continue
            actual = (path / member.name).read_bytes()
            if archive.extractfile(member).read() != actual:
                raise ValueError("Unexpected version of " + member.name)
            digest.update(member.name.encode() + b"\0" + hashlib.sha256(actual).digest())
            count += 1
    assert count
    return {"commit": commit, "files": count, "digest": digest.hexdigest()}


def model_files(name, revision):
    root = Path(os.environ["FASTEMBED_CACHE_PATH"]) / ("models--Qdrant--" + name)
    assert (root / "refs/main").read_text().strip() == revision
    model = root / "snapshots" / revision
    if name.startswith("bge-"):
        verify(
            model / "model_optimized.onnx", "51f1bd0addd6e859e42c2c8021a5e5461385bb676a649f4b269aa445449f2431"
        )
    paths = sorted(p for p in model.rglob("*") if p.is_file())
    assert paths
    size = sum(p.stat().st_size for p in paths)
    return {"revision": revision, "files": len(paths), "bytes": size}


def limits():
    root = Path("/sys/fs/cgroup")
    results = {"affinity": len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else None}
    if (root / "cpu.max").is_file():
        cap, interval = (root / "cpu.max").read_text().split()
        if cap.isdigit():
            results["cpu_quota"] = int(cap) / int(interval)
    if (root / "memory.max").is_file():
        cap = (root / "memory.max").read_text().strip()
        if cap.isdigit():
            results["memory_bytes"] = int(cap)
    return results


def verify_environment():
    for key, pin in PIN.items():
        verify(DB / key, pin)
    for role, pin in TEMPLATES.items():
        verify(BASE / "cookbook" / f"{role}_system.md", pin)
    verify(LME, SHA256)
    freeze = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=BASE / "clbench", text=True).strip()
    assert freeze == PIN_CL
    packages = ["mem0ai", "fastembed", "qdrant-client", "onnxruntime", "spacy", "en-core-web-sm", "httpx"]
    return {
        "notes": check_code(ROOT, PIN_NOTES, "plugin", "research/go/longmem.py"),
        "r07": check_code(BASE / "r07", PIN_R07, "plugin", "candidates"),
        "evaluation": check_code(ROOT, PIN_NOTES, "validation/r07"),
        "data": {"sql": PIN, "database_exploration": freeze, "lme": SHA256, "prompts": TEMPLATES},
        "versions": {k: metadata.version(k) for k in packages},
        "limits": limits(),
        "numeric_threads": {k: os.environ.get(k) for k in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS")},
        "model_files": {k: model_files(k, rev) for k, rev in WEIGHTS.items()},
        "spacy_model_bytes": sum(
            f.locate().stat().st_size
            for f in metadata.files("en-core-web-sm")
            if f.parts[0] == "en_core_web_sm" and "__pycache__" not in f.parts
        ),
    }


if __name__ == "__main__":
    import json

    print(json.dumps(verify_environment(), sort_keys=True, indent=2))
