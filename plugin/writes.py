"""Apply single writes and ordered manifests under the same project lock."""
import base64
from contextlib import contextmanager
from datetime import datetime, timezone
import difflib
import hashlib
import json
import mimetypes
from pathlib import Path
import re
from uuid import uuid4

from . import anchors
from .ranges import LINE_END, Sections, citations, validate_bounds
from .check import validate_writes
from .migration import INDEX, ORIGINALS, source_title, store_file
from .documents import document_kind


def now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def revision_number(value):
    if type(value) is not int or value < 1:
        raise ValueError("Expected a positive integer for expected_revision")
    return value


def attachment(req, directory):
    if "attachment_path" in req:
        if "attachment" in req:
            raise ValueError("Supply one attachment")
        source = Path(directory) / req["attachment_path"]
        filename = req.get("attachment_filename") or source.name
        mime = req.get("media_type") or mimetypes.guess_type(filename)[0] or mimetypes.guess_type(source.name)[0]
        data = source
    else:
        asset = req["attachment"]
        if not isinstance(asset, dict) or not isinstance(asset.get("base64"), str):
            raise ValueError("Attachment needs a filename and base64 bytes")
        data = base64.b64decode(asset["base64"], validate=True)
        filename, mime = asset.get("filename"), asset.get("media_type")
    if not mime and isinstance(filename, str):
        mime = mimetypes.guess_type(filename)[0]
    mime = mime or "application/octet-stream"
    if not isinstance(filename, str) or not isinstance(mime, str):
        raise ValueError("Expected a filename and media type string")
    return data, filename, mime


def replace(current, req):
    if "edits" in req:
        if "before" in req or "after" in req:
            raise ValueError("Supply edits or one before/after pair")
        edits = req["edits"]
    else:
        edits = [{"before": req.get("before"), "after": req.get("after")}]
    if not isinstance(edits, list) or not edits:
        raise ValueError("Expected a nonempty edits array")
    spans = []
    sections = None
    if "section" in req:
        validate_bounds({"section": req["section"]})
    for index, edit in enumerate(edits):
        if (
            not isinstance(edit, dict)
            or set(edit) - {"section"} != {"before", "after"}
            or not all(isinstance(v, str) for v in edit.values())
        ):
            raise ValueError(f"Expected before and after strings at edit {index}")
        text, before = current, edit["before"]
        first, stop = 0, len(text)
        error = {"edit_index": index}
        section = edit.get("section", req.get("section"))
        if section is not None:
            if req.get("field", "text") != "text":
                raise ValueError("Section edits require the text field")
            validate_bounds({"section": section})
            if sections is None:
                sections = Sections(current)
            error["section"] = section
            name = section.strip().casefold()
            if name not in sections.spans:
                return None, {**error, "reason": "missing_section"}
            if sections.spans[name] is None:
                return None, {**error, "reason": "ambiguous_section"}
            first, stop = sections.spans[name]
            text, before = sections.text, LINE_END.sub("\n", before)
        start = text.find(before, first, stop)
        if start < 0:
            return None, {**error, "reason": "missing"}
        if text.rfind(before, first, stop) != start:
            return None, {**error, "reason": "ambiguous"}
        end = start + len(before)
        if section is not None:
            start, end = sections.original(start), sections.original(end)
        spans.append((start, end, index, edit["after"]))

    pieces = []
    cursor = 0
    for start, end, index, after in sorted(spans):
        if start < cursor or (not current and len(spans) > 1):
            conflict = {"edit_index": index, "reason": "overlap"}
            scope = edits[index].get("section", req.get("section"))
            if scope is not None:
                conflict["section"] = scope
            return None, conflict
        pieces.extend((current[cursor:start], after))
        cursor = end
    pieces.append(current[cursor:])
    return "".join(pieces), None


def page_title(text):
    line = next((s for s in text.splitlines() if s.strip()), "")
    return line[2:].strip() if line.startswith("# ") else "Untitled"


