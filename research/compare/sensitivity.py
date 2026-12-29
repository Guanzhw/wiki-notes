"""Optional full SQL answer-budget sweep. Replay the original writes instead of generating new ones."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path
import tempfile

from .answer import solve
from .cases import ARMS, BASE, Database, Doc, upstream
from .meter import Meter, RUN, load, save
from .run import preflight
from .stores import Store

PARENT = BASE / "main"


class HighMeter(Meter):
    def call(self, messages, limit=1200):
        return super().call(messages, 4096)


class Existing:
    def __init__(self, name):
        self.name = name
        self.count = 0

    def call(self, messages, limit=1200):
        saved = load(PARENT / "private" / f"{self.name}-{self.count:03d}.json")
        self.count += 1
        return saved["content"] if saved["receipt"]["finish"] == "stop" else ""


def restore(store, b, src):
    source = load(PARENT / "records" / (src + "-write.json"))
    if store.arm == "none":
        return source
    docs = [Doc(**load(PARENT / "donors" / f"{i}.json")) for i in range(5 * b - 9, 5 * b - 4)]
    store.archive(docs)
    actual = []
    if store.arm in ("mem0", "cookbook"):
        for d in docs:
            m = Existing(src + "-" + d.key)
            fn = store.db.add if store.arm == "mem0" else store.db.update
            actual.append(fn(d, m))
    if store.arm in ("index", "cookbook"):
        actual.append(store.organize(docs, Existing(src + "-organize")))
    assert actual == [e["result"] for e in source["events"] if e["label"] != "archive"]
    return source


def one(arm, types, commit):
    db = Database(types)
    with tempfile.TemporaryDirectory(dir=BASE) as t:
        try:
            for b in range(1 if arm == "none" else 2, 7):
                src = f"sql-{arm}-b{b}"
                s = Store(arm, Path(t))
                try:
                    original = restore(s, b, src)
                    save(RUN / "records" / (src + "-write.json"), dict(original, inherited=True))
                    for i in range(5 * b - 4, 5 * b + 1):
                        key = f"{src}-{i}-12000"
                        path = RUN / "records" / (key + ".json")
                        if path.exists():
                            continue
                        db.task._current_question_idx = i - 1
                        db.task._queries_this_question = 0
                        db.task._awaiting_action = True
                        prior = load(PARENT / "records" / path.name)
                        rec, donor = solve(s, key, 12000, database=db, meter=HighMeter(key))
                        if donor:
                            save(RUN / "donors" / f"{i}.json", asdict(donor))
                        same = (
                            not rec["memory"] or rec["memory"][0]["result"] == prior["memory"][0]["result"]
                        )
                        rec.update(
                            type="answer", project="sql", block=b, commit=commit, opening_matched=same
                        )
                        save(path, rec)
                    print("sensitivity", arm, b, flush=True)
                finally:
                    s.close()
        finally:
            db.close()


if __name__ == "__main__":
    assert RUN.name == "sensitivity" and (PARENT / "donors/30.json").exists()
    commit = preflight()
    types = upstream()
    with ThreadPoolExecutor(max_workers=7) as pool:
        jobs = [pool.submit(one, a, types, commit) for a in ARMS]
        for job in jobs:
            job.result()
