"""Isolated FTS5 experiment on pure-text material. Never installed in the runtime."""

import argparse
from collections import defaultdict
import gzip
import json
from pathlib import Path
import random
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns


def environment():
    from research.compare.literal import Membership

    class Incremental(Membership):
        """A deliberately warm connection and in-memory version map favour indexing."""

        def __init__(self, base):
            super().__init__(base)
            self.state = {}
            self.db.execute(
                "CREATE VIRTUAL TABLE grams USING fts5(body,content='',contentless_delete=1,"
                "tokenize='trigram case_sensitive 1', detail=none)"
            )

        def refresh(self):
            with self.project.transaction() as db, self.db:
                (version,) = db.execute("SELECT version FROM state").fetchone()
                state = {
                    key: (rowid, rev)
                    for rowid, key, rev in db.execute(
                        "SELECT rowid,id,revision FROM objects ORDER BY rowid"
                    )
                }
                stale = [(pos[0],) for key, pos in self.state.items() if state.get(key) != pos]
                self.db.executemany("DELETE FROM grams WHERE rowid=?", stale)
                pairs = []
                for k, pos in state.items():
                    if self.state.get(k) == pos:
                        continue
                    r = self.project.get(db, k)
                    assert not r["media_type"] and not r["arxiv"]
                    fields = [r[name] or "" for name in ("id", "title", "filename", "description")]
                    fields.append("\n".join(self.project.text(r).splitlines()))
                    original = "\n".join(fields).casefold()
                    assert "\0" not in original
                    pairs.append((pos[0], original))
                self.db.executemany("INSERT INTO grams(rowid,body) VALUES (?,?)", pairs)
            self.version = version
            self.state = state
            return len(stale), len(pairs)

        def volume(self):
            return (
                self.db.execute("SELECT page_count FROM pragma_page_count").fetchone()[0]
                * self.db.execute("SELECT page_size FROM pragma_page_size").fetchone()[0]
            )

    return Incremental


def refresh(root, current, engine):
    start = perf_counter_ns()
    fresh = current is None
    if fresh:
        current = engine(root)
    removed, inserted = current.refresh()
    elapsed = perf_counter_ns() - start
    return current, dict(initial=fresh, drop=removed, insert=inserted, ns=elapsed, bytes=current.volume())


def paired(store, idx, term, count, rng):
    from research.compare.literal import probe

    assert "\0" not in term
    use = idx is not None and len(term.casefold()) >= 3
    order = [0, 1]
    rng.shuffle(order)
    pairs = []
    for _ in range(count):
        costs, results = [0, 0], [None, None]
        for arm in order:
            begin = perf_counter_ns()
            results[arm] = probe(store, idx, term, use and arm)
            costs[arm] = perf_counter_ns() - begin
        assert results[0] == results[1]
        order.reverse()
        pairs.append(costs)
    return pairs, results[0]


def observed(engine, repetition, records):
    from research.compare.cases import digest
    from research.compare.sensitivity import Existing
    from research.compare.stores import Store
    from research.compare.trace_search import actual_queries
    from .scan import collections

    rows = []
    for project, batches in collections():
        for arm in ("notes", "index"):
            for cap in [12000, 2000] if project.startswith("h") else [12000]:
                track = (project[0] if cap == 12000 else "tight") + "-" + arm
                rng = random.Random(str(repetition) + project + track)
                with TemporaryDirectory() as temp:
                    root = Path(temp)
                    s = Store(arm, root)
                    idx = None
                    try:
                        for block, docs in batches:
                            s.archive(docs)
                            if arm == "index":
                                s.organize(docs, Existing(f"{project}-{arm}-b{block}-organize"))
                            maintenance = None
                            for rec in records[project, arm, block, cap]:
                                for term, hit in actual_queries(rec):
                                    if not term:
                                        continue
                                    value = s.search(term)[hit["offset"] :] or "[no matching entry]"
                                    assert digest(value[: hit["chars"]]) == hit["result"]
                                    if len(term.casefold()) >= 3 and maintenance is None:
                                        idx, maintenance = refresh(root, idx, engine)
                                    times, _ = paired(s, idx, term, 6, rng)
                                    rows.append(
                                        [track, project, block, hit["argument"], maintenance, times[1:]]
                                    )
                                    if maintenance:
                                        maintenance = False
                    finally:
                        if idx:
                            idx.close()
                        s.close()
    assert len(rows) == 413
    return rows


