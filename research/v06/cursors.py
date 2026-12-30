"""Issue v0.5.2 cursors on a real store and resume them with this checkout."""

import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile

from plugin import WikiNotes
from plugin.ranges import decode_cursor
from research.v06.links import run as coverage


def inputs(root):
    w = WikiNotes(root, "lab")
    text = "# 会议资料🪶\r\nαβγdelta\r\nnext row\r\n# 结尾\r\nlast"
    ref = w.request("create", title="主", text=text)["ref"]
    page = w.request("create", text=f"[[{ref}#L2]]")["ref"]
    requests = {
        "plain": dict(ref=ref, max_chars=7),
        "lines": dict(ref=ref + "#L1-L3", max_chars=12),
        "heading": dict(ref=ref, section="会议资料🪶", max_chars=1),
        "context": dict(ref=ref, start_line=2, end_line=3, context_lines=1, max_chars=3),
        "deferred": dict(refs=[ref, ref], total_chars=1),
        "linked": dict(ref=page, linked_chars=100, max_link_chars=3),
        "search": dict(query="e", format="grouped", limit=1),
    }
    return {name: (args, token(w, name, args)) for name, args in requests.items()}


def token(w, name, args):
    if name == "search":
        return w.search(**args)["next_cursor"]
    result = w.read(**args)
    if name == "linked":
        result = result["linked"][0]
    if name == "deferred":
        result = result[1]
    return result["next_cursor"]


def compare(root, old):
    w = WikiNotes(root, "lab")
    out = {}
    ref = old["plain"][0]["ref"]
    for name, (args, prev) in old.items():
        kind = "search" if name == "search" else "read"
        new = token(w, name, args)
        assert decode_cursor(prev, kind) == decode_cursor(new, kind)
        if kind == "search":
            assert w.search(**args, cursor=prev) == w.search(**args, cursor=new)
        else:
            assert w.read(ref, cursor=prev) == w.read(ref, cursor=new)
        out[name] = [len(prev), len(new)]
    sizes = list(map(sum, zip(*out.values(), strict=True)))
    assert sizes[1] <= sizes[0] * 0.65
    linked = coverage()["read-100"]["linked_json_chars"]
    assert linked <= 2000
    return dict(before_after=out, total=sizes, linked_json_chars=linked)


def run():
    with tempfile.TemporaryDirectory() as temp:
        base = Path(temp)
        archive = subprocess.check_output(["git", "archive", "v0.5.2", "plugin"])
        with tarfile.open(fileobj=io.BytesIO(archive)) as src:
            src.extractall(base, filter="data")
        script = "from research.v06.cursors import inputs; import json; print(json.dumps(inputs('lab')))"
        env_path = [str(base), str(Path(__file__).resolve().parents[2])]
        script = f"import sys; sys.path[:0] = {env_path!r}; " + script
        old = subprocess.check_output([sys.executable, "-IBc", script], cwd=base)
        return compare(base / "lab", json.loads(old))


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
