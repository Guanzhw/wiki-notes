"""Guarding a binary source by version must not load the optional transcript."""

import gc
import json
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
import tracemalloc

from plugin import WikiNotes
from .engines import parent


def sample(prev, root, mib):
    w = WikiNotes(root, "lab")
    engines = prev(root, "lab"), w
    ref = w.request(
        "create", attachment={"filename": "file.bin", "base64": "MTIz"}, search_text="a" * (mib * 2**20)
    )["ref"]
    measures = {}
    for k, v in (("current", 1), ("conflict", 2)):
        for guard in (False, True):
            name = k + ("_both" if guard else "")
            checks = [dict(op="check_revision", ref=ref, expected_revision=v)]
            values = []
            for order in ([0, 1], [1, 0], [0, 1]):
                peak, reports = [None, None], []
                for i in order:
                    gc.collect()
                    tracemalloc.start()
                    try:
                        r = engines[i].batch(checks, expected_revision={ref: v} if guard else {})
                        peak[i] = tracemalloc.get_traced_memory()[1]
                    finally:
                        tracemalloc.stop()
                    reports.append(r)
                assert reports[0] == reports[1] and not r["committed"] and r["ok"] == (v == 1)
                assert r["items"][0]["revision"] == 1
                values.append(peak)
            measures[name] = values
    return measures


def validate(rows):
    assert set(rows) == {"1", "8"}
    for status in ("current", "conflict", "current_both", "conflict_both"):
        a, b = (rows[str(m)][status] for m in [1, 8])
        assert len(a) == len(b) == 3
        x, y = map(median, zip(*b, strict=True))
        assert y * 10 <= x
        assert y - median(row[1] for row in a) <= 100 * 1024


def run():
    rows = {}
    with parent("32e6f90") as prev:
        for mb in (1, 8):
            with TemporaryDirectory() as tmp:
                rows[str(mb)] = sample(prev, Path(tmp), mb)
    validate(rows)
    return rows


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