class Writer:
    def __init__(self, project, db, directory, dry_run):
        self.project, self.db, self.directory = project, db, directory
        self.dry_run = dry_run
        self.new_files, self.obsolete = [], []
        self.dirty = set()
        self.originals = None
        self.prior_targets, self.prior_revisions = {}, {}
        db.execute("""CREATE TABLE IF NOT EXISTS note_metadata(
                      object_id TEXT PRIMARY KEY, arxiv TEXT, updated TEXT, search_text TEXT)""")
        db.execute("""CREATE TRIGGER IF NOT EXISTS forget_metadata AFTER DELETE ON objects
                      BEGIN DELETE FROM note_metadata WHERE object_id=old.id; END""")
        # A previous host may still edit this library. Never report a timestamp
        # from an earlier revision as the update time of the new one.
        db.execute("""CREATE TRIGGER IF NOT EXISTS invalidate_time AFTER UPDATE OF revision ON objects
                      BEGIN UPDATE note_metadata SET updated=NULL WHERE object_id=new.id; END""")

    def save(self, data, binary):
        file = store_file(self.project.root, data, binary)
        self.new_files.append(file)
        return file

    def discard(self, files):
        for file in files:
            if file:
                (self.project.root / file).unlink(missing_ok=True)

    def update(self, key, changes):
        if "file" in changes:
            self.dirty.add(key)
        fields = "".join(f"{field}=?," for field in changes if field != "arxiv")
        values = [value for field, value in changes.items() if field != "arxiv"]
        self.db.execute(f"UPDATE objects SET {fields}revision=revision+1 WHERE id=?", (*values, key))
        self.db.execute("""INSERT INTO note_metadata(object_id,updated) VALUES(?,?)
                           ON CONFLICT(object_id) DO UPDATE SET updated=excluded.updated""", (key, now()))
        if "arxiv" in changes:
            self.db.execute("UPDATE note_metadata SET arxiv=? WHERE object_id=?", (changes["arxiv"], key))
        self.project.changed(self.db)

    def original(self, data):
        """Use a rebuildable shortlist. Actual bytes still decide identity."""
        db = self.db
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='source_digest'").fetchone():
            db.execute("CREATE TABLE source_digest(id TEXT PRIMARY KEY, digest BLOB)")
            db.execute("CREATE INDEX source_by_digest ON source_digest(digest)")
            db.execute("INSERT INTO source_digest(id) SELECT id FROM objects WHERE kind='source' AND media_type=''")
            # Triggers also invalidate entries written by a pre-upgrade host.
            for event in ("INSERT", "UPDATE OF file"):
                name = "add" if event == "INSERT" else "reset"
                db.execute(f"""CREATE TRIGGER {name}_source_digest AFTER {event} ON objects
                    WHEN new.kind='source' AND new.media_type=''
                    BEGIN INSERT OR REPLACE INTO source_digest(id) VALUES(new.id); END""")
            db.execute("""CREATE TRIGGER forget_source_digest AFTER DELETE ON objects
                          BEGIN DELETE FROM source_digest WHERE id=old.id; END""")
        pending = db.execute("""SELECT o.id,o.file FROM source_digest s JOIN objects o ON o.id=s.id
                                WHERE s.digest IS NULL""").fetchall()
        for row in pending:
            actual = hashlib.sha256(self.project.body(row)).digest()
            db.execute("UPDATE source_digest SET digest=? WHERE id=?", (actual, row["id"]))
        key = hashlib.sha256(data).digest()
        for row in db.execute("""SELECT o.id,o.file FROM source_digest s JOIN objects o ON o.id=s.id
                                 WHERE s.digest=? ORDER BY o.rowid""", (key,)):
            if self.project.body(row) == data:
                return self.project.get(db, row["id"]), key
        return None, key

    def create(self, req):
        for key in ("text", "title", "description", "arxiv", "attachment_path", "search_text"):
            if key in req and not isinstance(req[key], str):
                raise ValueError(f"Expected text for {key}")
        asset = "attachment" in req or "attachment_path" in req
        text = req.get("text")
        if asset == (text is not None):
            raise ValueError("Supply text or attachment")
        kind = req.get("kind", "source" if asset else "page")
        if kind not in ("page", "source") or (asset and kind != "source"):
            raise ValueError("Expected page or source")
        if "search_text" in req and (not asset or not req["search_text"].strip()):
            raise ValueError("Supply nonempty search_text with an attachment")
        data, filename, mime = attachment(req, self.directory) if asset else (text.encode(), "", "")
        if kind == "source" and not mime:
            # Text source identity includes original line endings. Earlier writes in
            # this transaction are visible to subsequent entries in the manifest.
            row, digest = self.original(data)
            if row:
                changes = {k: req[k] for k in ("title", "description", "arxiv") if k in req and row[k] != req[k]}
                if row["auto_title"] and "title" in req:
                    changes["auto_title"] = 0
                if changes:
                    self.update(row["id"], changes)
                return self.receipt(row["id"], False)
            filename = uuid4().hex + ".md"
            key = ORIGINALS + "/" + filename
            default_title = source_title(data, filename)
        else:
            key = "objects/" + uuid4().hex
            default_title = filename or page_title(text or "")
        file = self.save(data, bool(mime))
        self.db.execute(
            "INSERT INTO objects VALUES(?,?,?,?,1,?,?,?,?)",
            (key, kind, req.get("title") or default_title, req.get("description", ""),
             filename, mime, file, not req.get("title") and not mime),
        )
        self.db.execute(
            "INSERT INTO note_metadata(object_id,arxiv,updated,search_text) VALUES(?,?,?,?)",
            (key, req.get("arxiv"), now(), req.get("search_text")),
        )
        self.project.changed(self.db)
        if kind == "source" and not mime:
            self.db.execute("UPDATE source_digest SET digest=? WHERE id=?", (digest, key))
        if not mime and "[[" in text:
            self.dirty.add(key)
        return self.receipt(key, True, supplied="search_text" in req)

    def receipt(self, key, created, *, supplied=False):
        row = self.project.get(self.db, key)
        result = self.project.info(row)
        result["created"] = created
        if key.startswith(ORIGINALS + "/"):
            result.update(source_path=key, source_ref=result["ref"])
        if row["kind"] == "source":
            doc = document_kind(row["media_type"], row["filename"])
            result["extraction_status"] = ("ready" if not row["media_type"] or supplied
                                           else "pending" if doc else "unsupported")
        return result

    def guard(self, key, expected, *, brief=False):
        revision_number(expected)
        row = self.db.execute("SELECT revision FROM objects WHERE id=?", (key,)).fetchone()
        if row is None or row["revision"] != expected:
            current = {"ref": self.project.ref(key), "revision": row["revision"] if row else 0}
            if row and not brief:
                current = self.project.info(self.project.get(self.db, key))
            return {**current, "conflict": True, "reason": "revision", "expected_revision": expected}

    def confirm(self, req, key, dest, key_for):
        for obj, field in ((key, "expected_revision"), (dest, "target_revision")):
            if field not in req:
                raise ValueError("Confirmation requires expected_revision and target_revision")
            if conflict := self.guard(obj, req[field]):
                return conflict
        owner = self.project.get(self.db, key)
        row = self.project.get(self.db, dest)
        changed = anchors.confirm(self.project, self.db, owner, row, req["target"], key_for)
        if changed:
            self.update(key, {})
        return {"ref": self.project.ref(key), "revision": owner["revision"] + int(changed),
                "target": req["target"], "target_revision": row["revision"]}

    def merge(self, req, key, keep, key_for):
        """One explicit pair. Repoint parsed local links, never archived originals."""
        if not keep or keep == key:
            raise ValueError("Supply distinct ref and into pages")
        for obj, field in [(key, "expected_revision"), (keep, "into_revision")]:
            if field in req and (conflict := self.guard(obj, req[field])):
                return conflict
        old = self.project.get(self.db, key)
        dest = self.project.get(self.db, keep)
        if (old["kind"] != "page" or dest["kind"] != "page"
                or self.project.body(old) != self.project.body(dest)):
            raise ValueError("Merge requires two pages with identical text")
        kept = self.project.ref(keep)
        changed, edits = [], []
        rows = self.db.execute("SELECT id,kind,file,media_type FROM objects WHERE media_type='' AND id!=?", (key,))
        for row in rows:
            text = self.project.text(row)
            pieces, last = [], 0
            for start, end, target in citations(text, positions=True):
                try:
                    if key_for(target) != key:
                        continue
                except (TypeError, ValueError):
                    continue
                if row["kind"] == "source":
                    raise ValueError("An original source still references this page")
                fragment = target.partition("#")[2]
                if anchors.drift(self.project, self.db, row["id"], target, old, fragment):
                    raise ValueError("Review changed citations before merging")
                pieces.extend([text[last:start], kept + ("#" + fragment if fragment else "")])
                last = end
            if pieces:
                edits.append((row["id"], text, "".join(pieces) + text[last:]))
        for owner, before, after in edits:
            result = self.apply(dict(op="edit", before=before, after=after), owner)
            changed.append({k: result[k] for k in ("ref", "revision", "diff") if k in result})
        return {**self.apply(dict(op="delete"), key), "into": kept, "rewritten": changed}

    def remember(self, row, field, current):
        """First preimage per changed field. Visible only to this transaction."""
        snapshot = self.originals.setdefault(row["id"], {})
        if field == "text":
            snapshot.setdefault("text", current)
        if field == "title" or (field == "text" and row["auto_title"]):
            snapshot.setdefault("title", row["title"])
            snapshot.setdefault("auto_title", bool(row["auto_title"]))
        if field == "description":
            snapshot.setdefault(field, current)
        if field == "arxiv" and "arxiv" not in snapshot and "unset_arxiv" not in snapshot:
            if row[field] is None:
                snapshot["unset_arxiv"] = True
            else:
                snapshot[field] = row[field]

    def recovery(self):
        ops = []
        for key, snapshot in self.originals.items():
            row = self.project.get(self.db, key)
            ops.append(dict(op="restore", ref=self.project.ref(key),
                            expected_revision=row["revision"], snapshot=snapshot))
        return dict(project=self.project.project, atomic=True, operations=ops)

    def restore(self, req, row):
        if "expected_revision" not in req:
            raise ValueError("Restore requires expected_revision")
        fields = req.get("snapshot")
        if not isinstance(fields, dict) or not fields:
            raise ValueError("Restore requires a nonempty snapshot")
        changes = {}
        diffs = []
        key = row["id"]
        for field, value in fields.items():
            if field in ("auto_title", "unset_arxiv"):
                if type(value) is not bool:
                    raise ValueError("Expected a boolean for " + field)
            elif field not in ("text", "description", "title", "arxiv") or not isinstance(value, str):
                raise ValueError("Invalid restore field")
        if ("auto_title" in fields) != ("title" in fields):
            raise ValueError("Restore title together with auto_title")
        if "unset_arxiv" in fields and ("arxiv" in fields or not fields["unset_arxiv"]):
            raise ValueError("Restore arxiv or set unset_arxiv=true")
        if "text" in fields and row["media_type"]:
            raise ValueError("Cannot restore text over a file")
        for name, value in fields.items():
            field = "arxiv" if name == "unset_arxiv" else name
            if name == "unset_arxiv":
                value = None
            old = self.project.body(row).decode() if field == "text" else row[field]
            if old == value:
                continue
            if self.dry_run:
                diffs.extend(difflib.unified_diff(str(old).split("\n"), str(value).split("\n"),
                                                  field, field, lineterm=""))
            if field == "text":
                self.obsolete.append(row["file"])
                self.prior_revisions.setdefault(key, row["revision"])
                # A removed citation has lost its binding. Reinstating old text
                # alone cannot endorse a later revision of the cited material.
                self.prior_targets.setdefault(key, set()).update(anchors.targets(old) | anchors.targets(value))
                changes["file"] = self.save(value.encode(), False)
                if row["auto_title"] and "title" not in fields:
                    changes["title"] = (source_title(value.encode(), row["filename"]) if row["kind"] == "source"
                                        else page_title(value))
            else:
                changes[field] = value
        if changes:
            self.update(key, changes)
        result = self.project.info(self.project.get(self.db, key))
        if self.dry_run:
            result["diff"] = "\n".join(diffs)
        return result

    def apply(self, req, key=None):
        if req["op"] == "create":
            if "expected_revision" in req:
                raise ValueError("expected_revision requires an edit or delete")
            return self.create(req)
        if "expected_revision" in req:
            conflict = self.guard(key, req["expected_revision"])
            if conflict:
                return conflict
        row = self.project.get(self.db, key)
        if req["op"] == "restore":
            return self.restore(req, row)
        if req["op"] == "delete":
            self.obsolete.append(row["file"])
            if key == INDEX:
                self.update(key, {"file": ""})
            else:
                self.db.execute("DELETE FROM objects WHERE id=?", (key,))
                self.project.changed(self.db)
            return {"ref": self.project.ref(key), "deleted": True, "revision": row["revision"] + (key == INDEX)}

        field = req.get("field", "text")
        if field not in ("text", "title", "description", "arxiv"):
            raise ValueError("Expected text, title, description or arxiv")
        if field == "text" and row["media_type"]:
            raise ValueError("Use description or title for media")
        current = self.project.body(row).decode() if field == "text" else row[field] or ""
        updated, conflict = replace(current, req)
        if conflict:
            if "section" not in conflict:
                conflict["current"] = current
            return {**self.project.info(row), "conflict": True, "field": field, **conflict}
        if updated != current:
            if self.originals is not None:
                self.remember(row, field, current)
            if field == "text":
                self.obsolete.append(row["file"])
                if key not in self.dirty:
                    self.prior_revisions[key] = row["revision"]
                    if "[[" in current:
                        self.prior_targets[key] = anchors.targets(current)
                data = updated.encode()
                changes = {"file": self.save(data, False)}
                if row["auto_title"]:
                    changes["title"] = (source_title(data, row["filename"]) if row["kind"] == "source"
                                        else page_title(updated))
            else:
                changes = {field: updated}
                if field == "title":
                    changes["auto_title"] = 0
            self.update(key, changes)
        result = self.project.info(self.project.get(self.db, key))
        if self.dry_run:
            result["diff"] = "\n".join(difflib.unified_diff(
                current.split("\n"), updated.split("\n"), field, field, lineterm=""))
        return result


