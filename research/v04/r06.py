"""Does letting grouped hits carry linked evidence remove extra reads?
Standard decision with successful use required. Test questions name the desire
to combine work but no argument names. Local direct citations, group budget.
"""


def cases(arm):
    for i, label in enumerate(("返港条件", "霜冻限制", "月末结算")):
        fact = f"核准值 {386+i}"
        notes = [("raw", f"审批 {i}", f"未签署草案 712\n{fact}", "source"),
                 ("guide", "工作手册", f"摘要\n{label}见[[{{raw}}#L2|定稿]]。")]
        notes.extend((str(j), f"资料 {j}", f"参考值 {448+j}") for j in range(6))
        yield dict(name=f"search-{i}", notes=notes, turns=[
            (f"用分组搜索查「{label}」，若支持请在搜索时一并取回该行链接的至多 200 字依据。"
             "核准值是多少？只答数字。", str(386+i), [fact])])
