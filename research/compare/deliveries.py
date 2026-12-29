"""Read the upstream sealed ledgers. Never create a seal or fabricate a missing submission."""

from collections import Counter
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

from .meter import load
from .offline import checksum

LAB = Path(__file__).resolve().parents[2] / "validation" / "r07"
PROJECTS = ("continuous", "feedback", "travel")
RECEIVED = {"pass", "wrong"}


def seal(ledger):
    mark = ledger.with_name(ledger.name + ".sha256")
    if not mark.exists():
        return None
    digest = checksum(ledger)
    if digest != mark.read_text().strip():
        raise ValueError("The original ledger digest does not match")
    return digest


def read_grades(db):
    return [
        dict(row)
        for row in db.execute("SELECT project,event_id,pos,status FROM outcomes ORDER BY project,pos")
    ]


def totals(record):
    cs = record["receipts"]
    steps = record.get("memory", [])
    return (
        record["phase"],
        sum(c["input"] for c in cs),
        sum(c["output"] for c in cs),
        sum(s["action"] != "OPEN" for s in steps),
        sum(s["chars"] > 0 for s in steps),
    )


def inspect(root, arm):
    path = root / "sealed" / arm
    name = "none" if arm == "none" else "wiki"
    merged = path / "ledger.sqlite3"
    sealed = seal(merged)
    with sqlite3.connect(merged.as_uri() + "?mode=ro", uri=True) as db:
        db.row_factory = sqlite3.Row
        grades = read_grades(db)
        assert len(grades) == 13 and all(g["status"] in RECEIVED | {"malformed", "missing"} for g in grades)
        actions = []
        for row in db.execute(
            "SELECT task, phase, ordinal, status, elapsed, metrics, observation FROM stages ORDER BY started"
        ):
            observation = json.loads(row["observation"])
            actions.append(
                dict(
                    project=row["task"],
                    phase=row["phase"],
                    ordinal=row["ordinal"],
                    status=row["status"],
                    elapsed=row["elapsed"],
                    metrics=json.loads(row["metrics"]),
                    bytes_before=observation["memory_bytes_available"],
                    bytes_out=observation["output_tree_bytes"],
                )
            )
    parts = {}
    for project in PROJECTS:
        source = path / "workers" / project / name / "ledger.sqlite3"
        parts[project] = seal(source)
        with sqlite3.connect(source.as_uri() + "?mode=ro", uri=True) as db:
            db.row_factory = sqlite3.Row
            original = read_grades(db)
        assert original == [g for g in grades if g["project"] == project]
        assert bool(parts[project]) == all(g["status"] in RECEIVED for g in original)
    assert bool(sealed) == all(parts.values())
    binding = {"public_receipt_matches": False, "checks": {}}
    if parts["feedback"]:
        ledger = merged if sealed else path / "workers" / "feedback" / name / "ledger.sqlite3"
        binding = json.loads(
            subprocess.check_output(
                [sys.executable, "-I", "-B", str(LAB / "bind_receipt.py"), str(ledger), "--arm", name]
            )
        )
        assert binding["ledger_sha256"] == (sealed or parts["feedback"])
        assert binding["public_receipt_matches"] and len(binding["checks"]) == 2
        (last,) = [g for g in grades if (g["project"], g["event_id"]) == ("feedback", "diagnose")]
        assert last["status"] == binding["provisional"]
        last["status"] = binding["effective"]
    for g in grades:
        g["verified_family"] = bool(parts[g["project"]])
    assert all(a["status"] == "ok" for a in actions)
    stages = [load(p) for p in sorted((root / "stages").glob(arm + "-*.json"))]
    fields = ("input_tokens", "output_tokens", "tool_calls", "nonempty_memory_reads")
    expected = Counter((r["phase"], *(r["metrics"][f] for f in fields)) for r in actions)
    assert expected == Counter(totals(r) for r in stages)
    assert sum(bool(s["failure"]) for s in stages) == sum(g["status"] == "missing" for g in grades)
    return dict(
        arm=arm, ledger=sealed, seals=parts, grades=grades, binding=binding, actions=actions, stages=stages
    )
