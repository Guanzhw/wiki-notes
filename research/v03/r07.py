"""Trace impact in reverse without reading every referring page and attachment.
Primary scale property: a targeted backlink-only lookup reads zero bytes of
unrelated binaries and returns the same ordered edges as the old full check,
including citation line and current title. No loss in live accuracy. Report cost.
"""


def cases(arm):
    for i, topic in enumerate(["深港复核", "绿洲拨款", "立秋转运"]):
        notes = [("source", topic, "代码表改动即将生效。", "source")]
        names = []
        for j in range(5):
            title = f"服务 {j}"
            status = "执行" if (i + j) % 3 == 0 else "背景"
            if status == "执行":
                names.append(str(j))
            notes.append((str(j), title, f"编号 {j}\n{status}依据 [[{{source}}|约定]]。\n其他条款从略。"))
        yield dict(name=f"impact-{i}", notes=notes, index=f"[[{{source}}|{topic}]]",
                   turns=[(f"《{topic}》即将修改。只查反向引用，找出将它列为执行依据的服务，"
                           "排除背景依据。只答升序编号，英文逗号分隔。", ",".join(names), ["执行依据", "背景依据"])])
