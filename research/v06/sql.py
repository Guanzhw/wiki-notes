"""Paired SQL transfer with pre-existing independent histories. No new donors."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from research.compare.answer import solve
from research.compare.cases import BASE, Database, Doc, digest, upstream
from research.compare.meter import RUN, allowance, load, save
from .engines import parent
from .trial import LiveView


DONORS = {
    "main": "a2ccc501c9897434a50dc0dbeb2996b6d6e6642d6407fecb72efd56300b63929",
    "sql-2": "4cf3c161463fff660201ad652f093cccc4f2d3faea966724e730ed8b1b4e983d",
    "sql-3": "deb12b55116dfc7f43ca149584a8829f0f054a38fdf0822994f79439403bef05",
    "sql-4": "a1a2ad80964624a1bd3c4ed47b4ee306f8ffa3fdf7bab18a81069b1dc2cd59ed",
    "sql-5": "b31715dbdcc8817d8098e873033bd986c117c9098a7b4f73aa0bb13efc311a95",
}


def donors():
    for name, expected in DONORS.items():
        docs = [Doc(**load(BASE / name / "donors" / f"{i}.json")) for i in range(1, 26)]
        assert digest("\n".join(d.text for d in docs)) == expected
        assert [d.key for d in docs] == [f"S{i:02d}" for i in range(1, 26)]
        yield docs


def select(db, number):
    db.task._current_question_idx = number - 1
    db.task._queries_this_question = 0
    db.task._awaiting_action = True


def stable(record):
    record.pop("ms")
    record.pop("sql_ms")
    for action in record["memory"]:
        action.pop("ms")
    return record


def pair(previous, types, docs, repetition, number, action):
    upto = (number - 1) // 5 * 5
    inputs = docs[:upto]
    assert len(inputs) == upto < number
    order = "AB" if (repetition + number) % 2 else "BA"
    for position, arm in enumerate(order):
        key = f"sql-{repetition}-q{number:02d}-{arm}"
        path = RUN / "records" / (key + ".json")
        if action == "run" and path.exists():
            continue
        with TemporaryDirectory() as folder, closing(Database(types)) as db:
            select(db, number)
            view = LiveView(Path(folder), inputs, 3000, arm, previous)
            assert len(view.refs) == upto
            if action == "check":
                question = db.task.build_current_query()
                assert question.instance_index == number - 1
                assert view.open(question.prompt, key) and len(view.opened) <= 3000
                assert all(view.read(d.key) == d.text for d in inputs)
                continue
            rec, extra = solve(view, key, 12000, database=db)
            assert extra is None and rec["id"] == f"q{number:02d}"
            assert rec["memory"][0]["result"] == digest(view.opened)
            rec.update(
                arm=arm,
                repetition=repetition,
                position=position,
                cutoff=upto,
                inputs=[digest(d.text) for d in inputs],
            )
            if action == "run":
                save(path, rec)
            else:
                assert stable(rec) == stable(load(path)), key
    return repetition


def run(action):
    if RUN.name != "v06-sql":
        raise ValueError("Set SIX_RUN=v06-sql for this experiment")
    enabled = (RUN / "enabled").is_file()
    if action == "run":
        if not enabled or (BASE / "v06-question/enabled").is_file():
            raise ValueError("Enable this run alone after the question experiment")
        print("Start SQL", allowance(), flush=True)
    elif enabled:
        raise ValueError("Disable live API access for checks and replay")
    types = upstream()
    histories = list(donors())
    with parent("v0.5.6") as before, ThreadPoolExecutor(max_workers=4) as workers:
        futures = [
            workers.submit(pair, before, types, docs, repetition, number, action)
            for repetition, docs in enumerate(histories, 1)
            for number in range(6, 31)
        ]
        for i, job in enumerate(as_completed(futures), 1):
            job.result()
            if i % 5 == 0:
                print("SQL pairs", i, flush=True)
    if action == "run":
        print("End SQL", allowance(), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("run", "replay", "check"))
    run(parser.parse_args().action)
