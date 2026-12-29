"""Can grouped search keep long matching lines out of the model prompt?
A has full grouped hits. B exposes an optional per-hit excerpt around the first
match without changing ranking or readback. Standard rule and actual use required.
"""


def cases(arm):
    for i, (keyword, answer) in enumerate([("焦糖系数", "K-391"), ("结算区域", "D-502"), ("河口编号", "C-264")]):
        evidence = f"{keyword}={answer}"
        line = ("航站记录,正常,已确认|" * (112 + i)) + evidence + ("|低优先级,无附注" * 97)
        notes = [("body", "现场记录", "正文\n" + line + "\n尾页", "source")]
        yield dict(name=f"wide-{i}", notes=notes,
                   turns=[(f"请用分组搜索找到「{keyword}」的取值。若支持，将命中摘要限制在 60 字以内。"
                           "只答该代码，保留连字符。", answer, [evidence])])
