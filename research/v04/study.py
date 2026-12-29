"""Small controlled trials share the same real host and token accounting as 0.3."""
import argparse
import io
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tarfile
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from research.v03.experiment import digest, git, session, total, seed, MODEL


def prepare(code, store, case):
    seed(code, store, case)
    from plugin import WikiNotes
    wiki = WikiNotes(store, "lab")
    if "edit" in case:
        alias, old, new = case["edit"]
        refs = wiki.list_files()
        idx = [note[0] for note in case["notes"]].index(alias)
        result = wiki.request("edit", ref=refs[idx+1], before=old, after=new)
        assert result["revision"] == 2


def score(rows):
    return dict(correct=sum(r["correct"] for r in rows),
                supported=sum(r["correct"] and all(r["delivered"]) for r in rows),
                tokens=sum(total(r) for r in rows), tools=sum(len(r["calls"]) for r in rows),
                errors=sum(c["error"] for r in rows for c in r["calls"]))


def run(args):
    binary = os.environ.get("PI_BIN", "pi")
    assert subprocess.check_output([binary, "--version"], text=True).strip() == "1.7.0"
    fixture = HERE / f"r{args.number}.py"
    config = runpy.run_path(str(fixture))
    out = args.out or HERE.parents[1] / "results/v04" / f"r{args.number}.json"
    if out.exists():
        raise FileExistsError("Choose a fresh path using --out")
    commits = {a: git("rev-parse", v+"^{commit}").decode().strip()
               for a, v in zip("AB", (args.base, args.candidate))}
    data = dict(number=args.number, commits=commits, model=MODEL, pi="1.7.0",
                harness=digest(Path(__file__).read_bytes()), fixture=digest(fixture.read_bytes()), rows=[])
    partial = out.with_suffix(".partial")
    if partial.exists():
        existing = json.loads(partial.read_text())
        assert {**existing, "rows": []} == data
        data = existing
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        cases = {}
        for arm, commit in commits.items():
            with tarfile.open(fileobj=io.BytesIO(git("archive", commit, "plugin", "integrations", "package.json"))) as src:
                src.extractall(root / arm, filter="data")
            cases[arm] = list(config["cases"](arm))
        for i, (a, b) in enumerate(zip(cases["A"], cases["B"], strict=True)):
            assert a["turns"] == b["turns"] and a["name"] == b["name"]
            for arm in ("AB" if i % 2 == 0 else "BA"):
                case = cases[arm][i]
                if any(r["arm"] == arm and r["name"] == case["name"] for r in data["rows"]):
                    continue
                code, store = root / arm, root / f"{arm}-{i}"
                subprocess.run([sys.executable, "-B", __file__, "seed", code, store], input=json.dumps(case),
                               text=True, check=True)
                for j, (prompt, answer, evidence) in enumerate(case["turns"]):
                    row = session(binary, code, root, store, prompt, answer, evidence, j in case.get("writes", []))
                    row.update(arm=arm, name=case["name"], turn=j)
                    if "grade" in config:
                        state = subprocess.check_output([sys.executable, "-B", __file__, "snapshot", code, store], text=True)
                        row["state"] = json.loads(state)
                        row["correct"] &= config["grade"](case, row)
                    data["rows"].append(row)
                    print(arm, case["name"], row["answer"][:55], row["correct"], row["delivered"],
                          [c["tool"] for c in row["calls"]], total(row), flush=True)
                partial.write_text(json.dumps(data, ensure_ascii=False, indent=1)+"\n")
    partial.rename(out)
    for arm in "AB":
        print(arm, score([r for r in data["rows"] if r["arm"] == arm]))


if __name__ == "__main__":
    if sys.argv[1:2] == ["seed"]:
        prepare(*sys.argv[2:], json.load(sys.stdin))
    elif sys.argv[1:2] == ["snapshot"]:
        sys.path.insert(0, sys.argv[2])
        from plugin import WikiNotes
        from research.v04.sequence import snapshot
        print(json.dumps(snapshot(WikiNotes(sys.argv[3], "lab"))))
    else:
        parser = argparse.ArgumentParser()
        parser.add_argument("number", choices=[f"{i:02}" for i in range(1, 10)])
        parser.add_argument("--base", required=True)
        parser.add_argument("--candidate", required=True)
        parser.add_argument("--out", type=Path)
        parser.add_argument("--live", action="store_true", required=True)
        run(parser.parse_args())
