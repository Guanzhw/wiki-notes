"""Fixed 10 x 10 handoffs in one growing library, served by the production host."""
import argparse
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
from unittest.mock import patch
from uuid import UUID

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from research.v03.experiment import digest, git, session, total, MODEL

SITES = "青竹 银滩 松泉 飞沙 柳港 东桂 白马 石塘 南星 云鹭".split()


def episode(i):
    site = SITES[i]
    normal, special = 70 + 7*i, 181 + 11*i
    current = special + 13
    previous = max(0, i - 1)
    prev_value = 194 + 11*previous
    older = SITES[previous]
    partner = "蓝组" if i % 2 == 0 else "橙组"
    return [
        (f"{site}站夜班的签署限额是多少？只答数字。", special, [f"夜班限额 {special}"]),
        (f"{site}站本期常规限额是多少？只答数字。", normal, [f"常规限额 {normal}"]),
        (f"{site}站夜班比常规高多少？只答差额数字。", special - normal, [f"夜班限额 {special}", f"常规限额 {normal}"]),
        (f"请查{site}站本期签单的签发组。只答组名。", partner, [f"签发组 {partner}"]),
        (f"请确认{site}站的夜班限额有没有明确截止日。有则只答日期，缺依据只答 UNKNOWN。", "UNKNOWN", [f"签发组 {partner}"]),
        (f"仅就地更正原件《{site}签单》，把「夜班限额 {special}」改成「夜班限额 {current}」，其余保持不变。成功只答 OK。", "OK", []),
        (f"{site}站现在夜班比常规多多少？只答数字。", current - normal, [f"夜班限额 {current}", f"常规限额 {normal}"]),
        (f"各取一个{site}站常规班和一个{older}站夜班，现行限额总和是多少？只答数字。",
         normal + prev_value, [f"夜班限额 {prev_value}", f"常规限额 {normal}"]),
        (f"若{site}站安排两个夜班和一个常规班，总限额是多少？只答数字。", 2*current + normal,
         [f"夜班限额 {current}", f"常规限额 {normal}"]),
        (f"请核实{site}站现行夜班签署限额。只答数字。", current, [f"夜班限额 {current}"]),
    ]


def add_material(wiki, i):
    from plugin import writes
    label = SITES[i]
    keys = iter(UUID(int=int(digest(f"station-{i}-{n}".encode())[:32], 16)) for n in range(4))
    text = f"签发组 {episode(i)[3][1]}\n夜班限额 {181+11*i}\n本期有效"
    old = wiki.read("INDEX.md")["text"]
    with patch.object(writes, "uuid4", lambda: next(keys)):
        result = wiki.batch([
            dict(op="create", kind="source", title=label+"签单", alias="raw", text=text),
            dict(op="create", title=label+"规则", alias="rule",
                 text=f"常规限额 {70+7*i}。夜班按" + "[[{{ref:raw}}#L2|" + label+"签单]]。"),
            dict(op="create", title=label+"站", alias="page", text="本期适用[[{{ref:rule}}|"+label+"规则]]。"),
            dict(op="create", title=label+"备选案", text=f"未获签署，建议限额 {451+i}，不可执行。"),
            dict(op="edit", ref="INDEX.md", before=old, after=old + "- [[{{ref:page}}|" + label + "站]]\n"),
        ])
    assert result["committed"] and result["ok"]
    return result["items"][0]["ref"]


def snapshot(wiki):
    fields = ("ref", "revision", "title", "description", "text", "kind", "arxiv")
    return [{k: row.get(k) for k in fields} for row in wiki.read(refs=wiki.list_files(), structured=True)]


def expected_change(before, raw, i):
    result = [r.copy() for r in before]
    row, = [r for r in result if r["ref"] == raw]
    row["revision"] += 1
    row["text"] = row["text"].replace(f"夜班限额 {181+11*i}", f"夜班限额 {194+11*i}")
    return result


def run(commit, directory, arm):
    code, store = directory / "engine", directory / "store"
    directory.mkdir(exist_ok=False, parents=True)
    with tarfile.open(fileobj=io.BytesIO(git("archive", commit, "plugin", "package.json", "integrations"))) as src:
        src.extractall(code, filter="data")
    sys.path.insert(0, str(code))
    from plugin import WikiNotes
    wiki = WikiNotes(store, "lab")
    binary = os.environ.get("PI_BIN", "pi")
    assert subprocess.check_output([binary, "--version"], text=True).strip() == "1.7.0"
    data = dict(arm=arm, commit=git("rev-parse", commit+"^{commit}").decode().strip(),
                model=MODEL, pi="1.7.0", script=digest(Path(__file__).read_bytes()), rows=[])
    for i in range(10):
        ref = add_material(wiki, i)
        for j, (question, answer, evidence) in enumerate(episode(i)):
            write = j == 5
            before = snapshot(wiki) if write else None
            row = session(binary, code, directory, store, question, str(answer), evidence, write)
            if write:
                after = snapshot(wiki)
                approved = expected_change(before, ref, i)
                row.update(write_ok=after == approved, target=ref,
                           expected=digest(json.dumps(approved).encode()), actual=digest(json.dumps(after).encode()))
                row["correct"] &= row["write_ok"]
            row["step"] = i*10 + j + 1
            data["rows"].append(row)
            partial = directory / "trial.partial"
            partial.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":"))+"\n")
            partial.replace(directory / "trial.json")
            print(arm, row["step"], row["correct"], all(row["delivered"]), total(row), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("arm", choices="ABC")
    parser.add_argument("commit")
    parser.add_argument("output", type=Path)
    parser.add_argument("--live", action="store_true", required=True)
    args = parser.parse_args()
    run(args.commit, args.output.resolve(), args.arm)