def repeated(engine, repetition):
    from research.compare.cases import Doc
    from research.compare.literal import originals, terms
    from research.compare.stores import Store

    rng = random.Random(9914 + repetition)
    rows = []
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        s = Store("notes", root)
        docs = originals()
        for i in range(0, len(docs), 32):
            s.archive(docs[i : i + 32])
        idx = None
        for block in range(6):

            def changed_terms():
                for name, expected in checks:
                    hits = paired(s, idx, name, 1, rng)[1]["groups"][0]["hits"]
                    assert bool(hits) == expected

            if block:
                item = block * 2
                target = s.refs[docs[item].key]
                removed = s.refs[docs[item + 1].key]
                old = f"marker{item:05d}"
                patch = f"changed.{block}.word"
                incoming = f"new-arrival.{block}.site"
                s.db.request("edit", ref=target, before=old, after=patch)
                s.db.delete(removed)
                s.archive([Doc(f"S{2000 + block}", "new", incoming)])
                checks = [(patch, True), (old, False), (incoming, True), (f"marker{item + 1:05d}", False)]
                changed_terms()  # stale index must not hide a new match
            idx, cost = refresh(root, idx, engine)
            if block:
                assert (cost["drop"], cost["insert"]) == (2, 2)
                changed_terms()
            else:
                assert cost["insert"] == 513
            tasks = list(terms(rng.randrange(40, 512)).items())
            rng.shuffle(tasks)
            for name, term in tasks:
                times, _ = paired(s, idx, term, 1, rng)
                rows.append(["scale", name, block, "", cost, times])
                cost = False
        idx.close()
        s.close()
    assert len(rows) == 66
    return rows


def compare(rows):
    scans, lookups, build, updates, volume = 0, 0, 0, 0, 0
    for _, _, _, _, cost, pairs in rows:
        if cost:
            if cost["initial"]:
                build += cost["ns"]
            else:
                updates += cost["ns"]
            volume = max(volume, cost["bytes"])
        a, b = [median(column) for column in zip(*pairs, strict=True)]
        scans += a
        lookups += b
    combined = lookups + build + updates
    return dict(
        n=len(rows),
        scan_ms=round(scans / 1e6, 3),
        lookup_ms=round(lookups / 1e6, 3),
        build_ms=round(build / 1e6, 3),
        updates_ms=round(updates / 1e6, 3),
        total_ms=round(combined / 1e6, 3),
        change_pct=round(100 * (combined / scans - 1), 2),
        peak_file_bytes=volume,
    )


def report(trials):
    assert len(trials) == 3
    base = None
    out = {}
    for name in trials[0]:
        snapshots = defaultdict(list)
        expected = 413 if name == "observed" else 66
        for trial in trials:
            rows = trial[name]
            assert len(rows) == expected
            if name == "observed":
                ids = [r[:4] for r in rows]
                if base is None:
                    base = ids
                assert ids == base
            for track in sorted(set(r[0] for r in rows)):
                snapshots[track].append(compare([r for r in rows if r[0] == track]))
            snapshots["all"].append(compare(rows))
        out[name] = {
            t: {k: median(c[k] for c in values) for k in values[0]}
            for t, values in snapshots.items()
            if t != "scale"
        }
    if "observed" in out:
        table = out["observed"]
        assert len(table) == 9
        out["passed"] = table["all"]["change_pct"] <= -10 and all(
            row["change_pct"] <= 5 for row in table.values()
        )
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=Path)
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--trace", action="store_true")
    args = ap.parse_args()
    data_path = args.out.with_suffix(".json.gz")
    if args.offline:
        raw = json.loads(gzip.decompress(data_path.read_bytes()))
        assert report(raw) == json.loads(args.out.read_text())
    else:
        engine = environment()
        records = defaultdict(list)
        if args.trace:
            from research.compare.audit import data
            from research.compare.meter import RUN

            assert RUN.name == "main"
            for r in data():
                if r["type"] == "answer":
                    records[r["project"], r["arm"], r["block"], r["cap"]].append(r)
        raw = []
        for i in range(3):
            row = dict(repeated=repeated(engine, i))
            if args.trace:
                row.update(observed=observed(engine, i, records))
            raw.append(row)
            print("repetition", i + 1, flush=True)
        data_path.write_bytes(gzip.compress(json.dumps(raw, separators=(",", ":")).encode(), mtime=0))
        args.out.write_text(json.dumps(report(raw), indent=2) + "\n")
    print(json.dumps(report(raw)))
