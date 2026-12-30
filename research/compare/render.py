"""Build one self-contained, local HTML report. No remote resources or raw answer material."""

import argparse
import json
from pathlib import Path

from .offline import assemble


def render(out, tables, *, check_sample=False):
    fields = (
        "summary",
        "units",
        "discovery",
        "links",
        "targets",
        "pairs",
        "reuse",
        "index-cap",
        "budgets",
        "go-budgets",
        "compact",
        "literal",
        "trace",
        "repetitions",
        "sql-stability",
        "sql-totals",
        "sql-robustness",
        "sql-verification",
        "sql-budgets",
        "sensitivity",
        "local",
        "trajectory",
        "trajectory-high",
    )
    payload = {k: tables[k] for k in fields if k in tables}
    if check_sample:
        payload["foot"] = "内部排版检查 · 仅展示已完成的子样本"
    else:
        totals = next(row for row in tables["physical"] if row["experiment"] == "measured_total")
        payload["foot"] = (
            f"正式实测合计 {totals['calls']:,} 次生成回执 · {totals['tokens']:,} token · "
            f"余额扣费 ${totals['billed_usd']:.2f} · 套餐扣量折合 ${totals['plan_usd']:.4f} · "
            f"模型标价 ${totals['list_usd']:.4f} · 已去除共用回执的重复分配，未计路由校准"
        )
    source = Path(__file__).with_name("report.html").read_text()
    assert source.count("__STUDY_DATA__") == 1
    inline = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False).replace(
        "<", r"\u003c"
    )
    out.write_text(source.replace("__STUDY_DATA__", inline))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("evidence", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    tables, _ = assemble(args.evidence)
    render(args.out, tables)
