"""Render a single portable report from the public benchmark data. No client library required."""

import argparse
import csv
import json
from pathlib import Path

from . import report, verify

TEMPLATE = Path(__file__).with_name("web")
STUDIES = ("dev", "sealed", "navigation", "sql")


def cases(folder, studies=STUDIES):
    out = {}
    for study in studies:
        name = "qa" if study in ("sealed", "dev") else study
        with (folder / (study + ".csv")).open(encoding="utf8", newline="") as stream:
            rows = csv.reader(stream)
            fields = next(rows)
            table = out.setdefault(name, {"columns": fields, "rows": []})
            assert fields == table["columns"]
            table["rows"].extend(rows)
    return out


def feature_data(folder):
    def get(name):
        return verify.load(folder, name)

    features = {
        name: get(name)
        for name in (
            "budget",
            "changes",
            "cursors",
            "sections",
            "links",
            "titles",
            "jump",
            "linked-search",
            "scan-final",
            "incremental",
            "contention",
            "window-parity",
        )
    }
    features.update(
        rank=get("rank-c")["metrics"],
        focus=get("focus-window")["matches"],
        retained=get("retained-b")["summary"]["results"],
        scope={k: v for k, v in get("scope").items() if k != "paired_ns"},
        columns=get("columns-a")["summary"]["results"],
        prefix=get("prefix-b")["summary"]["results"],
        transcripts=get("transcript-e")["summary"]["aggregate"],
        evidenceGuard=get("guarded-evidence"),
        impact=get("impact")["median_ms"],
        evidence=get("evidence-b")["summary"],
    )
    return features


def payload(folder):
    def get(name):
        return verify.load(folder, name)

    tables = cases(folder, (*STUDIES, "local"))
    reports = {study: get(study) for study in (*STUDIES, "local")}
    audit = get("sql-audit")
    final = get("sql-replay")
    # Only aggregate reproducibility information is needed in the portable report.
    checks = dict(
        grades=audit["grading"]["grades"],
        observations=audit["grading"]["observations"],
        changes=len(audit["observations"]),
        prompts=audit["prompts"],
        changed=audit["mismatched_prompts"],
        sensitivity=audit["excluding_any_variation"],
        extra_timeouts=sum(row["kind"] == "timeout" for row in final["observations"]),
        final_changed=final["mismatched_prompts"],
        final_actions=final["memory_actions"],
        final_sensitivity=final["excluding_any_variation"],
    )
    features = feature_data(folder)
    details = []
    for row in report.read_rows(folder, "navigation"):
        details.append({"id": row["id"], "arm": row["arm"], "sources": row["opening"]["selected"]})
    earlier = folder / "v0.5.18"
    prior = dict(report=verify.load(earlier, "local"), table=cases(earlier, ("local",))["local"])
    return dict(
        tables=tables, reports=reports, audit=checks, features=features, selected=details, prior=prior
    )


def render(data):
    body = (TEMPLATE / "template.html").read_text(encoding="utf8")
    contents = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False).replace(
        "<", r"\u003c"
    )
    for token, value in (
        ("STYLE", (TEMPLATE / "style.css").read_text(encoding="utf8")),
        ("SCRIPT", (TEMPLATE / "report.js").read_text(encoding="utf8")),
        ("PAYLOAD", contents),
    ):
        marker = "<!--" + token + "-->"
        assert body.count(marker) == 1
        body = body.replace(marker, value)
    return body


def main():
    if not __debug__:
        raise SystemExit("Verification requires assertions")
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path, nargs="?", default=verify.ROOT / "report.html")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    verify.gates(verify.ROOT)
    verify.answers(verify.ROOT, STUDIES)
    data = render(payload(verify.ROOT)).encode("utf8")
    if args.check:
        assert args.out.read_bytes() == data
        print("Verified", args.out)
    else:
        args.out.write_bytes(data)
        print(args.out)


if __name__ == "__main__":
    main()
