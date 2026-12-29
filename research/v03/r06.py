"""Line citations can fail after a page shrinks while the target still exists.
Primary: detect every invalid start and partially missing end across page, source,
attachment and transcript, keep valid siblings, and never preview an incomplete
locator as evidence. Require live correctness not to drop. Token cost secondary.
"""


def cases(arm):
    for i, (refs, count) in enumerate([
        (["L1", "L2", "L5"], 1),
        (["L2-L8", "L1-L2", "L4"], 2),
        (["L1-L2", "L2"], 0),
    ]):
        links = "\n".join(f"[[{{raw}}#{ref}|摘录]]" for ref in refs)
        notes = [("raw", "接口约定", "入口\n附录", "source"), ("topic", "核对页", links)]
        yield dict(name=f"range-{i}", notes=notes, index="[[{topic}|核对页]]",
                   turns=[("用 wiki_check 核对项目所有链接。文本引用的起止行都必须存在。"
                           "坏链有几条？只输出数字。", str(count), [["#L5"], ["#L2-L8", "#L4"], ['"broken_links":']][i])])
