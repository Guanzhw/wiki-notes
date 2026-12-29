"""One change in the notes: turn an archive code into a link to its evidence line.
A keeps the searchable code. B retains that label and adds a direct locator.
Use the standard decision rule. The gardener convention is assessed on prepared notes,
not on the probability of a model writing links spontaneously.
"""


def cases(arm):
    for i, (topic, code, quantity, value, distractor) in enumerate([
        ("残差分支消融", "FZ-013", "预热后统计的步数", "128", "384"),
        ("雾港退款", "HP-914", "跨月人工复核的限额", "731", "381"),
        ("低温对照", "QX-041", "夜间观察的分钟数", "47", "41"),
    ]):
        evidence = f"{quantity}为 {value}"
        label = code if arm == "A" else f"[[{{raw}}#L3|{code}]]"
        notes = [
            ("other", code + " 预案", f"已废止。{quantity}为 {distractor}", "source"),
            ("raw", code, f"复核通过\n旧值已撤回\n{evidence}。\n其他样本的{quantity}为 709。", "source"),
            ("topic", topic, f"最终批次，依据见 {label}。"),
        ]
        yield dict(name=f"citation-{i}", notes=notes, index=f"[[{{topic}}|{topic}]]",
                   turns=[(f"请核实{topic}最终批次的{quantity}。只输出数字。", value, [evidence])])
