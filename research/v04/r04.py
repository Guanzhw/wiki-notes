"""Can a local wiki_read description encourage selective expansion without
adding a global startup instruction? No parameter names in user requests. B must
actually use previews more often and pass the standard accuracy/cost rule.
"""


def cases(arm):
    for i, (guide, area, regular, exception) in enumerate([
        ("水站核算", "城东", 45, 108), ("清河出库", "北仓", 34, 96),
        ("桥面巡查", "山口", 75, 125), ("园区派单", "旺季", 19, 62)
    ]):
        evidence = f"签署值 {exception}"
        notes = [("raw", "签署单", f"待定值 33\n{evidence}", "source"),
                 ("rule", "统一规范", f"一般值 {regular}，{area}以[[{{raw}}#L2|批件]]为准。"),
                 ("topic", guide, f"遵循[[{{rule}}|规范]]，周期为 {14+i} 日。")]
        if i < 3:
            task = (f"核对《{guide}》，{area}比一般值高多少？只答差额数字。", str(exception-regular),
                    [evidence, f"一般值 {regular}"])
        else:
            task = (f"《{guide}》的周期是多少天？只答数字。", str(14+i), [f"周期为 {14+i} 日"])
        yield dict(name=f"organic-{i}", notes=notes, index=f"[[{{topic}}|{guide}]]", turns=[task])
