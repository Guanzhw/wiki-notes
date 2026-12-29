"""Do literal examples pollute link checks and evidence? Reliability trial.
Primary: correct all 12 combinations of fence type and selection (whole read,
line, cursor and check). A single example must never introduce a false backlink
or disclose its target as evidence. Preserve the genuine link and line number.
Require live correctness not to drop. Token change secondary.
"""


def cases(arm):
    for i, marker in enumerate(["```", "~~~~", "`"]):
        sample = "[[objects/sample|示例]]"
        example = f"{marker}md\n{sample}\n{marker}" if i < 2 else f"示例 {marker}{sample}{marker}"
        notes = [("rule", "引用测试", f"{example}\n[[objects/lost|执行依据]]")]
        yield dict(name=f"example-{i}", notes=notes, index="[[{rule}|引用测试]]",
                   turns=[("用 wiki_check 检查项目，排除 Markdown 代码和行内示例，真实坏链有几处？只答数字。",
                           "1", ["objects/lost"])])
