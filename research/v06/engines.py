"""Import a tagged runtime beside the working tree for single-process comparisons."""

from contextlib import contextmanager
import importlib
import io
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile


def modules():
    return {k: v for k, v in sys.modules.items() if k == "plugin" or k.startswith("plugin.")}


@contextmanager
def parent(version):
    archive = subprocess.check_output(["git", "archive", version, "plugin"])
    with tempfile.TemporaryDirectory() as scratch:
        with tarfile.open(fileobj=io.BytesIO(archive)) as src:
            src.extractall(scratch, filter="data")
        active = modules()
        for name in active:
            del sys.modules[name]
        sys.path.insert(0, scratch)
        try:
            previous = importlib.import_module("plugin")
            assert Path(previous.__file__).is_relative_to(scratch)
        finally:
            sys.path.pop(0)
            for name in modules():
                del sys.modules[name]
            sys.modules.update(active)
        # Runtime imports are eager. Restore the host before constructing either engine.
        yield previous.WikiNotes
