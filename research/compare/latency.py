"""No generation. Storage and local service costs on real stores and a fixed 4 KiB scale sweep."""

import argparse
from pathlib import Path
import random
import shutil
import tempfile
import time

from .cases import ARMS, BASE, Doc, PROFILES, digest, handover, long_case, select_lme
from .meter import RUN, load, save
from .stores import Store, size


def timed(fn, *args):
    cpu, wall = time.process_time_ns(), time.perf_counter_ns()
    value = fn(*args)
    return value, dict(
        wall_us=(time.perf_counter_ns() - wall) / 1000, cpu_us=(time.process_time_ns() - cpu) / 1000
    )


def passage(i):
    key = f"S{i:04d}"
    title = f"Operations {i:04d}"
    body = (
        f"user: Project release routing is documented under policy{i:05d}. "
        f"The accepted station is marker{i:05d}.\n"
    )
    body += "".join(
        f"Rollout component {j:02d} uses slot {digest(f'{i}/{j}')[:20]} in the shared container.\n"
        for j in range(70)
    )
    doc = Doc(key, title, body[: 4096 - len(key) - len(title) - 2])
    assert len(doc.text.encode()) == 4096
    return doc


def scale(name, repetition):
    # Use the native engine. Only engines with direct archival of originals, no LLM maintenance.
    with tempfile.TemporaryDirectory(dir=BASE) as tmp:
        s, init = timed(Store, name.split("-")[0], Path(tmp))
        fixed = []
        observations = []
        for n in (8, 32, 128, 512):
            new = [passage(i) for i in range(len(fixed), n)]
            if name == "notes-single":
                events = [timed(s.archive, [doc])[1] for doc in new]
            else:
                events = [timed(s.archive, new[i : i + 16])[1] for i in range(0, len(new), 16)]
            fixed.extend(new)
            log = dict(
                n=n, added=len(new), archive=events, storage=size(s.root), open=[], search=[], read=[]
            )
            sample = random.Random(9 + repetition).choices(range(n), k=32)
            for j, i in enumerate(sample):
                mark = f"marker{i:05d}"
                doc = fixed[i]
                # R07 and notes pin a fresh task view. No indexed answer or earlier source ID is supplied.
                _, o = timed(s.open, "Which station is used for policy%05d?" % i, f"view{n}-{j}")
                result, q = timed(s.search, mark)
                body, r = timed(s.read, doc.key)
                assert mark in result and body == doc.text
                if j >= 2:
                    for k, stats in (("open", o), ("search", q), ("read", r)):
                        log[k].append(stats)
            observations.append(log)
            print("scale", name, repetition, n, log["storage"], flush=True)
        s.close()
        return dict(method=name, repeat=repetition, init=init, points=observations)


def material(project, rows):
    if project.startswith("h"):
        history = handover(int(project[1:]) - 1)
        docs = [doc for batch, _ in history for doc in batch]
        asks = [q.ask for q in history[-1][1]]
        return docs, asks, ["gate", "queue", "production", "staging"]
    if project.startswith("l"):
        docs, items = long_case(rows[int(project[1:]) - 1])
        return docs, [items[0].ask], ["user", "family", "time", "work"]
    docs = [Doc(**load(RUN / "donors" / f"{i}.json")) for i in range(1, 26)]
    asks = [Doc(**load(RUN / "donors" / f"{i}.json")).body.split("\nAGENT")[0] for i in range(26, 31)]
    return docs, asks, ["price", "SELECT", "table", "review"]


def replay(project, arm, inputs):
    # Copy only finished state. View creation in the originals would change their on-disk size.
    docs, asks, search_terms = inputs
    with tempfile.TemporaryDirectory(dir=BASE) as tmp:
        root = Path(tmp) / "store"
        original = RUN / "stores" / project / arm
        shutil.copytree(original, root)
        store, init = timed(Store, arm, root)
        rec = dict(
            project=project,
            arm=arm,
            source_bytes=sum(len(d.text.encode()) for d in docs),
            doc_count=len(docs),
            storage=size(original),
            init=init,
            open=[],
            search=[],
            read=[],
        )
        try:
            indices = random.Random(project).choices(range(len(docs)), k=26)
            for j, idx in enumerate(indices):
                doc = docs[idx]
                view, o = timed(store.open, asks[j % len(asks)], f"local-{j}")
                result, q = timed(store.search, search_terms[j % len(search_terms)])
                original, r = timed(store.read, doc.key)
                assert original == doc.text
                if j >= 2:
                    o["chars"] = len(view)
                    q["chars"] = len(result)
                    r["chars"] = len(original)
                    rec["open"].append(o)
                    rec["search"].append(q)
                    rec["read"].append(r)
        finally:
            store.close()
        return rec


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("job", choices=("scale", "replay"))
    parser.add_argument("--with-long", action="store_true")
    args = parser.parse_args()
    if args.job == "scale":
        for rep in range(3):
            order = ["raw", "notes", "r07", "notes-single"]
            random.Random(214 + rep).shuffle(order)
            for name in order:
                file = RUN / "timing" / f"scale-{rep}-{name}.json"
                if not file.exists():
                    save(file, scale(name, rep))
    else:
        projects = [f"h{i + 1}" for i in range(len(PROFILES))] + ["sql"]
        rows = []
        if args.with_long:
            rows = select_lme()
            projects += [f"l{i + 1:02d}" for i in range(len(rows))]
        for project in projects:
            inputs = material(project, rows)
            order = list(ARMS[1:])
            random.Random(project).shuffle(order)
            for arm in order:
                file = RUN / "timing" / f"real-{project}-{arm}.json"
                if not file.exists():
                    save(file, replay(project, arm, inputs))
                    print("replay", project, arm, flush=True)


if __name__ == "__main__":
    main()
