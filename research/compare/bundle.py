"""Assemble a local research package. Source payloads, raw answers and account meters stay private."""

import argparse
import json
import platform
from pathlib import Path
import shutil
import subprocess
import sys

from . import audit
from . import metrics
from . import offline
from .cases import BASE, ARMS
from .environment import verify_environment
from .meter import load, save

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def remove_private(stage):
    for c in stage["receipts"]:
        c.pop("checks", None)
    return stage


def preparation_cost():
    receipts = [load(p)["receipt"] for p in sorted((BASE / "calibrate/private").glob("*.json"))]
    # Initial pre-harness JSON-only route check, transcribed from the service usage object.
    route_probe = BASE / "calibrate/initial-usage.json"
    if route_probe.exists():
        receipts.append(load(route_probe))
    return metrics.usage([dict(type="answer", receipts=receipts)])


def gather_run(name, dest):
    root = BASE / name
    raw = audit.data(root)
    sensitivity = name == "sensitivity"
    paid = [r for r in raw if not r.get("inherited")]
    if sensitivity:
        extras = [r for r in raw if r.get("inherited")]
        for q in extras:
            original = load(BASE / "main/records" / (q["key"] + "-write.json"))
            assert {k: v for k, v in q.items() if k != "inherited"} == original
    checks = audit.verify_rows(paid, root, full=name == "main")
    audit.private_match(paid, root, sealed=True)
    checks.update(audit.replay_sql(paid, root))
    if name != "main":
        metrics.check(raw, full=False)
        assert len(raw) == 216
        offline.assert_track(raw, "sql")
    audit.export(dest / (name + ".jsonl.gz"), audit.clean(raw))
    if name == "main":
        audit.export(dest / "units.jsonl.gz", audit.unit_checks(raw, root))
    return checks, paid


def trajectories(dest):
    root = BASE / "trajectory"
    bound = []
    combined = []
    for arm in ARMS:
        value = load(root / "audited" / (arm + ".json"))
        ledger = root / "sealed" / arm / "ledger.sqlite3"
        arm_flag = "none" if arm == "none" else "wiki"
        proof = subprocess.check_output(
            [
                sys.executable,
                "-I",
                "-B",
                str(ROOT / "validation/r07/bind_receipt.py"),
                str(ledger),
                "--arm",
                arm_flag,
            ]
        )
        assert json.loads(proof) == value["binding"]
        stages = [load(p) for p in sorted((root / "stages").glob(arm + "-*.json"))]
        combined.extend(dict(type="answer", receipts=s["receipts"]) for s in stages)
        bound.append(dict(**value, stages=stages))
    summary = audit.private_match(combined, root)
    for block in bound:
        for s in block["stages"]:
            remove_private(s)
    assert len(metrics.trajectory_table(bound)) == len(ARMS)
    audit.export(dest / "trajectory.jsonl.gz", bound)
    return summary, combined


def seal(directory):
    paths = sorted(p for p in directory.iterdir() if p.name != "SHA256SUMS" and p.is_file())
    (directory / "SHA256SUMS").write_text("".join(f"{offline.checksum(p)}  {p.name}\n" for p in paths))


def prepare(dest, repeats, trajectory, high):
    dest.mkdir(exist_ok=True, parents=True)
    records = []
    names = [f"sql-{n}" for n in range(2, repeats + 1)]
    manifest = dict(
        model="deepseek-v4.1-flash",
        alternative_model=False,
        repeat_sets=names,
        higher_limit=high,
        trajectory=trajectory,
        calibration=preparation_cost(),
        runs={},
        python=platform.python_version(),
        sqlite=__import__("sqlite3").sqlite_version,
        platform=platform.system(),
        machine=platform.machine(),
        environment=verify_environment(),
        oracle_checks=audit.verify_database(),
    )
    for run in ["main"] + names + (["sensitivity"] if high else []):
        print("validating", run, flush=True)
        checks, paid = gather_run(run, dest)
        manifest["runs"][run] = checks
        records.extend(paid)
    manifest["index_cutoffs"] = metrics.index_limit_count(records)
    diagnostic = BASE / "index-cap"
    manifest["index_cap"] = (diagnostic / "records").is_dir()
    if manifest["index_cap"]:
        extra = audit.data(diagnostic)
        info = audit.verify_rows(extra, root=diagnostic, full=False)
        audit.private_match(extra, diagnostic, sealed=True)
        proof = [load(p) for p in sorted((diagnostic / "replay").glob("*.json"))]
        metrics.index_cap_table(records, extra, proof)
        audit.export(dest / "index-cap.jsonl.gz", audit.clean(extra))
        audit.export(dest / "index-units.jsonl.gz", audit.unit_checks(extra, diagnostic))
        audit.export(dest / "index-cap-replay.jsonl.gz", proof)
        manifest["runs"]["index-cap"] = info
        records.extend(extra)
    if trajectory:
        checks, paid = trajectories(dest)
        manifest["runs"]["trajectory"] = checks
        records.extend(paid)
    manifest["physical"] = metrics.usage(records)
    manifest["sql_input_check"] = [load(f) for f in sorted((BASE / "main" / "input-check").glob("*.json"))]
    manifest["rejections"] = dict(
        audit.Counter(
            f"{x['stage']}-{x['error']}-{x['code']}"
            for r in records
            for c in metrics.calls(r)
            for x in c["retries"]
        )
    )
    save(dest / "audit.json", manifest)
    for name in ("timing", "replay", "literal", "compact", "trace"):
        rows = [load(f) for f in sorted((BASE / "main" / name).glob("*.json"))]
        if name == "timing":
            audit.check_scale([r for r in rows if "points" in r])
        audit.export(dest / (name + ".jsonl.gz"), rows)
    for f in ("offline.py", "metrics.py"):
        shutil.copyfile(HERE / f, dest / f)
    tables, verified = offline.assemble(dest)
    for name, rows in tables.items():
        (dest / (name + ".csv")).write_text(metrics.csv_text(rows))
    seal(dest)
    print(verified, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("destination", type=Path)
    parser.add_argument("--repeats", type=int, choices=range(1, 6), default=5)
    parser.add_argument("--skip-trajectory", action="store_true")
    parser.add_argument("--skip-high", action="store_true")
    args = parser.parse_args()
    prepare(args.destination, args.repeats, not args.skip_trajectory, not args.skip_high)
