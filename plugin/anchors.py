"""Current evidence bindings. Store fingerprints only while the citation exists."""
import hashlib

from .documents import document_kind
from .ranges import citations, read_options
from .store import locator


def enabled(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='citation_pins'").fetchone())


def initialize(project, db, key_for):
    if enabled(db):
        return
    db.execute("""CREATE TABLE citation_pins(
        owner TEXT, target TEXT, revision INTEGER, head BLOB, body BLOB,
        PRIMARY KEY(owner, target))""")
    db.execute("""CREATE TRIGGER remove_pins AFTER DELETE ON objects
        BEGIN DELETE FROM citation_pins WHERE owner=old.id; END""")
    # An existing pre-upgrade page may already cite the object about to be edited.
    for row in db.execute("SELECT id FROM objects WHERE media_type=''"):
        sync(project, db, row["id"], key_for)


def digest(text):
    return hashlib.sha256(text.encode()).digest()


def passage(project, row, fragment):
    options, _ = read_options({}, fragment)
    part = locator(options["part"])
    view = options.get("view")
    if "lines" not in part:
        raise ValueError("Not a line range")
    if row["media_type"] and not view and document_kind(row["media_type"], row["filename"]) != "text":
        raise ValueError("Not a text document")
    span = part["lines"]
    return project.text(row, view).splitlines(), span[0] - 1, span[-1]


def sync(project, db, key, key_for):
    owner = db.execute("SELECT file, media_type FROM objects WHERE id=?", (key,)).fetchone()
    if not owner or owner["media_type"]:
        return
    targets = {ref for _, ref in citations(project.text(owner)) if "#" in ref}
    previous = {r[0] for r in db.execute("SELECT target FROM citation_pins WHERE owner=?", (key,))}
    for target in previous - targets:
        db.execute("DELETE FROM citation_pins WHERE owner=? AND target=?", (key, target))
    for target in targets - previous:
        try:
            row = project.get(db, key_for(target))
            lines, start, end = passage(project, row, target.split("#", 1)[1])
        except (ValueError, TypeError, OSError):
            continue
        if end <= len(lines):
            db.execute("INSERT INTO citation_pins VALUES (?,?,?,?,?)",
                       (key, target, row["revision"], digest(lines[start]), digest("\n".join(lines[start:end]))))


def drift(project, db, owner, target, row, fragment):
    if not fragment or not enabled(db):
        return None
    pin = db.execute("SELECT * FROM citation_pins WHERE owner=? AND target=?", (owner, target)).fetchone()
    if not pin or row["revision"] == pin["revision"]:
        return None
    lines, start, end = passage(project, row, fragment)
    if end <= len(lines) and digest("\n".join(lines[start:end])) == pin["body"]:
        return None
    width = end - start
    found = None
    for i in range(len(lines) - width + 1):
        if digest(lines[i]) != pin["head"] or digest("\n".join(lines[i:i+width])) != pin["body"]:
            continue
        if found is not None:
            return {"reason": "ambiguous_citation"}
        found = i
    if found is None:
        return {"reason": "out_of_range" if end > len(lines) else "changed_citation"}
    part = ("search_text=" if fragment.startswith("search_text=") else "") + f"L{found+1}"
    if width > 1:
        part += f"-L{found+width}"
    return {"reason": "moved", "suggested_ref": project.ref(row["id"]) + "#" + part}
