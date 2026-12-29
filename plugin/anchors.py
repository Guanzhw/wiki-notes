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
        sync(project, db, row["id"], key_for, legacy=True)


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


def targets(text):
    return {ref for _, ref in citations(text) if "#" in ref}


def bind(project, db, owner, target, row, *, confirm=False):
    lines, start, end = passage(project, row, target.split("#", 1)[1])
    # A missing passage is not evidence. Only the write that first makes the
    # entire range available can establish its initial binding automatically.
    if end > len(lines):
        if confirm:
            raise ValueError("Cannot confirm a range beyond the current text")
        head = body = None
    else:
        head = digest(lines[start])
        body = digest("\n".join(lines[start:end]))
    if confirm and db.execute("SELECT 1 FROM citation_pins WHERE owner=? AND target=? AND body=?",
                              (owner, target, body)).fetchone():
        return False
    db.execute("INSERT OR REPLACE INTO citation_pins VALUES (?,?,?,?,?)",
               (owner, target, row["revision"], head, body))
    return True


def sync(project, db, key, key_for, prior=(), *, legacy=False):
    owner = db.execute("SELECT file, media_type FROM objects WHERE id=?", (key,)).fetchone()
    if not owner or owner["media_type"]:
        return
    current = targets(project.text(owner))
    previous = {r[0] for r in db.execute("SELECT target FROM citation_pins WHERE owner=?", (key,))}
    for target in previous - current:
        db.execute("DELETE FROM citation_pins WHERE owner=? AND target=?", (key, target))
    for target in current - previous:
        try:
            row = project.get(db, key_for(target))
            # Do not bless an old, untracked citation on an unrelated edit.
            if (legacy or target in prior) and row["revision"] != 1:
                continue
            bind(project, db, key, target, row)
        except (ValueError, TypeError, OSError):
            continue


def finish(writer, key_for):
    project, db = writer.project, writer.db
    for key in writer.dirty:
        sync(project, db, key, key_for, writer.prior_targets.get(key, ()))
    if not writer.prior_revisions:
        return
    # The partial index visits only unresolved citations. A legacy client
    # may have changed the target in between, so require the original revision.
    pending = db.execute("SELECT * FROM citation_pins WHERE head IS NULL").fetchall()
    for edge in pending:
        key = key_for(edge["target"])
        if writer.prior_revisions.get(key) != edge["revision"]:
            continue
        row = db.execute("SELECT * FROM objects WHERE id=?", (key,)).fetchone()
        if row:
            bind(project, db, edge["owner"], edge["target"], row)


def confirm(project, db, owner, row, target, key_for):
    fragment = target.partition("#")[2]
    if not fragment:
        raise ValueError("Missing line fragment in target. Retry with the exact ref#Lx or ref#Lx-Ly "
                         "from the citing page after verifying that passage.")
    if owner["media_type"]:
        raise ValueError("Supply an existing local line citation")
    matched = []
    for ref in targets(project.text(owner)):
        if ref.partition("#")[2] != fragment:
            continue
        try:
            if key_for(ref) == row["id"]:
                matched.append(ref)
        except (TypeError, ValueError):
            continue
    if not matched:
        raise ValueError("The owner does not cite this line range")
    changed = False
    for ref in matched:
        changed |= bind(project, db, owner["id"], ref, row, confirm=True)
    return changed


def drift(project, db, owner, target, row, fragment):
    if not fragment or not fragment.removeprefix("search_text=").startswith("L"):
        return None
    pin = None
    if enabled(db):
        pin = db.execute("SELECT * FROM citation_pins WHERE owner=? AND target=?", (owner, target)).fetchone()
    if pin is None or pin["head"] is None:
        # The first revision cannot have moved since it was cited. Otherwise
        # an absent fingerprint (e.g. a legacy writer) proves no correspondence.
        if row["revision"] == 1:
            return None
        lines, _, end = passage(project, row, fragment)
        return {"reason": "out_of_range" if end > len(lines) else "unverified_citation"}
    if row["revision"] == pin["revision"]:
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
