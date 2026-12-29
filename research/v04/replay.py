"""Replay calls from synthetic tasks against isolated engines. No host or model calls."""
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from research.v04.report import load, recovery
from research.v04.recovery import fixture, tasks
from research.v04.sequence import add_material, digest, episode, git, snapshot


def without_links(item):
    if isinstance(item, dict):
        return {k: without_links(v) for k, v in item.items() if k != "linked"}
    if isinstance(item, list):
        return [without_links(v) for v in item]
    return item


def invoke(wiki, call, session, arm):
    op = call["tool"].removeprefix("wiki_")
    fields = dict(call["args"])
    if op == "list":
        fields.setdefault("format", "details")
    if op == "read":
        fields.update(delivery="images", default_session=session)
    if op == "search" and arm in "FG" and fields.get("linked_chars"):
        fields.update(default_session=session)
    try:
        value = wiki.request(op, **fields)
    except (ValueError, TypeError) as exc:
        assert call["error"], (arm, call, exc)
        return {"error": str(exc)}
    assert not call["error"], (arm, call)
    return value


def replay(engine, arm):
    sys.path.insert(0, str(engine))
    from plugin import WikiNotes, writes

    with tempfile.TemporaryDirectory() as store, patch.object(writes, "now", lambda: "2026-01-01T00:00:00+00:00"):
        wiki = WikiNotes(Path(store), "lab")
        for row in load("10-" + arm)["rows"]:
            i, j = divmod(row["step"] - 1, 10)
            if not j:
                add_material(wiki, i)
            session = f"pi:case-{row['step']}"
            checks = [wiki.prepare(session)]
            evidence = episode(i)[j][2]
            direct = []
            for call in row["calls"]:
                value = invoke(wiki, call, session, arm)
                if not call["error"]:
                    rendered = json.dumps(value, ensure_ascii=False)
                    assert [w in rendered for w in evidence] == call["delivered"], (row["step"], call)
                    direct.append(json.dumps(without_links(value), ensure_ascii=False))
                checks.append(value)
            pending = None
            if "actual" in row:
                assert digest(json.dumps(snapshot(wiki)).encode()) == row["actual"], row["step"]
                pending = sum(item.get("reason") == "changed_citation"
                              for item in wiki.request("check")["broken_links"])
            lost = [w for w in evidence if not any(w in answer for answer in direct)]
            yield dict(result=digest(json.dumps(checks, sort_keys=True).encode()),
                       lost=bool(all(row["delivered"]) and lost),
                       warning="changed_citation" in json.dumps(checks[1:]), pending=pending)


def recover(engine, arm):
    sys.path.insert(0, str(engine))
    for case, row in zip(tasks(), recovery(arm)["rows"], strict=True):
        with tempfile.TemporaryDirectory() as store:
            wiki, owner, raw = fixture(Path(store), case)
            assert (owner, raw) == (row["owner"], row["raw"])
            assert snapshot(wiki) == row["before"]
            receipts = []
            for call in row["calls"]:
                value = invoke(wiki, call, "pi:recovery", arm)
                if call["tool"] == "wiki_batch" and not call["error"]:
                    receipts.append(value)
            assert snapshot(wiki) == row["after"]
            assert len(wiki.request("check")["broken_links"]) == row["remaining"]
            assert wiki.read(owner, linked_chars=100)["linked"] == [row["preview"]]
            yield [(r["ok"], r["committed"]) for r in receipts]


def preflight():
    """Separate truthful reporting in round 2 from detection of invalid links."""
    data = load("02")
    for arm in "AB":
        with tempfile.TemporaryDirectory() as tmp:
            with tarfile.open(fileobj=io.BytesIO(git("archive", data["commits"][arm], "plugin"))) as src:
                src.extractall(tmp, filter="data")
            for row in data["rows"]:
                if row["arm"] != arm:
                    continue
                args, = [c["args"] for c in row["calls"] if c["tool"] == "wiki_batch"]
                assert args["dry_run"]
                cmd = [sys.executable, "-IB", "plugin/wiki_notes.py", "--project", "lab", "--store", row["name"]]
                output = subprocess.check_output(cmd, input=json.dumps(dict(op="batch", **args))+"\n",
                                                 cwd=tmp, text=True)
                response = json.loads(output)
                assert response["ok"] and not response["result"]["committed"]
                verdict = "OK" if response["result"]["ok"] else "BAD"
                yield arm, row["name"], verdict, row["answer"]


# Two historical branches were superseded. Rebuild them even in a clone containing only release tags.
PATCHES = {
    "B": ("A", "navigation", "7c0366726aa7071b315a3a3180785768ef1922ca061098a4559475111f8598d9"),
    "F": ("G", "probe", "b1c1e43cf22808c1058d021b0a65d7c330cba649f54028cf56d1b5fa4b9da3e5"),
}


def extract(engine, ref, arm):
    if arm in PATCHES:
        base, filename, expected = PATCHES[arm]
        ref = load("10-" + base)["commit"]
    with tarfile.open(fileobj=io.BytesIO(git("archive", ref, "plugin", "integrations", "package.json"))) as src:
        src.extractall(engine, filter="data")
    if arm in PATCHES:
        patch_file = Path(__file__).with_name(filename + ".patch").resolve()
        subprocess.run(["git", "apply", "--unidiff-zero", patch_file], check=True, cwd=engine)
        bodies = sorted(f"{p.relative_to(engine).as_posix()} {digest(p.read_bytes())}\n"
                        for p in engine.rglob("*") if p.is_file())
        assert digest("".join(bodies).encode()) == expected, arm


def run(ref, arm, job="--handoffs"):
    with tempfile.TemporaryDirectory() as tmp:
        engine = ROOT if ref == "." else Path(tmp)
        if ref != ".":
            extract(engine, ref, arm)
        return json.loads(subprocess.check_output([sys.executable, "-IB", __file__, job, engine, arm]))


if __name__ == "__main__":
    if sys.argv[1:2] == ["--handoffs"]:
        print(json.dumps(list(replay(sys.argv[2], sys.argv[3]))))
    elif sys.argv[1:2] == ["--recover"]:
        print(json.dumps(list(recover(sys.argv[2], sys.argv[3]))))
    else:
        print("Round 2 (preview and actual reply)", list(preflight()))
        runs = {}
        for arm in "CABFG":
            ref = load("10-" + arm)["commit"]
            results = runs[arm] = run(ref, arm)
            affected = [i for i, row in enumerate(results, 1) if row["lost"]]
            print(arm, len(affected), "tasks depended on linked evidence", affected)
            print("warning tasks", sum(r["warning"] for r in results),
                  "pending after each correction", [r["pending"] for r in results if r["pending"] is not None])
            if arm in "AFG":
                print(arm, "recovery batches (ok, committed)", run(ref, arm, "--recover"))
        release = run(sys.argv[1] if sys.argv[1:] else "v0.4.0", "G")
        assert len(release) == 100
        assert runs["G"] == release, [i+1 for i, (a, b) in enumerate(zip(runs["G"], release)) if a != b]
        print("Candidate G and release returned identical core results for all 100 recorded request sequences.")