@contextmanager
def writing(project, directory, key_for, dry_run=False):
    """Keep old bytes until commit. On rollback remove only newly allocated files."""
    committed = False
    with project.transaction(write=True) as db:
        writer = Writer(project, db, directory, dry_run)
        try:
            anchors.initialize(project, db, key_for)
            db.execute("CREATE INDEX IF NOT EXISTS pending_citations ON citation_pins(owner) WHERE head IS NULL")
            yield writer
            if dry_run or not db.in_transaction:
                db.rollback()
            else:
                anchors.finish(writer, key_for)
                db.commit()
                committed = True
        finally:
            writer.discard(writer.obsolete if committed else writer.new_files)


def expand_links(operation, aliases):
    """Only expand explicit references in new prose, never in original sources or match strings."""
    def expand(value):
        def lookup(match):
            if match[1] not in aliases:
                raise ValueError("Unknown batch alias: " + match[1])
            return aliases[match[1]]
        return re.sub(r"\{\{ref:([\w.-]+)\}\}", lookup, value) if isinstance(value, str) else value

    item = dict(operation)
    if item["op"] == "create" and item.get("kind", "page") == "page" and "text" in item:
        item["text"] = expand(item["text"])
    if "after" in item:
        item["after"] = expand(item["after"])
    if isinstance(item.get("edits"), list):
        item["edits"] = [{**e, "after": expand(e["after"])} if isinstance(e, dict) and "after" in e else e
                         for e in item["edits"]]
    return item


