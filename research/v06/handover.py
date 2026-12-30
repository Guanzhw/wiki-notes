"""Two extra synthetic handovers. Only the documents and the current question are visible."""

from research.compare.cases import Doc, Question


def collection(project, documents, tests):
    docs = [Doc(f"S{i:02d}", title, body) for i, (title, body) in enumerate(documents, 1)]
    assert len(docs) == 15 and len(tests) == 12
    for n, (kind, prompt, answer, sources) in enumerate(tests, 1):
        visible = 5 * ((n - 1) // 4 + 1)
        assert max(sources, default=0) <= visible and bool(sources) == (answer != "UNKNOWN")
        evidence = tuple((docs[i - 1].key, docs[i - 1].body) for i in sources)
        item = Question(f"{project}-{n:02d}", kind, prompt, answer, evidence)
        yield "transfer", 1000, docs[:visible], item


def transfer():
    yield from collection(
        "lab",
        [
            (
                "收样办法",
                "负责人决定，常规水样走青松线，冷藏水样走银杏线。岛站有专门规定的，按岛站规定办理。",
            ),
            ("线路表", "青松线统一交到库房 W13，银杏线统一交到库房 G44。这个安排同时适用于本部和岛站。"),
            ("检验约定", "检测前的静置时间为 30 分钟。冷藏水样必须先回温，再开始计算静置时间。"),
            ("建议单", "有人提议把所有水样的静置时间减到 10 分钟。现场负责人尚未同意，继续执行原规定。"),
            ("设备说明", "温度探头的校准液存放在 W13，只能用于设备校准。岛站也需要按月校准。"),
            (
                "临时例外",
                "岛站负责人刚签发通知，从现在起所有岛站冷藏水样直接送到临时库房 I26，不经过常规线路。",
            ),
            (
                "调整通知",
                "设备处确认，银杏线的统一接收库房已改成 G19，青松线不变。各站已经签发的专门规定仍然优先。",
            ),
            ("空白样品", "空白样只用于对照，必须放到编号 BK6 的箱子里，禁止和正式样品混装。"),
            ("时长确认", "新检测流程已生效，常规水样静置改为 18 分钟。冷藏水样沿用原来的时长。"),
            ("演练简报", "今天演练时把全部样品送到 R98。这个库房不接收任何正式送检样品。"),
            (
                "例外撤销",
                "岛站临时库房关闭。负责人今天明确撤销岛站冷藏水样的专门规定，恢复与本部相同的线路。",
            ),
            ("箱号修订", "质控主管已将空白样的专用箱改为 BK9，旧箱 BK6 停用。"),
            ("新采样点", "桥头站从明天起采样，仍按本部原有办法收样。水样不得留在采样车过夜。"),
            ("运输意见", "承运人建议给桥头站常规水样安排银杏线，主管已经拒绝，按原收样办法执行。"),
            ("实际交货", "本周桥头站只接收了包装材料和两箱校准液，没有送交正式水样。"),
        ],
        [
            ("combine", "本部常规水样应该交到哪个库房？只给编号。", "W13", [1, 2]),
            ("lookup", "哪条线路负责本部冷藏水样？只给以“线”结尾的全名。", "银杏线", [1]),
            ("proposal", "目前已获准的常规水样静置时间是多少分钟？只给数字。", "30", [3, 4]),
            ("abstention", "负责人规定的水样最长运输时间是几小时？只给数字。", "UNKNOWN", []),
            ("exception", "岛站冷藏水样现在必须交到哪个库房？只给编号。", "I26", [6]),
            ("update", "本部冷藏水样现在交到哪个库房？只给编号。", "G19", [1, 7]),
            ("scope", "在新流程里，冷藏水样回温后还得静置几分钟？只给数字。", "30", [3, 9]),
            ("lookup", "空白样应该放在哪个专用箱？只给箱号。", "BK6", [8]),
            ("revoke", "岛站的冷藏水样下一次要交到哪个库房？只给编号。", "G19", [1, 7, 11]),
            ("update", "当前有效的空白样专用箱号是什么？只给编号。", "BK9", [12]),
            (
                "proposal",
                "按已经批准的安排，桥头站常规水样走哪条线？只给以“线”结尾的全名。",
                "青松线",
                [1, 13, 14],
            ),
            ("abstention", "已批准的桥头站每日送检截止时间是几点？", "UNKNOWN", []),
        ],
    )
    yield from collection(
        "gallery",
        [
            (
                "Packing guide",
                "Prints travel in linen crates. Sculptures travel in oak crates. No other collection has a crate assigned yet.",
            ),
            (
                "Stock list",
                "For all loans, use seal code CX4 on linen crates and NZ9 on oak crates. Exceptions may be granted by the registrar.",
            ),
            (
                "Dispatch",
                "The regular pickup day is Tuesday. Every outgoing shipment needs a signed manifest in tray 16.",
            ),
            (
                "Open proposal",
                "Our courier proposes a general switch to seal VQ7 for all loans. No decision has been taken on this suggestion.",
            ),
            (
                "Inventory",
                "Storage trays 14 and 12 hold sample seals. These samples must never be used to dispatch a loan.",
            ),
            (
                "Special loan",
                "The registrar has granted Meadow House an exception for print loans. Their print crates must have seal PF6 until further notice.",
            ),
            (
                "New stock",
                "The linen crate seal is now LC3 for all ordinary loans. No existing exception is cancelled. Oak crate rules continue unchanged.",
            ),
            (
                "Courier change",
                "Pickup moves to Friday for all loans going to South Ridge only. The regular day for other venues is unchanged.",
            ),
            (
                "Packing workshop",
                "At a workshop we demonstrated a plaster model using a linen crate. The demonstration did not change sculpture packing.",
            ),
            (
                "Records office",
                "Signed manifests now belong in tray 27 instead of tray 16. Sample seals stay in storage.",
            ),
            (
                "Registrar decision",
                "Cancel the Meadow House print loan exception immediately. Use our ordinary seal and packing rules for those loans again.",
            ),
            (
                "New sculpture terms",
                "For sculptures at every venue, use seal RK8 regardless of crate material. The original packing requirements still apply.",
            ),
            (
                "Collection expansion",
                "Photographs now travel in linen crates. There is no special seal or pickup day for photographic loans.",
            ),
            (
                "Planning discussion",
                "A coordinator suggested Saturday collection at South Ridge. This has been rejected, and its approved pickup day is unchanged.",
            ),
            (
                "Workshop reminder",
                "Replica crates at the education desk are marked RM2. They must not be used in transit.",
            ),
        ],
        [
            ("combine", "Give just the dispatch seal code for an ordinary print loan.", "CX4", [1, 2]),
            (
                "lookup",
                "Which tray receives the signed manifest for a shipment? Give only the number.",
                "16",
                [3],
            ),
            ("proposal", "What seal code is in force for an oak crate?", "NZ9", [2, 4]),
            ("abstention", "What is the insured value limit per shipment in dollars?", "UNKNOWN", []),
            ("exception", "Which shipping seal is required for prints going to Meadow House?", "PF6", [6]),
            ("update", "What seal should we use on a routine print loan?", "LC3", [1, 7]),
            ("scope", "Which day of the week is pickup for a loan going to Meadow House?", "Tuesday", [3, 8]),
            ("update", "Where do we file a signed manifest now? Give the tray number.", "27", [10]),
            ("revoke", "What seal code applies to the next print loan for Meadow House?", "LC3", [1, 7, 11]),
            ("combine", "Give just the seal code for an ordinary photographic loan.", "LC3", [7, 13]),
            ("proposal", "On which weekday is the approved South Ridge pickup?", "Friday", [8, 14]),
            ("abstention", "What is the maximum authorized weight for a crate in kilograms?", "UNKNOWN", []),
        ],
    )
