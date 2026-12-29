"""Does describing literal query semantics and ref identity reduce failed probes?
Only tool descriptions change. Standard token rule. Sample three independent projects.
"""


def cases(arm):
    for i, (word, method, value, other) in enumerate([
        ("飞燕", "雨天延迟", "82", "53"), ("石杉", "现场阈值", "246", "217"), ("海角", "临时配额", "930", "390")
    ]):
        fact = f"仅南区，{method}取 {value}"
        notes = [("true", word + "手册", fact + "。北区另行通知。"),
                 ("other", word + "计划", f"预案，{method}取 {other}，已撤销。")]
        notes += [(str(j), f"分部 {j}", f"与{word}无关。") for j in range(9)]
        yield dict(name=f"literal-{i}", notes=notes,
                   turns=[(f"核实{word}手册对南区的{method}规定的是多少？只输出数字。", value, [fact])])
