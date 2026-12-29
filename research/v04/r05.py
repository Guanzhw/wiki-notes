"""Reverse impact paths. Gate: return current shortest local paths to all
five affected pages in generated cyclic/diamond tests, no duplicates, no binary
scan, no mutating dependent conclusions. Compare real multi-hop coverage.
"""


def cases(arm):
    for i, material in enumerate(["苏浦批单", "砂岩试片", "预付条款"]):
        proof = f"执行组 {21+i}"
        notes = [("origin", material, "系数有变", "source"),
                 ("policy", "判断准则", "引用[[{origin}|原始条款]]。"),
                 ("work", "运行指南", f"{proof} 采用[[{{policy}}|判断准则]]。"),
                 ("noise", "备用指南", "执行组 74，无关。")]
        yield dict(name=f"impact-{i}", notes=notes, index=f"[[{{origin}}|{material}]]",
                   turns=[(f"《{material}》有变，请沿本地反向引用追两层，找出间接依赖它的执行组。"
                           "只答组号数字。", str(21+i), [proof])])
