"""Offline paired size and evidence check, using only pilot questions."""
import json
from pathlib import Path
import re
import sys
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from research.go.live import archive
from research.go.longmem import materials, select


def compare(path):
    totals = dict(grouped=0, passages=0)
    hits, probes = 0, []
    for row in select(path):
        words = list(dict.fromkeys(re.findall(r"[a-z]+",row["question"].lower())))
        queries = sorted(words, key=len, reverse=True)[:3]
        with tempfile.TemporaryDirectory() as tmp:
            wiki,_ = archive(Path(tmp),materials(row)[0])
            lengths, details = {}, {}
            for fmt in totals:
                page = wiki.search(queries=queries,format=fmt,limit=5,snippet_chars=400)
                size = len(json.dumps(page,ensure_ascii=False,separators=(",",":")))
                totals[fmt] += size
                lengths[fmt] = size
                details[fmt] = [(group["query"],group["has_more"],
                                 [(h["match_ref"],h["line_range"],h["snippet"],h["truncated"]) for h in group["hits"]])
                                for group in page["groups"]]
            if details["grouped"] != details["passages"]:
                raise ValueError(row["question_id"])
            count = sum(len(g[2]) for g in details["passages"])
            hits += count
            probes.append(dict(id=row["question_id"],hits=count,**lengths))
    if not hits or totals["passages"]*100 > totals["grouped"]*80:
        raise ValueError(totals)
    return dict(**totals,hits=hits,probes=probes)


if __name__ == "__main__":
    print(json.dumps(compare(Path(sys.argv[1])),indent=1))
