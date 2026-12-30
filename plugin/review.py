"""One successful review input, by object ID and revision only."""

from contextlib import closing
import json
import sqlite3

from .migration import INDEX
from .ranges import decode_cursor, encode_cursor, fingerprint, positive


def checkpoint_path(project):
    return project.db.with_name("gardener.sqlite3")


def revisions(db):
    # INDEX comes first even in migrated projects.
    return dict(db.execute("SELECT id,revision FROM objects ORDER BY id!=?,rowid", (INDEX,)))


def acknowledge(db, version, inputs):
    """Replace the prior input set in the same transaction as the existing checkpoint."""
    db.execute("""CREATE TABLE IF NOT EXISTS review_inputs (
        id INTEGER PRIMARY KEY, version INTEGER NOT NULL, revisions TEXT NOT NULL)""")
    db.execute("INSERT OR REPLACE INTO review_inputs VALUES(1,?,?)", (version, json.dumps(inputs)))
    db.execute("INSERT OR REPLACE INTO checkpoint VALUES(1,?)", (version,))


def baseline(project):
    path = checkpoint_path(project)
    if not path.is_file():
        return None, {}
    with closing(sqlite3.connect(path)) as db:
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='review_inputs'"
        ).fetchone():
            return None, {}
        # An older host can advance the checkpoint without recording its inputs.
        row = db.execute("""SELECT version,revisions FROM review_inputs
                            JOIN checkpoint USING(id,version) WHERE id=1""").fetchone()
        return (row[0], json.loads(row[1])) if row else (None, {})


def differences(previous, current, known):
    for key, number in current.items():
        if not known:
            yield key, "unreviewed"
        elif key not in previous:
            yield key, "added"
        elif previous[key] != number:
            yield key, "updated"
    for key in previous:
        if key not in current:
            yield key, "missing"


def changes(project, limit, cursor):
    positive(limit, "limit")
    prior, previous = baseline(project)
    with project.transaction() as db:
        (version,) = db.execute("SELECT version FROM state").fetchone()
        signature = fingerprint([project.project, prior, version])
        offset = 0
        if cursor is not None:
            token = decode_cursor(cursor, "changes")
            if token.get("signature") != signature:
                raise ValueError("Stale change cursor. Restart wiki_list with format=changes.")
            offset = positive(token.get("offset"), "cursor offset")
        current = revisions(db)
        items = []
        more = None
        for i, (key, change) in enumerate(differences(previous, current, prior is not None)):
            if i < offset:
                continue
            if len(items) == limit:
                more = encode_cursor(kind="changes", signature=signature, offset=i)
                break
            item = {"ref": project.ref(key), "revision": current.get(key), "change": change}
            if key in current:
                kind, title = db.execute("SELECT kind,title FROM objects WHERE id=?", (key,)).fetchone()
                item.update(kind=kind, title="Project INDEX" if key == INDEX else title)
            items.append(item)
    return {
        "items": items,
        "review_version": prior,
        "version": version,
        "next_cursor": more,
        "has_more": more is not None,
    }
