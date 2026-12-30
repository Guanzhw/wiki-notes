"""Paired question-time view on the frozen Go protocol. Sensitive receipts stay outside Git."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
import tempfile

from plugin import WikiNotes
from research.compare.answer import solve
from research.compare.cases import long_case, digest
from research.compare.meter import RUN, load, save, allowance
from research.compare.stores import Store
from .engines import parent
from .evidence import development, stats
from .handover import transfer
from .sample import holdout


def cases(split):
    if split == "dev":
        yield from development()
    else:
        fresh = holdout()
        assert (
            digest("\n".join(r["question_id"] for r in fresh))
            == "82722e7416a706ad4e13460aa20e596a4bc3466fe94a5ae6cac4aa406f52ae36"
        )
        for row in fresh:
            docs, (question,) = long_case(row)
            yield "held", 3000, docs, question
        yield from transfer()


class LiveView(Store):
    def __init__(self, root, docs, limit, arm, previous):
        super().__init__("notes", root)
        self.archive(docs)
        self.chars = {1000: 800, 3000: 2400}[limit] if arm == "B" else 0
        self.limit = limit
        if arm == "A":
            self.db = previous(root, "lab")

    def open(self, question, session):
        self.session = session
        options = {"focus_chars": self.chars} if self.chars else {}
        view = self.db.prepare(session, question, **options)
        assert not view["editable_index"]["text"]
        text = self.alias(view["index"])
        self.opened = text[: self.limit]
        return text


def inputs(previous, row, arm):
    track, limit, docs, item = row
    with tempfile.TemporaryDirectory() as tmp:
        store = LiveView(Path(tmp), docs, limit, arm, previous)
        entry = store.open(item.ask, "measure")
        if arm == "A":
            same = WikiNotes(tmp, "lab").prepare("measure", item.ask)
            assert entry == store.alias(same["index"])
        record = stats(store.opened, item)
        return dict(
            track=track,
            arm=arm,
            id=item.key,
            required=len(item.evidence),
            clipped=len(entry) > limit,
            digest=digest(store.opened),
            **record,
        )


def opening(previous):
    rows = [inputs(previous, row, arm) for row in cases("dev") for arm in ("A", "B")]
    table = {}
    for track in ("engineering", "long"):
        table[track] = {}
        for arm in ("A", "B"):
            group = [r for r in rows if r["arm"] == arm and r["track"] == track]
            table[track][arm] = dict(
                complete=sum(r["complete"] is True for r in group),
                shown=sum(r["count"] for r in group),
                clipped=sum(r["clipped"] for r in group),
                chars=sum(r["chars"] for r in group),
            )
    passed = all(
        table[track]["B"]["complete"] >= target
        and table[track]["B"]["complete"] > table[track]["A"]["complete"]
        for track, target in (("engineering", 12), ("long", 5))
    )
    return dict(summary=table, passed=passed, rows=rows)


def trial(previous, row, seq, replay):
    track, limit, docs, item = row
    for arm in "AB" if seq % 2 == 0 else "BA":
        key = f"{track}-{item.key}-{arm}"
        dest = RUN / "records" / (key + ".json")
        if dest.exists() and not replay:
            continue
        with tempfile.TemporaryDirectory() as tmp:
            store = LiveView(Path(tmp), docs, limit, arm, previous)
            rec, _ = solve(store, key, 2000 if limit == 1000 else 12000, item=item)
            rec.update(track=track, arm=arm, sequence=seq, opening=stats(store.opened, item))
            assert rec["memory"][0]["result"] == digest(store.opened)
            if replay:
                reference = load(dest)
                for result in (rec, reference):
                    result.pop("ms")
                    for action in result["memory"]:
                        action.pop("ms")
                assert rec == reference, key
            else:
                save(dest, rec)
    return track


def run(previous, split, replay):
    if RUN.name == "main":
        raise ValueError("Choose a separate SIX_RUN for this experiment")
    enabled = (RUN / "enabled").exists()
    if replay and enabled:
        raise ValueError("Disable live API access before replay")
    if not replay:
        assert enabled
        print("Start", split, allowance(), flush=True)
    rows = list(cases(split))
    order = Counter()
    with ThreadPoolExecutor(max_workers=4) as workers:
        jobs = []
        for row in rows:
            group = row[0]
            jobs.append(workers.submit(trial, previous, row, order[group], replay))
            order[group] += 1
        done = Counter()
        for job in as_completed(jobs):
            done[job.result()] += 1
            print("Pairs", dict(done), flush=True)
    assert order == done
    if not replay:
        print("End", split, allowance(), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["opening", "run", "replay"])
    parser.add_argument("--split", choices=["dev", "sealed"], default="dev")
    opts = parser.parse_args()
    with parent("v0.5.6") as previous:
        if opts.action == "opening":
            print(json.dumps(opening(previous), indent=2))
        else:
            run(previous, opts.split, opts.action == "replay")