FIELDS = {
    "create": {"text", "kind", "title", "description", "attachment", "attachment_path", "attachment_filename",
               "media_type", "search_text", "arxiv", "alias"},
    "edit": {"ref", "field", "edits", "before", "after", "expected_revision", "section"},
    "delete": {"ref", "expected_revision"},
    "check_revision": {"ref", "expected_revision"},
    "restore": {"ref", "expected_revision", "snapshot"},
    "merge": {"ref", "into", "expected_revision", "into_revision"},
    "confirm_citation": {"ref", "target", "expected_revision", "target_revision"},
}


def apply_item(writer, index, item, key_for, guard, aliases):
    db = writer.db
    op = item.get("op") if isinstance(item, dict) else None
    result = {"index": index, "op": op, "ok": False, "ref": None, "revision": None,
              "error": None, "conflict": False}
    new, old = len(writer.new_files), len(writer.obsolete)
    db.execute("SAVEPOINT item")
    try:
        if not isinstance(op, str) or op not in FIELDS:
            raise ValueError("Unknown operation. Expected " + ", ".join(FIELDS))
        if op == "create" and "attachment_error" in item:
            raise ValueError(item["attachment_error"])
        unknown = set(item) - FIELDS[op] - {"op"}
        if unknown:
            raise ValueError("Unknown operation field: " + min(unknown))
        key = None
        if op != "create":
            result["ref"] = item.get("ref")
            key = key_for(item.get("ref"))
            result["ref"] = writer.project.ref(key)
        alias = item.get("alias")
        if "alias" in item and (not isinstance(alias, str) or not re.fullmatch(r"[\w.-]+", alias) or alias in aliases):
            raise ValueError("Expected a unique batch alias")
        if op == "check_revision":
            version = item.get("expected_revision")
            receipt = guard(key) or writer.guard(key, version, brief=True) or {"revision": version}
        elif op == "merge":
            keep = key_for(item["into"]) if "into" in item else None
            source, destination = guard(key), guard(keep)
            receipt = source or destination or writer.merge(item, key, keep, key_for)
        elif op == "confirm_citation":
            dest = key_for(item.get("target"))
            source, destination = guard(key), guard(dest)
            receipt = source or destination or writer.confirm(item, key, dest, key_for)
        else:
            receipt = guard(key) or writer.apply(expand_links(item, aliases), key)
        # A batch response never repeats page bodies, even for conflicts.
        for field in ("ref", "revision", "created", "deleted", "conflict", "reason", "edit_index", "section",
                      "expected_revision", "diff", "extraction_status", "into", "rewritten", "target", "target_revision"):
            if field in receipt:
                result[field] = receipt[field]
        if result["conflict"]:
            result["error"] = receipt["reason"]
        else:
            result["ok"] = True
            if alias:
                aliases[alias] = receipt["ref"]
    except (ValueError, TypeError, OSError) as exc:
        db.execute("ROLLBACK TO item")
        writer.discard(writer.new_files[new:])
        del writer.new_files[new:]
        del writer.obsolete[old:]
        result["error"] = (exc.strerror or type(exc).__name__) if isinstance(exc, OSError) else str(exc)
    finally:
        db.execute("RELEASE item")
    return result


