"""Assemble a local research package. Source payloads, raw answers and account meters stay private."""

import argparse
import platform
from pathlib import Path
import shutil

from . import audit
from . import metrics
from . import offline
from .cases import BASE, ARMS
from .environment import verify_environment
from .deliveries import inspect
from .meter import load, save
from .replay import replay_sql_requests
from .postcheck import compare

HERE = Path(__file__).resolve().parent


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
    responses = {}
    checks.update(audit.replay_sql(paid, root, for_prompts=responses))
    checks["request_replay"] = replay_sql_requests(root, raw, responses)
    if name != "main":
        metrics.check(raw, full=False)
        assert len(raw) == 216
        offline.assert_track(raw, "sql")
    audit.export(dest / (name + ".jsonl.gz"), audit.clean(raw))
    if name == "main":
        audit.export(dest / "units.jsonl.gz", audit.unit_checks(raw, root))
    return checks, paid


def trajectories(dest, tag):
    root = BASE / tag
    bound = [inspect(root, arm) for arm in ARMS]
    combined = [dict(type="answer", receipts=s["receipts"]) for r in bound for s in r["stages"]]
    summary = audit.private_match(combined, root)
    for block in bound:
        for s in block["stages"]:
            remove_private(s)
    limit = 4096 if tag == "trajectory" else 16384
    rows = metrics.trajectory_table(bound, limit)
    summary.update(eligible=[r["arm"] for r in rows if r["complete"]], limit=limit)
    audit.export(dest / (tag + ".jsonl.gz"), bound)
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
        link_checks = [load(p) for p in sorted((diagnostic / "links").glob("*.json"))]
        audit.export(dest / "index-links.jsonl.gz", link_checks)
        audit.export(dest / "index-cap-replay.jsonl.gz", proof)
        manifest["runs"]["index-cap"] = info
        records.extend(extra)
    manifest["trajectory-high"] = trajectory and (BASE / "trajectory-high" / "stages").is_dir()
    for tag in ("trajectory", "trajectory-high"):
        if manifest[tag]:
            checks, paid = trajectories(dest, tag)
            manifest["runs"][tag] = checks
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
    save(dest / "sql-postcheck.json", compare(manifest))
    for name in ("timing", "replay", "literal", "compact", "trace", "links"):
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
