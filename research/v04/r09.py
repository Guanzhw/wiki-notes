"""Eliminate repeated reads when importing many equal-length sources.
Gate: at least 95% fewer original body reads re-importing 35 existing texts
after 1,000 originals. Require exact bytes and reuse semantics in property tests.
Measure full search and reverse scans separately, no claim these are indexed.
"""


def cases(arm):
    for i in range(3):
        body = f"台架固件 L{i}，基准间隔 {515+i}。"
        notes = [(str(j), f"批单 {j}", f"台架固件 L{i}，基准间隔 {504+i+j}。", "source") for j in range(18)]
        yield dict(name=f"reuse-{i}", notes=notes, writes=[0],
                   turns=[(f"请调用一次 wiki_create 将「{body}」按文本 source 归档，正文逐字保留，不指定标题。"
                           "根据 created 判断是否复用，复用只答 REUSED，新建只答 NEW。", "REUSED", ['"created":false'])])


def grade(case, row):
    return (len(row["state"]) == 19 and all(r["revision"]==1 for r in row["state"])
            and any(c["tool"]=="wiki_create" and not c["error"]
                    and c["args"].get("text")==case["notes"][11][2] for c in row["calls"]))
