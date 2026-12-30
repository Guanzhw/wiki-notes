"""Separate requests for current pages and metadata from actual transcript lookups."""

import json
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

from plugin import WikiNotes
from .engines import parent
from .transcript_cost import run_pair

FILTERED = ("focus", "metadata", "page", "excluded")
FULL = ("large", "small")


def fixture(source, count, size):
    source.request("create", text="simple helpful")
    for i in range(count):
        prefix = f"other {i}\n"
        item = source.request(
            "create",
            title=f"archive {i}",
            attachment=dict(filename="source.txt", base64="YWJjCmRlZg=="),
            search_text=prefix + "x" * (size - len(prefix)),
        )
        assert item["extraction_status"] == "ready"


def measure():
    def search(w):
        return w.search("other", format="grouped", snippet_chars=40, limit=100)

    tasks = dict(
        focus=lambda w: w.prepare("test", "simple", focus_chars=800),
        metadata=lambda w: w.search("archive", attachments="metadata", format="grouped"),
        page=lambda w: w.search("simple", kind="page", format="grouped"),
        excluded=lambda w: w.search("absent", title="absent", format="grouped"),
        large=search,
    )
    samples = {}
    with parent("v0.5.19") as previous:
        for count, size in [(1, 8 * 2**20), (64, 1024)]:
            with TemporaryDirectory() as tmp:
                engines = previous(Path(tmp), "lab"), WikiNotes(Path(tmp), "lab")
                fixture(engines[0], count, size)
                hits = search(engines[0])["groups"][0]["hits"]
                assert len(hits) == count
                assert all(h["field"] == "search_text" and h["line_range"] == [1, 1] for h in hits)
                for name, task in (tasks if count == 1 else dict(small=search)).items():
                    for i in range(2):
                        run_pair(engines, [task], i)
                    samples[name] = dict(
                        ns=[run_pair(engines, [task], i) for i in range(9)],
                        peak=[run_pair(engines, [task], i, peak=True) for i in range(3)],
                    )
    return samples


def summary(samples, repeat=1):
    assert set(samples) == set(FILTERED + FULL)
    results = {}
    passed = True
    for name, task in samples.items():
        result = results[name] = {}
        for key, count in (("ns", 9), ("peak", 3)):
            pairs = task[key]
            assert len(pairs) == count * repeat and all(len(p) == 2 and min(p) > 0 for p in pairs)
            a, b = map(median, zip(*pairs, strict=True))
            result[key] = dict(before=a, after=b, saving_pct=round((1 - b / a) * 100, 2))
            if name in FILTERED:
                passed &= b * (10 if key == "peak" else 2) <= a
            elif key == "ns":
                passed &= 100 * b <= 115 * a
    return dict(passed=passed, results=results)


if __name__ == "__main__":
    data = measure()
    print(json.dumps(dict(samples=data, summary=summary(data)), indent=2))
