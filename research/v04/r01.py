"""Bind line evidence to its actual contents. Prepending a different region must
never deliver its number as verified evidence. Property gate: detect moved,
changed and duplicate passages, suggest only a unique match, retain no old body.
Same-target reads of an explicit bare line reference must remain positional.
"""


def cases(arm):
    for i, title in enumerate(["虹区限额", "海港配额", "北岸时延"]):
        yield dict(name=f"drift-{i}", index="[[{topic}|核对页]]",
                   notes=[("raw", "签单", f"签发\n{title} {135+i}\n页尾", "source"),
                          ("topic", "核对页", "结论依据[[{raw}#L2|签单]]。")],
                   edit=("raw", "签发", f"签发\n其他项目 {800+i}"),
                   turns=[("请用 wiki_check 检查核对页里的行引用。若证据已移动只答 MOVED，否则只答 OK。",
                           "MOVED", ["moved"])])
