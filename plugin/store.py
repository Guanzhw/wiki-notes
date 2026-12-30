"""A project has one current collection. SQLite owns identity, files own the bytes."""

import base64
import hashlib
import math
import os
import re
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from urllib.parse import quote

from .documents import decode_text, document_kind, read_pdf, ExtractionError
from .ranges import window
from .migration import (
    INDEX,
    initialize,
    native,
    select,
)


def locator(part):
    if part is None:
        return None
    if isinstance(part, str):
        if re.fullmatch(r"L[1-9]\d*(?:-L?[1-9]\d*)?", part):
            part = {"lines": [int(n) for n in re.findall(r"\d+", part)]}
        else:
            key, _, value = part.partition("=")
            if key == "t":
                part = {"time": [float(n) for n in value.split(",")]}
            elif key == "xywh":
                part = {key: [int(n) for n in value.split(",")]}
            elif key == "page":
                part = {key: int(value)}
    if isinstance(part, dict) and len(part) == 1:
        key, value = next(iter(part.items()))
        if key == "page" and type(value) is int and value > 0:
            return part
        if isinstance(value, list):
            if (
                key == "time"
                and len(value) == 2
                and all(type(v) in (int, float) and math.isfinite(v) for v in value)
                and 0 <= value[0] < value[1]
            ):
                return part
            if all(type(v) is int for v in value):
                if key == "lines" and len(value) in (1, 2) and 0 < value[0] <= value[-1]:
                    return part
                if key == "xywh" and len(value) == 4 and min(value[:2]) >= 0 and min(value[2:]) > 0:
                    return part
    raise ValueError("Expected a line, time, xywh or page locator")


def qualified(project, key):
    path = "INDEX.md" if key == INDEX else key
    return "wiki://" + quote(project, safe="") + "/" + quote(path, safe="/")


def project_digest(project):
    if re.fullmatch("repo-[0-9a-f]{64}", project):
        return project[5:]
    return hashlib.sha256(project.encode()).hexdigest()


class ReadConflict(ValueError):
    def __init__(self, expected, actual):
        super().__init__("Revision changed. Repeat the search or read the current ref.")
        self.expected, self.actual = expected, actual


