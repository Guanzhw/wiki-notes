"""An exact ref query should not scan unrelated object metadata.
Primary: on the same physical store with 100 then 10,000 unrelated notes, keep
the scoped result byte-identical and reduce SQLite VM work by at least 90% at
10,000. Report timings, no live correctness loss allowed. No new index or cache.
"""


def cases(arm):
    for i, (topic, answer) in enumerate([("河段", "H13"), ("站点", "S77"), ("工序", "C92")]):
        body = "无关行\n" * 100 + f"核准编号 {answer}\n" + "其他\n" * 50
        notes = [("target", topic, body)]
        notes.extend((str(j), f"异地 {j}", f"核准编号 Z{j}") for j in range(120))
        yield dict(name=f"scope-{i}", notes=notes, index=f"[[{{target}}|{topic}]]",
                   turns=[(f"限定在索引中《{topic}》这个 ref 内做一次分组搜索，查核准编号，只答编号。",
                           answer, [f"核准编号 {answer}"])])
