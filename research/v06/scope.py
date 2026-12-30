"""Review a sparse set without searching unrelated material. Only search time is measured."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
from statistics import median
import tempfile
from time import perf_counter_ns
from unittest.mock import patch

from integrations.gardener import review
from plugin import WikiNotes
from plugin.store import Project
from .engines import parent


def setup(root, w):
    result = w.batch(
        [
            dict(
                op="create",
                title=f"部署约定 {i:03}",
                kind="source",
                text=f"# 参数\n端口 {i + 8000}\n时限 {i + 600}\n",
            )
            for i in range(512)
        ]
    )
    assert result["committed"]
    with (
        patch.dict(os.environ, WIKI_NOTES_STORE=str(root), WIKI_NOTES_PROJECT="lab"),
        patch("integrations.gardener.run_host"),
    ):
        assert review(root, ["fixture"]) == "review completed"
    indices = list(range(63, 512, 64))
    wanted = [result["items"][i]["ref"] for i in indices]
    assert w.batch(
        [
            dict(
                op="edit",
                ref=ref,
                edits=[
                    dict(before=f"端口 {i + 8000}", after=f"端口 {i + 9000}"),
                    dict(before=f"时限 {i + 600}", after=f"时限 {i + 1200}"),
                ],
            )
            for ref, i in zip(wanted, indices, strict=True)
        ]
    )["committed"]
    previous = w.request("list", format="changes")
    assert not previous["has_more"] and [p["ref"] for p in previous["items"]] == wanted
    return wanted


def chars(obj):
    return len(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))


@contextmanager
def reads(project):
    original = project.body
    visited = []

    def counted(self, row):
        visited.append(row["id"])
        return original(self, row)

    with patch.object(project, "body", counted):
        yield visited


def search(w, refs, method):
    base = dict(queries=["端口", "时限"], format="passages", limit=8)
    options = {
        "single": [dict(ref=ref) for ref in refs],
        "all": [{}],
        "subset": [dict(refs=refs)],
    }
    pages = []
    for option in options[method]:
        request = {**base, **option}
        while True:
            result = w.search(**request)
            pages.append((request, result))
            if not result["has_more"]:
                break
            request = {**request, "cursor": result["next_cursor"]}
    return pages


def targets(pages, refs):
    return [
        [
            hit
            for _, page in pages
            for hit in page["groups"][j]["hits"]
            if hit["match_ref"].partition("#")[0] in refs
        ]
        for j in range(2)
    ]


def describe(pages, refs, visited):
    return dict(
        calls=len(pages),
        first_hits=sum(map(len, targets(pages[:1], refs))),
        chars=sum(chars(req) + chars(res) for req, res in pages),
        bodies=len(visited),
    )


def run():
    with tempfile.TemporaryDirectory() as temp, parent("v0.5.13") as old:
        folder = Path(temp)
        a = old(folder, "lab")
        b = WikiNotes(folder, "lab")
        refs = setup(folder, a)
        prev_project = a.request.__globals__["Project"]
        with reads(prev_project) as scanned:
            all_pages = search(a, refs, "all")
        with reads(prev_project) as singles:
            before = search(a, refs, "single")
        with reads(Project) as subset:
            after = search(b, refs, "subset")
        groups = targets(before, refs)
        assert targets(all_pages, refs) == groups == targets(after, refs)
        assert len(after) == 1 and [len(g) for g in groups] == [8, 8]
        assert all(h["revision"] == 2 for g in groups for h in g)
        assert all(
            h["match_ref"].partition("#")[0] in refs for gr in after[0][1]["groups"] for h in gr["hits"]
        )
        assert len(subset) == len(set(subset)) == 8
        out = dict(
            all=describe(all_pages, refs, scanned),
            single=describe(before, refs, singles),
            subset=describe(after, refs, subset),
            verified_hits=16,
        )
        arms = [(a, "single", before), (b, "subset", after)]
        times = []
        for i in range(32):
            pair = [0, 0]
            for j in (0, 1) if i % 2 else (1, 0):
                w, method, expected = arms[j]
                start = perf_counter_ns()
                result = search(w, refs, method)
                pair[j] = perf_counter_ns() - start
                assert result == expected
            if i >= 2:
                times.append(pair)
        x, y = [median(v) for v in zip(*times, strict=True)]
        reduction = 1 - out["subset"]["chars"] / out["single"]["chars"]
        return dict(
            **out,
            median_ms=[round(n / 1e6, 4) for n in [x, y]],
            char_reduction_pct=round(reduction * 100, 2),
            time_reduction_pct=round((1 - y / x) * 100, 2),
            passed=reduction >= 0.20 and y <= 0.75 * x,
            paired_ns=times,
        )


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