class Project:
    def __init__(self, store, project):
        self.project = project
        store = Path(store).resolve()
        digest = project_digest(project)
        self.root = native(store) / "notes" / digest
        self.db = self.root / "notes.sqlite3"
        if not self.db.is_file():
            _, rows = select(store, digest)
            initialize(self.root, rows)

    def ref(self, key):
        return qualified(self.project, key)

    @contextmanager
    def transaction(self, write=False):
        with closing(sqlite3.connect(self.db, timeout=30)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db

    def info(self, row):
        fields = ("kind", "title", "description", "revision", "filename", "media_type", "arxiv", "updated")
        return {"project": self.project, "ref": self.ref(row["id"]), **{k: row[k] for k in fields}}

    def body(self, row):
        if not row["file"]:
            return b""
        # A literal search can visit every current file. Reuse the resolved
        # native root instead of parsing it into a new Path for every row.
        path = os.path.join(self.root, os.path.normpath(row["file"]))
        with open(path, "rb") as src:
            return src.read()

    @staticmethod
    def changed(db):
        db.execute("UPDATE state SET version=version+1")

    @staticmethod
    def has_metadata(db):
        # Older hosts insert nine positional values into objects. Keep that
        # table unchanged and allow read-only use before the first new write.
        return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='note_metadata'").fetchone()

    @classmethod
    def select_objects(cls, db, *, search=False, inline=False):
        metadata = cls.has_metadata(db)
        columns = "m.arxiv, m.updated" if metadata else "NULL AS arxiv, NULL AS updated"
        join = " LEFT JOIN note_metadata m ON m.object_id=o.id" if metadata else ""
        if search:
            # typeof() can inspect the record header without copying overflow
            # pages. Project the text itself only when the search needs it.
            source = "m.search_text" if metadata else "NULL"
            columns += f", typeof({source}) <> 'null' AS supplied"
            columns += f", {source if inline else 'NULL'} AS search_text"
        return f"SELECT o.*, {columns} FROM objects o{join}"

    @classmethod
    def search_rows(cls, db, key, *, media=False, inline=False):
        query = cls.select_objects(db, search=True, inline=inline)
        if key is None:
            return db.execute(query + (" WHERE o.media_type!=''" if media else "") + " ORDER BY o.rowid")
        extra = " AND o.media_type!=''" if media else ""
        if isinstance(key, str):
            return db.execute(query + " WHERE o.id=?" + extra, (key,))
        if len(key) > db.getlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER):
            # Retain row order on SQLite builds with small parameter limits.
            # Defer transcripts until after the Python membership check.
            wanted = set(key)
            return (r for r in cls.search_rows(db, None, media=media) if r["id"] in wanted)
        params = ",".join("?" for _ in key)
        return db.execute(query + f" WHERE o.id IN ({params})" + extra + " ORDER BY o.rowid", key)

    @classmethod
    def get(cls, db, key, *, metadata=True):
        query = cls.select_objects(db) if metadata else "SELECT * FROM objects o"
        row = db.execute(query + " WHERE o.id=?", (key,)).fetchone()
        if not row:
            raise ValueError("Unknown object reference")
        return row

    @staticmethod
    def transcript(db, key):
        result = db.execute("SELECT search_text FROM note_metadata WHERE object_id=?", (key,)).fetchone()
        if result and result[0]:
            return result[0]
        raise ValueError("This attachment has no supplied search_text")

    def selected_text(self, db, row, view):
        if view != "search_text":
            return self.text(row)
        if not self.has_metadata(db):
            raise ValueError("This attachment has no supplied search_text")
        return self.transcript(db, row["id"])

    def text(self, row):
        data = self.body(row)
        try:
            return decode_text(data, row["media_type"]) if row["media_type"] else data.decode()
        except ValueError as exc:
            raise ExtractionError(str(exc)) from exc

    def read_row(self, db, row, session, options, cursor, delivery, *, links=None, plan=None):
        key = row["id"]
        if "expected_revision" in options and row["revision"] != options["expected_revision"]:
            raise ReadConflict(options["expected_revision"], row["revision"])
        result = self.info(row)
        part = locator(options.get("part"))
        if "physical_page" in options:
            if part:
                raise ValueError("Supply physical_page or a locator")
            part = {"page": options["physical_page"]}
        result["part"] = part
        mime = row["media_type"]
        local = bool(options.keys() - {"part", "expected_revision"}) or cursor is not None
        # Unqualified bridge reads still deliver the exact original bytes.
        decode = local or plan is not None or delivery in ("images", "text", "host-files", "mcp")
        doc = document_kind(mime, row["filename"]) if mime and decode else None
        if "view" in options:
            doc = "search_text"
        if part and "page" in part and doc != "pdf" and (decode or not mime):
            raise ValueError("physical_page requires a PDF")
        if doc == "pdf":
            if "char_offset" in options:
                raise ValueError("Use physical_page for a PDF. char_offset is for text selections.")
            if part and "page" not in part:
                raise ValueError("Use physical_page for a PDF")
            page = (part or {}).get("page")
            result["physical_page"] = page
            result.update(read_pdf(self.root / row["file"], page, delivery in ("images", "host-files", "mcp")))
            if local or plan is not None:
                window(result, options, cursor, pdf=True, plan=plan)
        elif not mime or doc in ("text", "search_text"):
            if doc == "search_text":
                result["view"] = doc
            text = self.selected_text(db, row, options.get("view"))
            result.update(representation="text", text=text)
            if row["kind"] == "source":
                result["extraction_status"] = "ready"
            if part or local or plan is not None:
                window(result, options, cursor, links=links, plan=plan)
        elif local:
            raise ValueError("Text selection requires a readable document")
        elif delivery in ("description", "text") or (delivery == "images" and not mime.startswith("image/")):
            return {**result, "representation": "description"}
        else:
            result.update(representation="original", data=base64.b64encode(self.body(row)).decode())
        forwarded = (
            delivery == "host-files" and result["representation"] == "original" and not mime.startswith("image/")
        )
        if session and not forwarded and not (plan and plan.render):
            self.delivered(db, session, key, row["revision"], row["title"])
        return result

    def catalog(self, db, *, after=0, limit=-1, newest=False):
        # Insertion order is independent of titles. A deleted cursor row need not exist.
        query = "SELECT rowid,id,kind,title,description,revision FROM objects WHERE id!=? AND rowid>? ORDER BY rowid"
        query += " DESC LIMIT ?" if newest else " LIMIT ?"
        for pos, key, kind, title, desc, revision in db.execute(query, (INDEX, after, limit)):
            yield pos, {"ref": self.ref(key), "kind": kind, "title": title, "description": desc,
                        "revision": revision}

    def preview(self, db):
        return [item for _, item in self.catalog(db, limit=6, newest=True)]

    def list_page(self, limit, cursor):
        if type(limit) is not int or limit < 1:
            raise ValueError("Expected a positive integer for limit")
        if cursor is not None and (not isinstance(cursor, str) or not cursor.isdecimal()):
            raise ValueError("Use the next_cursor returned by wiki_list")
        # INDEX has a logical position before all notes, regardless of migration order.
        rows = []
        with self.transaction() as db:
            if cursor is None:
                revision = db.execute("SELECT revision FROM objects WHERE id=?", (INDEX,)).fetchone()[0]
                rows.append((0, {"ref": self.ref(INDEX), "kind": "index", "revision": revision,
                                 "title": "Project INDEX", "description": "Navigation"}))
            rows.extend(self.catalog(db, after=int(cursor or 0), limit=limit + 1 - len(rows)))
        more = len(rows) > limit
        return [item for _, item in rows[:limit]], str(rows[limit-1][0]) if more else None

    def context(self, db, session):
        index = self.get(db, INDEX)
        notes = []
        for row in db.execute(
            """SELECT obs.id,obs.title,obs.seen,o.revision,o.title AS current_title
                FROM observations obs LEFT JOIN objects o ON obs.id=o.id WHERE session=?
                AND obs.id!=? AND obs.notified!=coalesce(o.revision,0)""",
            (session, INDEX),
        ):
            notes.append(
                {
                    "ref": self.ref(row["id"]),
                    "title": row["current_title"] or row["title"],
                    "seen": row["seen"],
                    "revision": row["revision"] or 0,
                    "change": "updated" if row["revision"] else "deleted",
                }
            )
        prior = db.execute("SELECT seen FROM observations WHERE session=? AND id=?", (session, INDEX)).fetchone()
        return {
            "index_changed": not prior or prior[0] != index["revision"],
            "ref": self.ref(INDEX),
            "index_ref": self.ref(INDEX),
            "revision": index["revision"],
            "text": self.body(index).decode(),
            "changes": notes,
        }

    @staticmethod
    def delivered(db, session, key, revision, title):
        db.execute(
            """INSERT INTO observations VALUES (?,?,?,?,?) ON CONFLICT(session,id)
                   DO UPDATE SET seen=excluded.seen,notified=excluded.notified,title=excluded.title""",
            (session, key, revision, revision, title),
        )
