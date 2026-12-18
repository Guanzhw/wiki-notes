"""A project has one current collection. SQLite owns identity, files own the bytes."""

import base64
import fnmatch
import hashlib
import math
import re
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

from .documents import decode_text, document_kind, read_pdf
from .document_search import find_body, pdf_body, prepare_pdfs
from .migration import (
    INDEX,
    ORIGINALS,
    initialize,
    native,
    select,
    source_title,
    store_file,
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


def search_rank(hit):
    terms = {q.casefold() for q in hit["matched_queries"]}
    names = (hit["title"].casefold(), hit["filename"].casefold())
    desc = hit["description"].casefold()
    return (
        len(terms),
        any(name in terms for name in names if name),
        sum(any(term in name for name in names) for term in terms),
        sum(term in desc for term in terms),
    )


def project_digest(project):
    if re.fullmatch("repo-[0-9a-f]{64}", project):
        return project[5:]
    return hashlib.sha256(project.encode()).hexdigest()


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
        fields = ("kind", "title", "description", "revision", "filename", "media_type")
        return {"project": self.project, "ref": self.ref(row["id"]), **{field: row[field] for field in fields}}

    def body(self, row):
        return (self.root / row["file"]).read_bytes() if row["file"] else b""

    @staticmethod
    def changed(db):
        db.execute("UPDATE state SET version=version+1")

    def create(self, req):
        asset = req.get("attachment")
        text = req.get("text")
        if (asset is not None) == (text is not None):
            raise ValueError("Supply text or attachment")
        kind = req.get("kind", "source" if asset is not None else "page")
        if kind not in ("page", "source") or (asset is not None and kind != "source"):
            raise ValueError("Expected page or source")
        if asset is not None:
            if (
                not isinstance(asset, dict)
                or not isinstance(asset.get("base64"), str)
                or not isinstance(asset.get("filename"), str)
            ):
                raise ValueError("Attachment needs a filename and base64 bytes")
            data = base64.b64decode(asset["base64"], validate=True)
            filename, mime = asset["filename"], asset.get("media_type") or "application/octet-stream"
            if not isinstance(mime, str):
                raise ValueError("Expected a media type string")
        else:
            data, filename, mime = text.encode(), "", ""
        with self.transaction(write=True) as db:
            if kind == "source" and not mime:
                # Use the original bytes, including CRLF, for source identity.
                for row in db.execute("SELECT * FROM objects WHERE kind='source' AND media_type='' "):
                    if (self.root / row["file"]).stat().st_size == len(data) and self.body(row) == data:
                        title = req.get("title", row["title"])
                        desc = req.get("description", row["description"])
                        auto = row["auto_title"] and "title" not in req
                        if (title, desc, auto) != (row["title"], row["description"], row["auto_title"]):
                            db.execute(
                                "UPDATE objects SET title=?,description=?,auto_title=?,revision=revision+1 WHERE id=?",
                                (title, desc, auto, row["id"]),
                            )
                            self.changed(db)
                        return self.receipt(db, row["id"], False)
                filename = uuid4().hex + ".md"
                key = ORIGINALS + "/" + filename
                default_title = source_title(data, filename)
            else:
                key = "objects/" + uuid4().hex
                line = next((s for s in (text or "").splitlines() if s.strip()), "")
                default_title = filename or (line[2:].strip() if line.startswith("# ") else "Untitled")
            file = store_file(self.root, data, bool(mime))
            db.execute(
                "INSERT INTO objects VALUES(?,?,?,?,1,?,?,?,?)",
                (
                    key,
                    kind,
                    req.get("title") or default_title,
                    req.get("description", ""),
                    filename,
                    mime,
                    file,
                    not req.get("title") and not mime,
                ),
            )
            self.changed(db)
            return self.receipt(db, key, True)

    def receipt(self, db, key, created):
        result = self.info(self.get(db, key))
        if key.startswith(ORIGINALS + "/"):
            result.update(source_path=key, source_ref=result["ref"], created=created)
        return result

    @staticmethod
    def get(db, key):
        row = db.execute("SELECT * FROM objects WHERE id=?", (key,)).fetchone()
        if not row:
            raise ValueError("Unknown object reference")
        return row

    def read_row(self, db, key, session=None, part=None, delivery=None):
        row = self.get(db, key)
        result = self.info(row)
        part = locator(part)
        mime = row["media_type"]
        # A bridge read without a host delivery mode still returns the exact original.
        doc = document_kind(mime, row["filename"]) if mime and delivery in ("images", "text", "host-files", "mcp") else None
        result["part"] = part
        if doc == "pdf":
            result.update(read_pdf(self.root / row["file"], (part or {}).get("page"), delivery != "text"))
        elif not mime or doc == "text":
            data = self.body(row)
            text = decode_text(data, mime) if mime else data.decode()
            if part and "lines" in part:
                first, last = part["lines"][0], part["lines"][-1]
                text = "\n".join(text.splitlines()[first - 1 : last])
            result.update(representation="text", text=text)
        elif delivery in ("description", "text") or (delivery == "images" and not mime.startswith("image/")):
            return {**result, "representation": "description"}
        else:
            result.update(representation="original", data=base64.b64encode(self.body(row)).decode())
        forwarded = (
            delivery == "host-files" and result["representation"] == "original" and not mime.startswith("image/")
        )
        if session and not forwarded:
            self.delivered(db, session, key, row["revision"], row["title"])
        return result

    def edit(self, key, req):
        field = req.get("field", "text")
        if field not in ("text", "title", "description"):
            raise ValueError("Expected text, title or description")
        old_file = None
        with self.transaction(write=True) as db:
            row = self.get(db, key)
            if field == "text" and row["media_type"]:
                raise ValueError("Use description or title for media")
            current = self.body(row).decode() if field == "text" else row[field]
            if "edits" in req:
                if "before" in req or "after" in req:
                    raise ValueError("Supply edits or one before/after pair")
                edits = req["edits"]
            else:
                edits = [{"before": req.get("before"), "after": req.get("after")}]
            if not isinstance(edits, list) or not edits:
                raise ValueError("Expected a nonempty edits array")

            def conflict(index, reason):
                return {
                    **self.info(row),
                    "conflict": True,
                    "field": field,
                    "current": current,
                    "edit_index": index,
                    "reason": reason,
                }

            spans = []
            for index, edit in enumerate(edits):
                if (
                    not isinstance(edit, dict)
                    or set(edit) != {"before", "after"}
                    or not all(isinstance(v, str) for v in edit.values())
                ):
                    raise ValueError(f"Expected before and after strings at edit {index}")
                before = edit["before"]
                start = current.find(before)
                if start < 0:
                    return conflict(index, "missing")
                if current.rfind(before) != start:
                    return conflict(index, "ambiguous")
                spans.append((start, start + len(before), index, edit["after"]))

            pieces = []
            cursor = 0
            for start, end, index, after in sorted(spans):
                if start < cursor or (not current and len(spans) > 1):
                    return conflict(index, "overlap")
                pieces.extend((current[cursor:start], after))
                cursor = end
            pieces.append(current[cursor:])
            updated = "".join(pieces)
            if updated != current:
                if field == "text":
                    old_file = row["file"]
                    data = updated.encode()
                    field, updated = "file", store_file(self.root, data, False)
                    if row["auto_title"]:
                        if row["kind"] == "source":
                            title = source_title(data, row["filename"])
                        else:
                            line = next((s for s in data.decode().splitlines() if s.strip()), "")
                            title = line[2:].strip() if line.startswith("# ") else "Untitled"
                        db.execute("UPDATE objects SET title=? WHERE id=?", (title, key))
                elif field == "title":
                    db.execute("UPDATE objects SET auto_title=0 WHERE id=?", (key,))
                db.execute(f"UPDATE objects SET {field}=?, revision=revision+1 WHERE id=?", (updated, key))
                self.changed(db)
            result = self.info(self.get(db, key))
        if old_file:
            (self.root / old_file).unlink(missing_ok=True)
        return result

    def delete(self, key):
        with self.transaction(write=True) as db:
            row = self.get(db, key)
            if key == INDEX:
                db.execute("UPDATE objects SET file='',revision=revision+1 WHERE id=?", (key,))
            else:
                db.execute("DELETE FROM objects WHERE id=?", (key,))
            self.changed(db)
        if row["file"]:
            (self.root / row["file"]).unlink(missing_ok=True)
        return {"ref": self.ref(key), "deleted": True}

    def catalog(self, db, *, after=0, limit=-1, newest=False):
        # Insertion order is independent of titles. A deleted cursor row need not exist.
        query = "SELECT rowid,id,kind,title,description FROM objects WHERE id!=? AND rowid>? ORDER BY rowid"
        query += " DESC LIMIT ?" if newest else " LIMIT ?"
        for pos, key, kind, title, desc in db.execute(query, (INDEX, after, limit)):
            yield pos, {"ref": self.ref(key), "kind": kind, "title": title, "description": desc}

    def preview(self, db):
        return [item for _, item in self.catalog(db, limit=6, newest=True)]

    def list_page(self, limit, cursor):
        if type(limit) is not int or limit < 1:
            raise ValueError("Expected a positive integer for limit")
        if cursor is not None and (not isinstance(cursor, str) or not cursor.isdecimal()):
            raise ValueError("Use the next_cursor returned by wiki_list")
        # INDEX has a logical position before all notes, regardless of migration order.
        rows = []
        if cursor is None:
            rows.append((0, {"ref": self.ref(INDEX), "kind": "index",
                             "title": "Project INDEX", "description": "Navigation"}))
        with self.transaction() as db:
            rows.extend(self.catalog(db, after=int(cursor or 0), limit=limit + 1 - len(rows)))
        more = len(rows) > limit
        return [item for _, item in rows[:limit]], str(rows[limit-1][0]) if more else None

    def search(self, req, queries):
        terms = {query: query.casefold() for query in queries}
        attachments = req.get("attachments", "include")
        if attachments not in ("include", "metadata", "refresh"):
            raise ValueError("Expected include, metadata or refresh for attachments")
        scan = bool(terms) and attachments != "metadata" and req.get("kind") in (None, "source")
        stamps = prepare_pdfs(self, req.get("media_type"), attachments == "refresh") if scan else {}
        warnings = []
        hits = []
        with self.transaction() as db:
            for row in db.execute("SELECT * FROM objects ORDER BY rowid"):
                if req.get("kind") and row["kind"] != req["kind"]:
                    continue
                if req.get("media_type") and not fnmatch.fnmatchcase(row["media_type"], req["media_type"]):
                    continue
                fields = [row[k] for k in ("title", "filename", "description")]
                if row["id"].startswith(ORIGINALS + "/"):
                    fields.append(row["id"])
                if terms and not row["media_type"]:
                    fields += self.body(row).decode().splitlines()
                matched, snippet = set(), None
                for field in fields:
                    folded = field.casefold()
                    for query, term in terms.items():
                        if term in folded:
                            matched.add(query)
                            if snippet is None:
                                snippet = field
                    if len(matched) == len(terms):
                        break
                evidence = {}
                if scan and row["media_type"]:
                    doc = document_kind(row["media_type"], row["filename"])
                    issues = []
                    if doc == "pdf":
                        body, issues = pdf_body(db, row["file"], stamps)
                    elif doc == "text":
                        try:
                            body = decode_text(self.body(row), row["media_type"])
                        except (ValueError, OSError):
                            body, issues = "", ["Cannot read or decode the text attachment."]
                    if doc:
                        ref = self.ref(row["id"])
                        extra, evidence = find_body(body, terms, doc == "pdf", ref)
                        matched.update(extra)
                        if issues:
                            warnings.append({"ref": ref, "title": row["title"], "warnings": issues})
                            evidence["warnings"] = issues
                if matched or not terms:
                    hits.append(
                        {
                            **self.info(row),
                            "snippet": snippet,
                            "matched_queries": [q for q in terms if q in matched],
                            **evidence,
                        }
                    )
        if terms:
            hits.sort(key=search_rank, reverse=True)
        if "limit" in req:
            limit = req["limit"]
            if type(limit) is not int or limit < 1:
                raise ValueError("Expected a positive integer for limit")
            hits = hits[:limit]
        output = req.get("format", "compact")
        if output == "refs":
            return [hit["ref"] for hit in hits]
        if output == "compact":
            keys = ("ref", "title", "matched_queries", "match_ref", "warnings")
            return [{k: hit[k] for k in keys if k in hit} for hit in hits]
        if output == "details":
            return hits
        if output == "report":
            return {"items": hits, "warnings": warnings}
        raise ValueError("Expected compact, details, refs or report for search format")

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
