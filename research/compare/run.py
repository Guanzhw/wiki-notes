"""Run on public and synthetic inputs. No credential, raw request or dataset goes into results/."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict
import hashlib
import random
import subprocess
from pathlib import Path

from .answer import solve
from .cases import ARMS, BASE, Database, Doc, PROFILES, handover, long_case, select_lme, upstream
from .meter import Meter, RUN, T0, digest, load, ms, save
from .stores import Store, size

ROOT = Path(__file__).resolve().parents[2]
PIN_R07 = "55275188f6ef9de1f5f17ba8cf7505151f5b1599"
PIN_CL = "5f8c50eb1e84b2eda2ef4faff757dfc812a0ea26"
PIN_NOTES = "2ff8c90b498ad862de8866eed867d29f454a6e7f"


def preflight():
    def git(*args, cwd=ROOT):
        return subprocess.check_output(["git", *args], cwd=cwd, text=True).strip()

    if git("status", "--porcelain", "--", "research/compare") or git(
        "diff", "--name-only", PIN_NOTES, "--", "plugin", "research/go/longmem.py"
    ):
        raise RuntimeError("Freeze the comparison code first")
    if git("rev-parse", "HEAD", cwd=BASE / "clbench") != PIN_CL or git(
        "status", "--porcelain", "--", "src", "data/database_exploration", cwd=BASE / "clbench"
    ):
        raise RuntimeError("Unexpected CL-Bench source")
    path = "plugin/wiki_memory.py"
    if (
        hashlib.sha256((BASE / "r07" / path).read_bytes()).digest()
        != hashlib.sha256(subprocess.check_output(["git", "show", PIN_R07 + ":" + path], cwd=ROOT)).digest()
    ):
        raise RuntimeError("R07 facade changed")
    if not (RUN / "enabled").is_file():
        raise RuntimeError("Create the private live opt-in file before starting")
    return git("rev-parse", "HEAD")


def put_once(path, record):
    if path.exists():
        if load(path) != record:
            raise RuntimeError("Incompatible checkpoint " + str(path))
    else:
        save(path, record)


def stage(arm, project, block, docs, commit):
    key = f"{project}-{arm}-b{block}"
    root = RUN / "stores" / project / arm
    marker = RUN / "records" / f"{key}-write.json"
    progress = RUN / "progress" / key
    rows = []
    if marker.exists():
        return Store(arm, root)
    start = T0()
    store = Store(arm, root)
    init_ms = ms(start)
    inputs = [digest(d.text) for d in docs] if arm != "none" else []

    def event(label, fn):
        path = progress / (label + ".json")
        if not path.exists():
            meter = Meter(key + "-" + label)
            resumed = (RUN / "private" / (meter.key + "-000.json")).is_file()
            before = store.usage.copy()
            t = T0()
            result = fn(meter)
            row = dict(
                label=label,
                ms=ms(t),
                receipts=meter.receipts,
                result=result,
                vectors=dict(store.usage - before),
            )
            if resumed and row["receipts"]:
                # The generation finished before the interrupted local write. Its original
                # service and queue time are absent from this pass through the adapter.
                prior = row["receipts"][0]
                row["recovered_wait_ms"] = prior["ms"] + prior["queued_ms"]
                row["ms"] += row["recovered_wait_ms"]
            save(path, row)
        rows.append(load(path))

    if docs and arm != "none":
        event("archive", lambda _m: store.archive(docs))
        if arm in ("mem0", "cookbook"):
            for d in docs:

                def write(m, d=d):
                    return store.db.add(d, m) if arm == "mem0" else store.db.update(d, m)

                event(d.key, write)
        if arm in ("cookbook", "index"):
            event("organize", lambda m: store.organize(docs, m))
        for d in docs:
            assert store.read(d.key) == d.text, d.key
    rec = dict(
        type="write",
        key=key,
        project=project,
        arm=arm,
        block=block,
        commit=commit,
        inputs=inputs,
        bytes_in=sum(len(d.text.encode()) for d in docs) if arm != "none" else 0,
        init_ms=init_ms,
        elapsed=sum(r["ms"] for r in rows),
        stored_bytes=size(root),
        events=rows,
    )
    save(marker, rec)
    return store


def run_block(project, block, arm, docs, items, commit, dbtypes=None):
    caps = (12000, 2000) if project.startswith("h") and arm != "none" else (12000,)

    def name(item, cap):
        return f"{project}-{arm}-b{block}-{item if dbtypes else item.key}-{cap}"

    def out(k):
        return RUN / "records" / (k + ".json")

    if all(out(name(i, c)).exists() for c in caps for i in items):
        return
    store = stage(arm, project, block, docs, commit)
    database = Database(dbtypes) if dbtypes else None
    try:
        for item in items:
            order = list(caps)
            random.Random(name(item, 0)).shuffle(order)
            for cap in order:
                key = name(item, cap)
                if out(key).exists():
                    continue
                if database:
                    # No schema drift in multi_group. Each task is an independent question on the same DB.
                    database.task._current_question_idx = item - 1
                    database.task._queries_this_question = 0
                    database.task._awaiting_action = True
                    rec, donor = solve(store, key, cap, database=database)
                    if donor:
                        put_once(RUN / "donors" / f"{item}.json", asdict(donor))
                else:
                    rec, _ = solve(store, key, cap, item=item)
                rec.update(type="answer", project=project, block=block, commit=commit)
                save(out(key), rec)
    finally:
        if database:
            database.close()
        store.close()
    print("done", project, block, arm, flush=True)


def sql_chain(arm, commit, dbtypes, control):
    for b in range(1, 7):
        if b == 1 and arm != "none":
            continue
        if arm != "none":
            control[b - 2].result()
        docs = (
            [Doc(**load(RUN / "donors" / f"{i}.json")) for i in range(5 * b - 9, 5 * b - 4)]
            if (arm != "none" and b > 1)
            else []
        )
        run_block("sql", b, arm, docs, list(range(5 * b - 4, 5 * b + 1)), commit, dbtypes)


def control_block(b, commit, dbtypes, predecessor):
    if predecessor:
        predecessor.result()
    run_block("sql", b, "none", [], list(range(5 * b - 4, 5 * b + 1)), commit, dbtypes)


def hand_chain(i, arm, commit):
    for b, (docs, items) in enumerate(handover(i), 1):
        run_block(f"h{i + 1}", b, arm, docs, items, commit)


def schedule(pool, tracks, commit, start, stop):
    tasks = []
    if "sql" in tracks:
        types = upstream()
        # The single control queue runs in order. Each reader awaits only the previous block.
        serial = ThreadPoolExecutor(max_workers=1)
        control = []
        for b in range(1, 7):
            control.append(serial.submit(control_block, b, commit, types, control[-1] if control else None))
        tasks.extend(control)
        tasks.extend(pool.submit(sql_chain, a, commit, types, control) for a in ARMS[1:])
    if "hand" in tracks:
        for i in range(len(PROFILES)):
            order = list(ARMS)
            random.Random(132 + i).shuffle(order)
            tasks.extend(pool.submit(hand_chain, i, a, commit) for a in order)
    if "long" in tracks:
        cases = select_lme()
        for i, row in enumerate(cases, 1):
            if start <= i <= stop:
                docs, items = long_case(row)
                order = list(ARMS)
                random.Random(801 + i).shuffle(order)
                tasks.extend(pool.submit(run_block, f"l{i:02d}", 1, a, docs, items, commit) for a in order)
    try:
        for task in as_completed(tasks):
            task.result()
    except BaseException:
        for task in tasks:
            task.cancel()
        raise
    finally:
        if "sql" in tracks:
            serial.shutdown(cancel_futures=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("tracks", nargs="+", choices=("sql", "hand", "long"))
    parser.add_argument("--start", type=int, default=1)
    parser.add_argument("--stop", type=int, default=20)
    args = parser.parse_args()
    commit = preflight()
    print("frozen", commit, args.tracks, flush=True)
    with ThreadPoolExecutor(max_workers=12) as pool:
        schedule(pool, args.tracks, commit, args.start, args.stop)


if __name__ == "__main__":
    main()
