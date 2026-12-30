"""Run on the parent and candidate with the same requested selections."""
import json
from tempfile import TemporaryDirectory

from plugin import WikiNotes


def measure(wiki, refs, facts, **limits):
    rows = wiki.read(refs=refs, format="report", **limits)["items"]
    raw = [item["text"] for item in rows]
    sent = "".join(raw)[:2000]
    return {
        "returned": sum(map(len, raw)), "usable": len(sent),
        "sizes": list(map(len, raw)), "facts": sum(fact in sent for fact in facts)
    }


def run(shared=True):
    facts = [f"第{i}份，通行口令为 KEY-{i}。" for i in range(8)]
    with TemporaryDirectory() as root:
        wiki = WikiNotes(root, "lab")
        refs = []
        for length, fact in zip([6000, 4000, 70, 3000, 90, 5000, 5500, 60], facts, strict=True):
            body = ("引" * min(150, length // 2) + fact).ljust(length, "余")
            refs.append(wiki.request("create", kind="source", text=body)["ref"])
        rows = dict(sequential=measure(wiki, refs, facts), per_item=measure(wiki, refs, facts, max_chars=250))
        if shared:
            rows["shared"] = measure(wiki, refs, facts, total_chars=2000)
            lengths = rows["shared"]["sizes"]
            assert rows["shared"]["returned"] == 2000 and rows["shared"]["facts"] == 8
            assert max(lengths) - min(n for n in lengths if n >= 250) <= 1
        return rows


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
