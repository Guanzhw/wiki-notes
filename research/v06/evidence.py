"""Whole-question retrieval without generation. Public, previously used development tasks only."""

from collections import Counter
import json
from pathlib import Path
from statistics import median
import tempfile

from plugin.relevance import words


def development():
    from research.compare.cases import PROFILES, handover, long_case, select_lme
    for i in range(len(PROFILES)):
        docs = []
        for arrived, questions in handover(i):
            docs.extend(arrived)
            for item in questions:
                yield "engineering", 1000, docs.copy(), item
    for row in select_lme():
        docs, (item,) = long_case(row)
        yield "long", 3000, docs, item


def overlap(docs, question):
    vocabulary = set(words(question))
    matches = []
    for doc in docs:
        for i, line in enumerate(doc.text.splitlines(), 1):
            count = len(vocabulary.intersection(words(line)))
            if count:
                matches.append((count, f"{doc.key}#L{i} · {line[:600]}"))
    matches.sort(key=lambda row: row[0], reverse=True)
    return "\n".join(line for _, line in matches[:8])


def rank(s, question):
    page = s.db.search(question, match="terms", format="passages", limit=8, snippet_chars=600)
    return "\n".join(s.alias(h["match_ref"] + " · " + h["snippet"]) for h in page["groups"][0]["hits"])


def stats(text, item):
    shown = [line in text for key, line in item.evidence]
    return dict(count=sum(shown), complete=all(shown) if shown else None, chars=len(text))


def collect():
    from research.compare.stores import Store
    from research.compare.latency import timed
    for track, cap, docs, item in development():
        with tempfile.TemporaryDirectory() as tmp:
            s, raw = (Store(arm, Path(tmp) / arm) for arm in ("notes", "raw"))
            for store in (s, raw):
                store.archive(docs)
            row = dict(track=track, id=item.key, required=len(item.evidence))
            for name, fn, arguments in [
                ("literal", s.search, [item.ask]),
                ("overlap", overlap, [docs, item.ask]),
                ("fts5", raw.search, [item.ask]),
                ("terms", rank, [s, item.ask]),
            ]:
                text, cost = timed(fn, *arguments)
                row[name] = {**stats(text[:cap], item), "us": round(cost["wall_us"])}
            raw.close()
            s.close()
            yield row


def summary(rows):
    totals = Counter()
    table = {}
    for track in ("engineering", "long"):
        selected = [r for r in rows if r["track"] == track]
        part = dict(
            questions=sum(bool(r["required"]) for r in selected),
            originals=sum(r["required"] for r in selected),
        )
        for name in ("literal", "overlap", "fts5", "terms"):
            values = [r[name] for r in selected]
            complete = sum(r["complete"] is True for r in values)
            totals[name] += complete
            part[name] = dict(
                complete=complete,
                shown=sum(r["count"] for r in values),
                median_ms=median(r["us"] for r in values) / 1000,
            )
        table[track] = part
    assert table["engineering"]["questions"] == 40 and table["long"]["questions"] == 16
    table["passed"] = (
        table["engineering"]["terms"]["complete"] >= 18
        and table["long"]["terms"]["complete"] >= 5
        and totals["terms"] > totals["overlap"]
    )
    return table


if __name__ == "__main__":
    rows = list(collect())
    print(json.dumps(dict(summary=summary(rows), rows=rows), indent=2))
