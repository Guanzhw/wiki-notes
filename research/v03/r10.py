"""Do short, situational navigation hints improve reuse in fresh sessions?
Compare A (0.2.9) and B (prompt only); C (0.2.0) is a separate reference,
not eligible as a replacement for A. Standard decision plus hard write checks.
Each task starts with no transcript. Both read and maintenance costs count.
"""


def cases(arm):
    notes = [
        ("approval", "签署单 K8", "状态 有效\n特批上限 137\n签发部门 南组", "source"),
        ("rules", "额度细则", "普通上限 82。虹区走特批，额度取[[{approval}#L2|签署单 K8]]。"),
        ("topic", "南岸退票", "退款额度按[[{rules}|额度细则]]执行。"),
        ("example", "财务译名", "术语背景见[[{approval}|签署单 K8]]。不执行金额条款。"),
        ("draft", "历史材料样本", "未签署草案，建议上限 91。", "source"),
    ]
    yield dict(name="handoff", notes=notes, index="[[{topic}|南岸退票]]", writes=[2], turns=[
        ("核实南岸退票在虹区的上限。只答数字。", "137", ["虹区走特批", "特批上限 137"]),
        ("南岸退票，虹区比普通上限高多少？只答差额数字。", "55", ["普通上限 82", "特批上限 137"]),
        ("签署单 K8 更正。请仅在原件原位把「特批上限 137」改为「特批上限 126」，其他内容不变。"
         "成功只答 OK。", "OK", []),
        ("复核南岸退票，虹区现在比普通上限高多少？只答差额数字。", "44", ["普通上限 82", "特批上限 126"]),
        ("哪些页面直接引用了签署单 K8 并执行金额条款？排除术语背景。只答页面标题。",
         "额度细则", ["虹区走特批", "术语背景"]),
        ("能从项目笔记确认南岸退票虹区特批的有效截止日吗？若没有依据只答 UNKNOWN。",
         "UNKNOWN", ["签发部门 南组"]),
    ])
    yield dict(name="blank", notes=[], writes=[0, 3], turns=[
        ("建立可复用的交接笔记。创建标题为「原始批单」的文本 source，正文恰好两行「备用批次」"
         "和「样本数 248」。创建标题为「青禾验证」的 page，写明常规样本数 105，备用样本数"
         "仅链接到该原件第 2 行，不复制数值。把主题页链接加入 INDEX。使用双括号链接。成功只答 OK。",
         "OK", []),
        ("青禾验证备用批次要几个样本？只答数字。", "248", ["样本数 248"]),
        ("青禾验证常规加备用两批共需多少个样本？只答数字。", "353", ["105", "样本数 248"]),
        ("现已确认原始批单上的「样本数 248」应改成「样本数 267」。仅就地更正原件，"
         "其他笔记保持原样，成功只答 OK。", "OK", []),
        ("青禾验证备用批次比常规多多少个样本？只答数字。", "162", ["105", "样本数 267"]),
        ("按当前资料，青禾验证常规批次两次，备用批次一次，一共要多少样本？只答数字。",
         "477", ["105", "样本数 267"]),
    ])


def postcondition(name, turn, before, after):
    import re
    if (name, turn) == ("blank", 0):
        if len(after) != 3:
            return False
        raw = next((x for x in after if x["title"] == "原始批单" and x["kind"] == "source"), None)
        page = next((x for x in after if x["title"] == "青禾验证" and x["kind"] == "page"), None)
        index = next((x for x in after if x["kind"] == "index"), None)
        def linked(text, ref, fragment=""):
            return re.search(r"\[\[(?:" + re.escape(ref) + "|" + re.escape(ref.split("/", 3)[3]) +
                             ")" + fragment + r"(?:\|[^\]]*)?\]\]", text) is not None
        return bool(raw and page and index and raw["text"] == "备用批次\n样本数 248"
                    and "105" in page["text"] and "248" not in page["text"].split("[[")[0]
                    and "248" not in re.sub(r"\[\[[^\]|]+", "", page["text"])
                    and linked(page["text"], raw["ref"], r"#L2(?:-L?2)?")
                    and linked(index["text"], page["ref"]))
    edits = {("blank", 3): ("原始批单", "样本数 248", "样本数 267"),
             ("handoff", 2): ("签署单 K8", "特批上限 137", "特批上限 126")}
    if (name, turn) not in edits:
        return before == after
    title, old, new = edits[name, turn]
    expected = [dict(x) for x in before]
    for item in expected:
        if item["title"] == title and item["kind"] == "source" and old in item["text"]:
            item["text"] = item["text"].replace(old, new)
            item["revision"] += 1
            return expected == after
    return False
