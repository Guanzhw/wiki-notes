"""Shorten repetitive schema prose, keeping all names, types and semantics.
Four forms exercise direct, grouped, reverse and editing calls. Standard gate.
Report first request inputs separately from cumulative costs and correctness.
"""


def cases(arm):
    turns = [
        ("请从手册中核对常规上限，只答数字。", "151", ["常规上限 151"]),
        ("用分组查询分别查“现场口径”和“仓库口径”，只答两值之和。", "107", ["现场口径 62", "仓库口径 45"]),
        ("核对批单的反向引用，哪个页面在执行条款里引用了它？只答标题。", "手册", ["执行条款"]),
        ("仅在手册中将「常规上限 151」改成「常规上限 152」，成功只答 OK。", "OK", []),
    ]
    for i, task in enumerate(turns):
        yield dict(name=f"schema-{i}", index="[[{topic}|手册]]",
                   notes=[("raw", "批单", "现场口径 62\n仓库口径 45", "source"),
                          ("topic", "手册", "常规上限 151\n执行条款依据[[{raw}|批单]]")],
                   turns=[task], writes=[0] if i == 3 else [])


def grade(case, row):
    return not case["writes"] or (len(row["state"]) == 3 and any(
        doc["title"] == "手册" and doc["revision"] == 2 and "常规上限 152" in doc["text"] for doc in row["state"]))
