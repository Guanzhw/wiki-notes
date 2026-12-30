"""Read + edit a repeated INDEX template. Count request and response JSON."""

import json
from tempfile import TemporaryDirectory
from plugin import WikiNotes


def length(value):
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")))


def run(style):
    with TemporaryDirectory() as root:
        w = WikiNotes(root, "lab")
        src = w.request("create", kind="source", title="核准单", text="采用修订后的规则")["ref"]
        targets = [3, 11, 20]
        labels = [f"服务 {n:02d}" for n in range(1, 25)]
        status = "状态 待核实"
        prefix = "数据接口与外部协作边界见项目指南，变更前逐项核实。\n" * 10
        suffix = "\n交付前复核许可、适用范围和依据，保持目录与原件一致。" * 10
        sections = [f"## {name}\n{prefix}{status}{suffix}" for name in labels]
        text = "\n".join(sections)
        desired = sections.copy()
        edits = []
        for n in targets:
            new = f"状态 已确认 [[{src}|依据 {n}]]"
            name = labels[n - 1]
            desired[n - 1] = sections[n - 1].replace(status, new)
            if style == "scoped":
                edits.append(dict(section=name, before=status, after=new))
            elif style == "anchored":
                lead = f"## {name}\n{prefix}"
                edits.append(dict(before=lead + status, after=lead + new))
            else:
                edits.append(dict(before=status, after=new))

        w.request("edit", ref="INDEX.md", before="", after=text)
        request = dict(
            op="read", refs=[dict(ref="INDEX.md", section=labels[n - 1]) for n in targets], format="report"
        )
        if style == "whole":
            request["refs"] = ["INDEX.md"]
            edits = [dict(before=text, after="\n".join(desired))]
        response = w.request(**request)
        version = response["items"][0]["revision"]
        update = dict(op="edit", ref="INDEX.md", expected_revision=version, edits=edits)
        receipt = w.request(**update)
        after = w.read("INDEX.md")
        ok = not receipt.get("conflict")
        assert ok == (style != "unscoped")
        assert after["text"] == ("\n".join(desired) if ok else text)
        assert after["revision"] == version + ok
        return dict(
            ok=ok,
            version_delta=after["revision"] - version,
            read_chars=length(request) + length(response),
            edit_chars=length(update) + length(receipt),
            total=sum(map(length, [request, response, update, receipt])),
        )


if __name__ == "__main__":
    rows = {style: run(style) for style in ("unscoped", "whole", "anchored", "scoped")}
    assert rows["scoped"]["total"] * 2 < rows["whole"]["total"]
    print(json.dumps(rows, indent=2))
