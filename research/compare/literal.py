"""Isolated performance diagnostic. The static fixture contains only ordinary UTF-8 sources.
No hook is installed in the product. Existing search still ranks and renders every returned passage.
"""

from contextlib import nullcontext
from pathlib import Path
import argparse
import random
import sqlite3
import tempfile
from unittest.mock import patch

from plugin.store import Project
from .cases import BASE, Doc
from .latency import passage, timed
from .meter import RUN, packet, save
from .stores import Store, size


def originals(n=512):
    docs = []
    for i in range(n):
        orig = passage(i)
        extra = f'Archives · Straße{i:04d} · 第{i}号实验笔记 · "abc-{i:05d}" · 2410.{10000 + i}\n'
        tail = orig.body[:-1]
        tail = tail[: len(orig.body.encode()) - len(extra.encode())]
        doc = Doc(orig.key, orig.title, extra + tail)
        assert len(doc.text.encode()) == 4096
        docs.append(doc)
    return docs


class Snapshot:
    def __init__(self, base):
        self.project = Project(base, "lab")
        self.db = sqlite3.connect(base / "trigram.db")
        self.original = Project.search_rows
        self.candidates = None

    suffix = ""

    def expression(self, target):
        return '"' + target.replace('"', '""') + '"'

    def build(self):
        with self.project.transaction() as db, self.db:
            self.version = db.execute("SELECT version FROM state").fetchone()[0]
            self.db.execute(
                "CREATE VIRTUAL TABLE grams USING fts5(body,content='',tokenize='trigram case_sensitive 1'"
                + self.suffix
                + ")"
            )
            pairs = []
            for r in db.execute("SELECT rowid AS seq,* FROM objects ORDER BY rowid"):
                assert not r["media_type"]
                fields = [r[k] or "" for k in ("id", "title", "filename", "description")]
                fields.append(self.project.text(r))
                pairs.append((r["seq"], "\n".join(fields).casefold()))
            self.db.executemany("INSERT INTO grams(rowid,body) VALUES (?,?)", pairs)

    def limited(self, query):
        target = query.casefold()

        def selected(cls, db, key, *, media=False, **fields):
            if (
                media
                or key is not None
                or len(target) < 3
                or db.execute("SELECT version FROM state").fetchone()[0] != self.version
            ):
                return self.original(db, key, media=media, **fields)
            expr = self.expression(target)
            ids = [x[0] for x in self.db.execute("SELECT rowid FROM grams WHERE grams MATCH ?", (expr,))]
            self.candidates = len(ids)
            if not ids:
                return iter(())
            q = (
                cls.select_objects(db)
                + " WHERE o.rowid IN ("
                + ",".join("?" for _ in ids)
                + ") ORDER BY o.rowid"
            )
            return db.execute(q, ids)

        return classmethod(selected)

    def close(self):
        self.db.close()


class Membership(Snapshot):
    """Check if a document has the grams. Only the real search can confirm their positions."""

    suffix = ", detail=none, columnsize=0"

    def expression(self, target):
        parts = dict.fromkeys(target[i : i + 3] for i in range(len(target) - 2))
        return " AND ".join('"' + gram.replace('"', '""') + '"' for gram in list(parts)[:32])


def probe(store, snapshot, query, fast):
    ctx = patch.object(Project, "search_rows", snapshot.limited(query)) if fast else nullcontext()
    with ctx:
        return store.db.search(query, format="passages", snippet_chars=600, limit=8)


def terms(i):
    return {
        "single": f"marker{i:05d}",
        "substring": f"rker{i:05d}",
        "punctuation": f"2410.{10000 + i}",
        "unicode": f"第{i}号实验",
        "folded": f"STRASSE{i:04d}",
        "title": f"Operations {i:04d}",
        "quoted": f'"abc-{i:05d}"',
        "many": "accepted station",
        "frequent": "rollout component",
        "short": "笔记",
        "absent": f"nonexistent{i:04d}",
    }


def experiment(root, repeat, cls=Snapshot):
    docs = originals()
    store = Store("notes", root)
    for j in range(0, len(docs), 16):
        store.archive(docs[j : j + 16])
    before = size(root)
    snap = cls(root)
    _, build = timed(snap.build)
    result = dict(
        repeat=repeat, storage=before, increment=size(root) - before, build=build, checks=0, queries=[]
    )
    try:
        rng = random.Random(77 + repeat)
        for j in range(14):
            all_terms = list(terms(rng.randrange(len(docs))).items())
            rng.shuffle(all_terms)
            for kind, query in all_terms:
                order = [False, True]
                rng.shuffle(order)
                snap.candidates = None
                values = {}
                costs = {}
                for fast in order:
                    values[fast], costs["filtered" if fast else "stock"] = timed(
                        probe, store, snap, query, fast
                    )
                assert packet(values[True]) == packet(values[False]), (kind, query)
                group = values[True]["groups"][0]
                assert (len(group["hits"]) > 0) == (kind != "absent")
                result["checks"] += 1
                if j >= 2:
                    result["queries"].append(
                        dict(
                            kind=kind,
                            hits=len(group["hits"]),
                            more=group["has_more"],
                            candidates=snap.candidates,
                            **costs,
                        )
                    )
        # A committed change makes this candidate index stale. Full scan must see it immediately.
        store.archive([Doc("S9999", "extra", "user: new arrival zircon4321")])
        snap.candidates = None
        fresh = probe(store, snap, "zircon4321", True)
        result["stale_fallback"] = snap.candidates is None and bool(fresh["groups"][0]["hits"])
        assert result["stale_fallback"] and fresh == probe(store, snap, "zircon4321", False)
    finally:
        snap.close()
        store.close()
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--compact", action="store_true")
    compact = parser.parse_args().compact
    for i in range(3):
        with tempfile.TemporaryDirectory(dir=BASE) as tmp:
            data = experiment(Path(tmp), i, Membership if compact else Snapshot)
            save(RUN / ("compact" if compact else "literal") / f"sample-{i}.json", data)
            print(i, data["checks"], data["increment"], data["build"], flush=True)
