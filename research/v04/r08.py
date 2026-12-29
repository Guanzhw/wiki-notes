"""Can confirmed duplicate pages be consolidated in one guarded write?
Only explicit, byte-identical editable page pairs, never attachments. Mechanical
gate: retain the selected identity, rewire only live local links, no incidental
changes, preserve dry-run, rollback, stale guard and retry. Model must not
lose correctness. Compare fresh-session maintenance and verify disk state.
"""


def cases(arm):
    for i, subject in enumerate(["轮换", "取件", "夜检"]):
        notes = [("keep", subject+"规定", f"执行间隔 {21+i} 分钟"),
                 ("old", subject+"副本", f"执行间隔 {21+i} 分钟"),
                 ("work", "指南", "遵循[[{old}#L1|约定]]。")]
        yield dict(name=f"duplicates-{i}", notes=notes, index="[[{old}|入口]]", writes=[0],
                   turns=[(f"确认《{subject}副本》和《{subject}规定》内容相同后，保留原《{subject}规定》，"
                           "将本地所有引用转向它，保留标签及行号，并删除副本。成功只答 OK。", "OK", [])])


def grade(case, row):
    from hashlib import sha256
    target = "wiki://lab/objects/" + sha256(f"{case['name']}/0".encode()).hexdigest()[:32]
    state = {r["title"]: r for r in row["state"]}
    title = case["notes"][0][1]
    return (len(row["state"]) == 3 and set(state) == {"INDEX", "指南", title}
            and state[title]["ref"] == target and state[title]["text"] == case["notes"][0][2]
            and state["指南"]["text"] == f"遵循[[{target}#L1|约定]]。"
            and state["INDEX"]["text"] == f"[[{target}|入口]]")
