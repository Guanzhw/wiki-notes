"""Direct and two-hop citations with the same documents, hit ranges, and per-group budgets."""

import json
from pathlib import Path
import tempfile

from plugin import WikiNotes
from .engines import parent


def size(*parts):
    return sum(len(json.dumps(part, ensure_ascii=False, separators=(",", ":"))) for part in parts)


def setup(w, relative):
    lines, terms, terms_of_use = [], [], []
    for i in range(8):
        key = f"Zone{i:02d}"
        regular = f"常温走 T{i:02d} 并保持密封。"
        special = f"只有冷藏时改为 R{i:02d}，到站复核。"
        src = w.request("create", kind="source", title=f"运输办法 {i}", text=f"原件\n{regular}\n{special}")[
            "ref"
        ]
        if relative:
            src = src.removeprefix("wiki://lab/")
        page = w.request(
            "create", title=f"运输说明 {i}", text=f"按温区确认交接。[[{src}#L2]] [[{src}#L3]]"
        )["ref"]
        lines.append(f"{key} 运输专题 [[{page}]]")
        terms.append(key)
        terms_of_use.extend([regular, special])
    w.request("edit", ref="INDEX", before="", after="\n".join(lines))
    return terms, terms_of_use


def scenario(previous, relative, cap):
    with tempfile.TemporaryDirectory() as tmp:
        old = previous(Path(tmp), "lab")
        terms, evidence = setup(old, relative)
        full = relative or cap >= 165
        expected = evidence if full else evidence[::2]
        new = WikiNotes(Path(tmp), "lab")
        query = dict(format="passages", ref="INDEX", queries=terms, limit=1, snippet_chars=20)
        link = dict(linked_chars=360, max_link_chars=cap)
        direct = query | link
        deep = direct | dict(link_depth=2)
        first = old.search(**direct)
        assert new.search(**direct) == first
        assert all(len(g["hits"][0]["linked"]) == 1 for g in first["groups"])
        assert all(s not in str(first) for s in evidence)
        starts = old.search(**query)
        lookup = dict(
            refs=[h["hits"][0]["match_ref"] for h in starts["groups"]],
            format="report",
            link_depth=2,
            **link,
        )
        separate = old.read(**lookup)
        answer = new.search(**deep)
        received = []
        for group, row in zip(answer["groups"], separate["items"], strict=True):
            (hit,) = group["hits"]
            assert hit["linked"] == row["linked"] and hit["links_truncated"] == (not full)
            rule = hit["linked"][0]
            assert len(rule["text"]) <= cap
            assert len(old.read(rule["ref"])["text"]) == (143 if relative else 165)
            assert [c["depth"] for c in hit["linked"]] == ([1, 2, 2] if full else [1, 2])
            assert sum(len(c["text"]) for c in hit["linked"]) <= 360
            received.extend(c["text"] for c in hit["linked"] if c["depth"] == 2)
        assert received == expected
        child = answer["groups"][0]["hits"][0]["linked"][1]
        new.request("edit", ref=child["ref"].partition("#")[0], before=evidence[0], after="变更后重核。")
        edited = new.search(**deep)
        linked = [c for g in edited["groups"] for c in g["hits"][0]["linked"]]
        assert [c["reason"] for c in linked if "error" in c] == ["changed_citation"]
        assert [c["text"] for c in linked if c["depth"] == 2 and "text" in c] == expected[1:]
        assert "变更后重核" not in str(edited)
        return dict(
            direct=dict(requests=1, facts=0, chars=size(direct, first)),
            read_after_search=dict(
                requests=2, facts=len(expected), chars=size(query, starts, lookup, separate)
            ),
            multihop=dict(requests=1, facts=len(received), chars=size(deep, answer)),
            after_edit=dict(warnings=1, facts=len(expected) - 1),
        )


def run():
    with parent("v0.5.12") as previous:
        return dict(
            absolute160=scenario(previous, False, 160),
            relative160=scenario(previous, True, 160),
            absolute165=scenario(previous, False, 165),
        )


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
