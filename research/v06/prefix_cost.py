"""Measure ranked retrieval with high and low repetition of scoring inputs."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from plugin import WikiNotes
from . import column_cost, rank_cost
from .engines import parent


def rows():
    yield "repeat", "ab\n" * 30000, dict(queries=["ab"], limit=1)
    extra = ["", " priority", " final export", " batch scheduled order"]
    text = "\n".join(f"item {i} stock {i % 59} depot {i % 8} approved{extra[i % 4]}" for i in range(20000))
    yield (
        "products",
        text,
        dict(queries=["stock item", "depot approved", "priority"], limit=8, context_lines=1),
    )
    vocab = [f"key{j}" for j in range(13)]
    text = "\n".join(
        "always " + " ".join(v if i & 2**j else "unused" for j, v in enumerate(vocab)) for i in range(8192)
    )
    yield "different", text, dict(queries=["always " + " ".join(vocab)], limit=8)


def metrics(data):
    from statistics import median

    stats = {}
    accepted = True
    for case in ("repeat", "products", "different"):
        row = data[case]
        assert len(row["ns"]) == 7 and len(row["bytes"]) == 3
        a, b = map(median, zip(*row["ns"], strict=True))
        x, y = map(median, zip(*row["bytes"], strict=True))
        stats[case] = dict(
            ms=[round(t / 1e6, 4) for t in (a, b)],
            time_pct=round(100 * (b / a - 1), 2),
            peak_bytes=[x, y],
            peak_pct=round(100 * (y / x - 1), 2),
        )
        if case == "different":
            accepted &= 100 * b <= 115 * a and 100 * y <= 115 * x
        else:
            accepted &= b <= a and y * 2 <= x
    ordinary = rank_cost.assess(data["ordinary"])
    for case in ("engineering", "long", "mixed"):
        stats[case] = group = ordinary[case]
        accepted &= group["new_ms"] <= 1.1 * group["old_ms"]
    return dict(results=stats, passed=accepted)


def run():
    samples = {}
    with parent("v0.5.17") as old:
        for name, body, options in rows():
            with TemporaryDirectory() as tmp:
                db = WikiNotes(Path(tmp), "lab")
                ref = db.request("create", kind="source", title="price", text=body)["ref"]
                req = dict(ref=ref, format="grouped", match="terms", snippet_chars=160, **options)
                samples[name] = column_cost.sample((old(Path(tmp), "lab"), db), req, True)
                print(name, flush=True)
        samples["ordinary"] = rank_cost.run(old)
    return dict(samples=samples, summary=metrics(samples))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    if args.offline:
        values = json.loads(args.output.read_bytes())
        assert metrics(values["samples"]) == values["summary"]
    else:
        values = run()
        args.output.write_text(json.dumps(values, separators=(",", ":")) + "\n")
    print(json.dumps(values["summary"]))
