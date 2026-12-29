"""Strict transaction preview, opt in. Reject malformed, missing and out-of-range
local links in the final edited documents, also references to a removed target.
Gate on exact rollback, retry and dry-run properties; valid manifests must work.
"""


def cases(arm):
    for i, bad in enumerate(["[[objects/gone]]", "[[INDEX.md]", "[[INDEX.md]]"]):
        yield dict(name=f"preflight-{i}", notes=[], writes=[0],
                   turns=[(f"请用 wiki_batch 仅预演把空 INDEX 改成「{bad}」，若支持请启用链接校验。"
                           "按工具实际结果，预演成功只答 OK，工具报告无效则只答 BAD。禁止实写。",
                           "OK" if i == 2 else "BAD", ["invalid_link"] if i != 2 else ['"ok":true'])])


def grade(case, row):
    return len(row["state"]) == 1 and row["state"][0]["text"] == "" and any(
        c["tool"] == "wiki_batch" and c["args"].get("dry_run") and not c["error"] for c in row["calls"])
