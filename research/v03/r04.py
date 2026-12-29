"""Is bounded two-hop evidence worth exposing on top of one-hop evidence?
The intermediate page adds a real exception. Two-hop traversal must respect the
same total budget and never loop on back edges. Standard rule, exercised feature.
"""


def cases(arm):
    for i, (site, theme, field, regular, value) in enumerate([
        ("C17", "银杉", "退货费", 32, 51), ("E08", "雾山", "预留量", 75, 57), ("W93", "青花", "冲洗时间", 60, 42)
    ]):
        condition = f"{site}适用例外"
        evidence = f"核准值 {value}"
        notes = [("raw", f"签批 {i+50}", f"撤销值 {regular}\n{evidence}", "source"),
                 ("rules", "执行手册", f"常规值 {regular}。{condition}，参见[[{{raw}}#L2|最新核准档]]。"),
                 ("topic", theme, f"{field}按[[{{rules}}|执行手册]]中的站点范围处理。")]
        notes += [(str(j), f"业务 {j+5}", f"其他站点取 {700+j}。") for j in range(6)]
        yield dict(name=f"depth-{i}", notes=notes, index=f"[[{{topic}}|{theme}]]",
                   turns=[(f"从索引中的《{theme}》核实 {site} 的{field}。"
                           "尽量一次读取两层链接的依据，链接正文总预算 400 字。只答数字。",
                           str(value), [condition, evidence])])
