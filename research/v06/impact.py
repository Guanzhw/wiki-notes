"""Compare nine separate incoming checks with a single scan of the same project."""

from collections import Counter
import json
from pathlib import Path
import random
from statistics import median
import tempfile
from time import perf_counter_ns
from unittest.mock import patch

from plugin import WikiNotes
from .engines import parent

SEED = 365133


def fixture(w):
    def page(text, **kw):
        return w.request("create", text=text, title="fixture", **kw)["ref"]

    roots = [page(f"source {i}", kind="source") for i in range(9)]
    parents = [page(f"see [[{root}#L1]] and [[{root}]]") for root in roots]
    via = page("\n".join(f"review [[{p}]]" for p in parents))
    end = page(f"synthesis [[{via}]]")
    w.request("edit", ref=parents[0], before="see", after=f"see [[{end}]]")
    w.request("edit", ref="INDEX", before="", after=f"summary [[{end}]]")
    w.request("create", attachment=dict(filename="file.pdf", base64="AA=="))
    for i in range(75):
        page(f"unrelated {i}\n" + "No citation.\n" * 100)
    w.delete(roots[-1])
    return roots, [parents[-1], via, end], len(parents) + 8 + 2 + 1 + 75


def separate(old, roots):
    out = []
    for ref in roots:
        try:
            out.append(old.request("check", ref=ref, impact_depth=3)["impacted"])
        except ValueError as exc:
            assert ref == roots[-1] and str(exc) == "Unknown object reference"
            out.append(None)
    return out


def measured(fn, engine):
    project = engine.request.__globals__["Project"]
    before = project.body
    calls = Counter()

    def probe(instance, row):
        assert not row["media_type"]
        calls[row["id"]] += 1
        return before(instance, row)

    with patch.object(project, "body", probe):
        data = fn()
    return data, calls


def statistics(samples):
    a, b = [median(row[k] for row in samples) for k in ("separate", "together")]
    return dict(separate=a, together=b, improvement_pct=round((1 - b / a) * 100, 2), passed=2 * b <= a)


def run():
    with parent("v0.5.8") as previous, tempfile.TemporaryDirectory() as tmp:
        new = WikiNotes(Path(tmp), "lab")
        roots, expected, count = fixture(new)
        old = previous(Path(tmp), "lab")
        actions = {
            "separate": lambda: separate(old, roots),
            "together": lambda: new.request("check", refs=roots, impact_depth=3)["items"],
        }
        a, ca = measured(actions["separate"], previous)
        b, cb = measured(actions["together"], WikiNotes)
        assert len(ca) == len(cb) == count
        assert ca == Counter({key: 8 for key in cb}) and set(cb.values()) == {1}
        assert [item["ref"] for item in b] == roots
        for original, item in zip(a[:-1], b[:-1], strict=True):
            assert item["ok"] and item["revision"] == 1
            assert original == [dict_without_revision(edge) for edge in item["impacted"]]
        assert a[-1] is None and not b[-1]["ok"] and b[-1]["error"] == "missing_target"
        assert [edge["ref"] for edge in b[-1]["impacted"]] == expected
        # Check that legacy public formats have not changed, including broken links.
        for ref in (None, *roots[:-1], *expected, "INDEX"):
            for options in ({}, dict(backlinks_only=True), dict(impact_depth=3)):
                if ref:
                    options.update(ref=ref)
                elif "impact_depth" in options:
                    continue
                assert old.request("check", **options) == new.request("check", **options)
        samples = []
        order = list(actions)
        random.Random(SEED).shuffle(order)
        for i in range(23):
            row = {}
            for name in order:
                start = perf_counter_ns()
                result = actions[name]()
                row[name] = (perf_counter_ns() - start) / 1e6
                assert result == (a if name == "separate" else b)
            order.reverse()
            if i >= 2:
                samples.append(row)
    return dict(
        roots=len(roots),
        live=len(roots) - 1,
        recovered=len(expected),
        reads=dict(separate=ca.total(), together=cb.total()),
        median_ms=statistics(samples),
        ms=samples,
    )


def dict_without_revision(edge):
    return {key: value for key, value in edge.items() if key != "revision"}


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
