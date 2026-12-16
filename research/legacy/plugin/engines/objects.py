"""Editable wiki objects. SQLite owns identity and revision, local files own content."""
import base64
from contextlib import contextmanager
import fnmatch
import sqlite3
import math
import re
from uuid import uuid4

INDEX = "objects/index"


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
            if key == "time" and len(value) == 2 and all(type(v) in (int, float) and math.isfinite(v) for v in value) and 0 <= value[0] < value[1]:
                return part
            if all(type(v) is int for v in value):
                if key == "lines" and len(value) in (1, 2) and 0 < value[0] <= value[-1]:
                    return part
                if key == "xywh" and len(value) == 4 and min(value[:2]) >= 0 and min(value[2:]) > 0:
                    return part
    raise ValueError("Expected a line, time, xywh or page locator")


class Objects:
    def __init__(self, memory, project, qualify):
        self.memory = memory
        self.project = project
        self.ref = lambda key: qualify(project, key)
        self.files = memory.root / "objects"

    @contextmanager
    def transaction(self):
        with self.memory.connection() as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS objects
                (id TEXT PRIMARY KEY, kind TEXT, title TEXT, description TEXT, revision INTEGER,
                 filename TEXT, media_type TEXT, file TEXT)""")
            db.execute("INSERT OR IGNORE INTO objects VALUES (?, 'index','INDEX','',1,'','','')", (INDEX,))
            db.execute("""CREATE TABLE IF NOT EXISTS observations
                (session TEXT, id TEXT, seen INTEGER, notified INTEGER, title TEXT, PRIMARY KEY(session,id))""")
            yield db

    def info(self, row):
        key = "INDEX.md" if row["id"] == INDEX else row["id"]
        fields = ("kind", "title", "description", "revision", "filename", "media_type")
        return {"project": self.project, "ref": self.ref(key), **{field: row[field] for field in fields}}

    def body(self, row):
        return (self.files / row["file"]).read_bytes() if row["file"] else b""

    def store_file(self, data, binary):
        self.files.mkdir(exist_ok=True)
        name = uuid4().hex + (".bin" if binary else ".md")
        (self.files / name).write_bytes(data)
        return name

    def create(self, req):
        attached = "attachment" in req
        if attached == ("text" in req):
            raise ValueError("Supply text or attachment")
        kind = req.get("kind", "source" if attached else "page")
        if kind not in ("page", "source") or attached and kind != "source":
            raise ValueError("Expected page or source")
        if attached:
            asset = req["attachment"]
            if not isinstance(asset, dict):
                raise ValueError("Expected an attachment object")
            if not isinstance(asset.get("filename"), str) or not isinstance(asset.get("base64"), str):
                raise ValueError("Attachment needs a filename and base64 bytes")
            if asset.get("media_type") is not None and not isinstance(asset["media_type"], str):
                raise ValueError("Expected a media type string")
            data = base64.b64decode(asset["base64"], validate=True)
            filename, mime = asset["filename"], asset.get("media_type") or "application/octet-stream"
        else:
            data, filename, mime = req["text"].encode(), "", ""
        key = "objects/" + uuid4().hex
        if not attached and not req.get("title"):
            heading = next((line for line in req["text"].splitlines() if line.strip()), "")
            if heading.startswith("# "):
                req = {**req, "title": heading[2:].strip()}
        with self.transaction() as db:
            file = self.store_file(data, attached)
            db.execute("INSERT INTO objects VALUES (?,?,?,?,1,?,?,?)", (key, kind,
                       req.get("title", filename or "Untitled"), req.get("description", ""), filename, mime, file))
            return self.info(self.get(db, key))

    @staticmethod
    def get(db, key):
        row = db.execute("SELECT * FROM objects WHERE id=?", (key,)).fetchone()
        if not row:
            raise ValueError("Unknown object reference")
        return row

    def read(self, key, session=None, part=None, delivery=None):
        with self.transaction() as db:
            row = self.get(db, key)
            result = self.info(row)
            part = locator(part)
            mime = row["media_type"]
            if mime and (delivery == "description" or delivery == "images" and not mime.startswith("image/")):
                return {**result, "representation": "description", "part": part}
            data = self.body(row)
            if row["media_type"]:
                result.update(representation="original", data=base64.b64encode(data).decode(), part=part)
            else:
                text = data.decode()
                if part and "lines" in part:
                    first, last = part["lines"][0], part["lines"][-1]
                    text = "\n".join(text.splitlines()[first-1:last])
                result.update(representation="text", text=text, part=part)
            if session and not (delivery == "host-files" and mime and not mime.startswith("image/")):
                db.execute("""INSERT INTO observations VALUES (?,?,?,?,?) ON CONFLICT(session,id)
                    DO UPDATE SET seen=excluded.seen, notified=excluded.notified, title=excluded.title""",
                    (session, key, row["revision"], row["revision"], row["title"]))
            return result

    def edit(self, key, req):
        field = req.get("field", "text")
        if field not in ("text", "title", "description"):
            raise ValueError("Expected text, title or description")
        old_file = None
        with self.transaction() as db:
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
                return {**self.info(row), "conflict": True, "field": field, "current": current,
                        "edit_index": index, "reason": reason}

            spans = []
            for index, edit in enumerate(edits):
                if (not isinstance(edit, dict) or set(edit) != {"before", "after"}
                        or not all(isinstance(v, str) for v in edit.values())):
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
                    field, updated = "file", self.store_file(updated.encode(), False)
                db.execute(f"UPDATE objects SET {field}=?, revision=revision+1 WHERE id=?", (updated, key))
            result = self.info(self.get(db, key))
        if old_file:
            (self.files / old_file).unlink(missing_ok=True)
        return result

    def delete(self, key):
        with self.transaction() as db:
            row = self.get(db, key)
            if key == INDEX:
                db.execute("UPDATE objects SET file='',revision=revision+1 WHERE id=?", (key,))
            else:
                db.execute("DELETE FROM objects WHERE id=?", (key,))
        if row["file"]:
            (self.files / row["file"]).unlink(missing_ok=True)
        return {"ref": self.ref(key), "deleted": True}

    def catalog(self):
        with self.memory.connection() as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='objects'").fetchone():
                return []
            rows = db.execute("SELECT id, kind, title, description FROM objects WHERE id != ? ORDER BY rowid", (INDEX,))
            return [{"ref": self.ref(key), "kind": kind, "title": title, "description": description}
                    for key, kind, title, description in rows]

    def overview(self):
        # Only sample titles for startup. The complete catalog is available on request.
        with self.memory.connection() as db:
            count, = db.execute("SELECT count(*) FROM objects WHERE id != ?", (INDEX,)).fetchone()
            titles = db.execute("SELECT DISTINCT title FROM objects WHERE id != ? ORDER BY title LIMIT 6", (INDEX,))
            sample = [title for title, in titles]
            if count > len(sample):
                sample.append("…")
            return count, sample

    @staticmethod
    def match(fields, terms):
        matched = set()
        snippet = None
        for field in fields:
            folded = field.casefold()
            for query, term in terms.items():
                if term in folded:
                    matched.add(query)
                    if snippet is None:
                        snippet = field
            if len(matched) == len(terms):
                break
        if matched:
            return {"snippet": snippet, "matched_queries": [q for q in terms if q in matched]}

    def search(self, req, terms=None):
        query = req.get("query", "").casefold()
        with self.transaction() as db:
            hits = []
            for row in db.execute("SELECT * FROM objects ORDER BY rowid"):
                if req.get("kind") and row["kind"] != req["kind"]:
                    continue
                if req.get("media_type") and not fnmatch.fnmatchcase(row["media_type"], req["media_type"]):
                    continue
                fields = [row[k] for k in ("title", "filename", "description")]
                if not row["media_type"]:
                    fields += self.body(row).decode().splitlines()
                match = self.match(fields, terms or {query: query})
                if match:
                    if terms is None:
                        del match["matched_queries"]
                    hits.append({**self.info(row), **match})
            return hits

    def context(self, session):
        with self.transaction() as db:
            index = self.get(db, INDEX)
            notes = []
            for row in db.execute("""SELECT obs.id,obs.title,obs.seen,obs.notified,o.revision,o.title AS current_title
                    FROM observations obs LEFT JOIN objects o ON obs.id=o.id WHERE session=?
                    AND obs.id!=? AND obs.notified!=coalesce(o.revision,0)""", (session, INDEX)):
                notes.append({"ref": self.ref(row["id"]), "title": row["current_title"] or row["title"],
                              "seen": row["seen"], "revision": row["revision"] or 0, "change": "updated" if row["revision"] else "deleted"})
            prior = db.execute("SELECT seen FROM observations WHERE session=? AND id=?", (session, INDEX)).fetchone()
            return {"index_changed": not prior or prior[0] != index["revision"],
                    "ref": self.ref(INDEX), "index_ref": self.ref("INDEX.md"),
                    "revision": index["revision"], "text": self.body(index).decode(), "changes": notes}

    def delivered(self, session, key, revision, title):
        with self.transaction() as db:
            db.execute("""INSERT INTO observations VALUES (?,?,?,?,?) ON CONFLICT(session,id)
                       DO UPDATE SET seen=excluded.seen,notified=excluded.notified,title=excluded.title""",
                       (session, key, revision, revision, title))

    def acknowledge(self, session, changes):
        with self.transaction() as db:
            for change in changes:
                key = change["ref"].rsplit("/", 1)[-1]
                db.execute("UPDATE observations SET notified=? WHERE session=? AND id=? AND seen=?",
                           (change["revision"], session, "objects/" + key, change["seen"]))
