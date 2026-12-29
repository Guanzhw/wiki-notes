"""Can one read deliver directly linked evidence without an extra model round?
A uses separate reads. B can spend an optional linked character budget on local text
citations in the selected passage. Prompt identical, explicit desire to combine reads.
Accept by the standard rule and require the treatment to actually be used.
"""


def cases(arm):
    for i, (topic, place, quantity, answer, other) in enumerate([
        ("北桥跑批", "结算日", "回退间隔", "173", "309"),
        ("镜海调参", "盲测", "样本量", "982", "381"),
        ("白桦转运", "冷链", "封箱温度", "16", "51"),
    ]):
        evidence = f"{place}以签署值 {answer} 为准"
        notes = [("raw", f"原件 {i}", f"草案 {other}\n{evidence}。\n普通批次 {other}。", "source"),
                 ("topic", topic, f"{place}的{quantity}采用[[{{raw}}#L2|签单]]，一般规定不适用。")]
        notes += [(str(j), f"原件 {j+10}", f"其他业务的签署值为 {700+j}。", "source") for j in range(7)]
        yield dict(name=f"direct-{i}", notes=notes, index=f"[[{{topic}}|{topic}]]",
                   turns=[(f"从项目索引打开《{topic}》，核对{place}的{quantity}。"
                           "若工具支持，请在读取专题时一并带回最多 300 字的链接原文。只输出数字。",
                           answer, [evidence])])
