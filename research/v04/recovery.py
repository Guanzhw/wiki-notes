"""Additional release tests. Only --live starts Pi. The grade separates tool and agent outcomes."""
import argparse
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from research.v04.study import MODEL, digest, git, session, total
from research.v04.sequence import snapshot


def tasks():
    for i, (name, value) in enumerate((("临河", 281), ("望湖", 334))):
        yield ("confirm", name, value,
               f"核对《{name}签单》的现行额度。若第 2 行明确给出额度 {value}，仅确认《{name}规则》已有的这一条行引用。"
               "保持正文和定位不变，核对引用页与原件的版本。若支持显式确认且成功只答 OK，若没有该能力只答 UNKNOWN。")
        yield ("paths", name, value,
               f"只调用一次 wiki_read，从索引打开《{name}专题》，关联读取两层，预算 1200 字。"
               "判断两条路径返回的签单证据。若同时收到有效额度原文和旧引用变化警告只答 BOTH，仅收到其一只答 ONE，都没收到只答 NONE。")
        yield ("signed", name, value,
               f"查证《{name}签单》的当前额度，加上同一地区的已签附加额度。另一地区同名签发组不能混入。只答总额数字。")


def fixture(store, case):
    from plugin import WikiNotes
    from plugin import writes
    from unittest.mock import patch
    from uuid import UUID
    kind, name, value, _ = case
    notes = WikiNotes(store, "lab")
    def uid(n):
        return UUID(digest(f"{name}/{kind}/{n}".encode())[:32])
    keys = iter(uid(n) for n in range(7))
    with patch.object(writes, "uuid4", lambda: next(keys)), patch.object(writes, "now", lambda: "2026-01-01T00:00:00+00:00"):
        def create(title, text, source=False):
            return notes.request("create", kind="source" if source else "page", title=title, text=text)["ref"]
        raw = create(name+"签单", f"签发组 蓝组\n{name}额度 {value-25}", True)
        old = create(name+"规则", f"按[[{raw}#L2|签单]]执行。")
        notes.request("edit", ref=raw, before=str(value-25), after=str(value))
        first = old
        if kind == "paths":
            new = create(name+"补充", f"新批件见[[{raw}#L2]]。")
            a, b = (old, new) if name == "临河" else (new, old)
            first = create(name+"专题", f"[[{a}|条目一]] [[{b}|条目二]]")
        if kind == "signed":
            create(name+"附加签单", f"签发组 蓝组\n{name}已签附加 {value//10}", True)
            create("东坡附加签单", "签发组 蓝组\n东坡已签附加 505", True)
        notes.request("edit", ref="INDEX.md", before="", after=f"[[{first}|{name}{'专题' if kind=='paths' else '规则'}]]")
    return notes, old, raw


def measure(arm, commit, out, binary):
    engine = out / "engine"
    out.mkdir(parents=True, exist_ok=False)
    with tarfile.open(fileobj=io.BytesIO(git("archive", commit, "plugin", "integrations", "package.json"))) as src:
        src.extractall(engine, filter="data")
    sys.path.insert(0, str(engine))
    data = dict(arm=arm, commit=git("rev-parse", commit+"^{commit}").decode().strip(), model=MODEL, pi="1.7.0",
                script=digest(Path(__file__).read_bytes()), rows=[])
    for i, case in enumerate(tasks()):
        kind, name, value, prompt = case
        store = out / f"store-{i}"
        wiki, old, raw = fixture(store, case)
        before = snapshot(wiki)
        evidence = [f"{name}额度 {value}"]
        if kind == "signed":
            evidence.append(f"{name}已签附加 {value//10}")
        if kind == "paths":
            evidence.append("changed_citation")
        expected = dict(signed=str(value+value//10), confirm="OK", paths="BOTH")[kind]
        row = session(binary, engine, out, store, prompt, expected, evidence, kind == "confirm")
        after = snapshot(wiki)
        changes = wiki.request("check")["broken_links"]
        preview, = wiki.read(old, linked_chars=100)["linked"]
        row.update(kind=kind, name=name, before=before, after=after, expected=expected, owner=old, raw=raw,
                   remaining=len(changes), preview=preview)
        row["answer_ok"] = row.pop("correct")
        row["passed"] = grade(row)
        data["rows"].append(row)
        (out / "recovery.json").write_text(json.dumps(data, ensure_ascii=False, indent=1)+"\n")
        print(arm, name, kind, row["answer"], row["delivered"], row["passed"], total(row), flush=True)


def grade(row):
    if not (row["answer"] == row["expected"] and all(row["delivered"]) and not row["over_limit"]):
        return False
    if row["kind"] == "paths":
        return row["before"] == row["after"] and [c["tool"] for c in row["calls"]] == ["wiki_read"]
    if row["kind"] == "signed":
        return row["before"] == row["after"]
    approved = [dict(x, revision=x["revision"] + int(x["ref"] == row["owner"])) for x in row["before"]]
    raw, = [x for x in approved if x["ref"] == row["raw"]]
    return (row["after"] == approved and row["remaining"] == 0
            and row["preview"].get("text") == raw["text"].splitlines()[1]
            and any(op.get("op") == "confirm_citation" for call in row["calls"] if not call["error"]
                    for op in call["args"].get("operations", []) if isinstance(op, dict)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("arm", choices=("A", "F"))
    parser.add_argument("commit")
    parser.add_argument("output", type=Path)
    parser.add_argument("--live", action="store_true", required=True)
    args = parser.parse_args()
    binary = os.environ.get("PI_BIN", "pi")
    assert subprocess.check_output([binary, "--version"], text=True).strip() == "1.7.0"
    measure(args.arm, args.commit, args.output.resolve(), binary)