def batch(project, req, key_for, directory, resolve):
    operations = req.get("operations")
    if not isinstance(operations, list) or not operations:
        raise ValueError("Supply a nonempty operations array")
    dry_run, atomic = req.get("dry_run", False), req.get("atomic", True)
    if type(dry_run) is not bool or type(atomic) is not bool:
        raise ValueError("Expected boolean dry_run and atomic")
    validate = req.get("validate_links", False)
    if type(validate) is not bool or (validate and not atomic):
        raise ValueError("validate_links requires an atomic batch and a boolean")
    if not atomic and any(isinstance(op, dict) and op.get("op") == "check_revision" for op in operations):
        raise ValueError("check_revision requires an atomic batch")
    recoverable = req.get("return_undo", False)
    if type(recoverable) is not bool or (recoverable and
            (not atomic or any(not isinstance(op, dict) or op.get("op") not in ("edit", "check_revision")
                               for op in operations))):
        raise ValueError("return_undo requires an atomic batch of edits")
    if "reason" in req and not isinstance(req["reason"], str):
        raise ValueError("Expected text for reason")
    token = req.get("idempotency_key")
    if token is not None and (not isinstance(token, str) or not token.strip()):
        raise ValueError("Expected a nonempty idempotency_key")
    expected = req.get("expected_revision", {})
    if not isinstance(expected, dict):
        raise ValueError("Expected a ref to revision map")
    guards = {}
    for ref, version in expected.items():
        key = key_for(ref)
        if key in guards and guards[key] != version:
            raise ValueError("Inconsistent expected_revision")
        guards[key] = revision_number(version)

    with writing(project, directory, key_for, dry_run) as writer:
        db = writer.db
        if token and not dry_run:
            # Store a fingerprint and compact receipts only, never prior text or patches.
            manifest = [operations, atomic, expected] + ([True] if validate else [])
            fingerprint = hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()
            db.execute("CREATE TABLE IF NOT EXISTS retries(key TEXT PRIMARY KEY, fingerprint TEXT, result TEXT)")
            prior = db.execute("SELECT fingerprint,result FROM retries WHERE key=?", (token,)).fetchone()
            if prior:
                if prior["fingerprint"] != fingerprint:
                    raise ValueError("idempotency_key already used with different operations")
                receipt = {**json.loads(prior["result"]), "replayed": True}
                if "reason" in req:
                    receipt["reason"] = req["reason"]
                return receipt
        if recoverable:
            writer.originals = {}

        # Map guards describe the input snapshot. Per-operation guards describe
        # the revision at that step, including edits earlier in this batch.
        guards = {key: writer.guard(key, version, brief=True) for key, version in guards.items()}
        unmatched = set(guards)

        def guard(key):
            # A merge or confirmation guards two refs. A conflict names just one.
            unmatched.discard(key)
            return guards.get(key)

        aliases = {}
        items = [apply_item(writer, i, item, key_for, guard, aliases) for i, item in enumerate(operations)]
        if unmatched:
            raise ValueError("expected_revision contains a ref without a matching operation")
        if validate and all(r["ok"] for r in items):
            anchors.finish(writer, key_for)
            validate_writes(writer, items, resolve)
            writer.dirty.clear()
            writer.prior_revisions.clear()
        ok = all(r["ok"] for r in items)
        if atomic and not ok:
            db.rollback()
            for item in items:
                if item["ok"]:
                    item.update(ok=False, error="rolled_back", revision=None)
                    if item["op"] == "create":
                        item["ref"] = None
                    item.pop("created", None)
                    item.pop("deleted", None)
                    item.pop("rewritten", None)
        committed = not dry_run and any(r["ok"] and r["op"] != "check_revision" for r in items)
        result = {"ok": ok, "committed": committed, "atomic": atomic, "dry_run": dry_run,
                  "replayed": False, "items": items}
        if token and committed:
            db.execute("INSERT INTO retries VALUES(?,?,?)", (token, fingerprint, json.dumps(result)))
        # Never persist caller-held recovery data or explanations in retries.
        if committed and writer.originals:
            result["undo"] = writer.recovery()
        if "reason" in req:
            result["reason"] = req["reason"]
        return result
