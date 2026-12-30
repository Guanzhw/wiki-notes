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


def passage(project, db, row, fragment):
    options, _ = read_options({}, fragment)
    part = locator(options["part"])
    view = options.get("view")
    if "lines" not in part:
        raise ValueError("Not a line range")
    if row["media_type"] and not view and document_kind(row["media_type"], row["filename"]) != "text":
        raise ValueError("Not a text document")
    span = part["lines"]
    return project.selected_text(db, row, view).splitlines(), span[0] - 1, span[-1]


def targets(text):
    return {ref for _, ref in citations(text) if "#" in ref}


def normalized_fragment(fragment):
    """Line identity is the selected view and interval, independent of spelling."""
    if not fragment or not fragment.removeprefix("search_text=").startswith("L"):
        return fragment
    try:
        span = locator(fragment.removeprefix("search_text="))["lines"]
    except ValueError:
        return fragment
    view = "search_text=" if fragment.startswith("search_text=") else ""
    return view + f"L{span[0]}" + (f"-L{span[-1]}" if span[0] != span[-1] else "")


def identity(target, key_for):
    return key_for(target), normalized_fragment(target.partition("#")[2])


def bind(project, db, owner, target, row, *, confirm=False):
    lines, start, end = passage(project, db, row, target.split("#", 1)[1])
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
    previous = {r["target"]: (r["revision"], r["head"], r["body"]) for r in db.execute(
        "SELECT target,revision,head,body FROM citation_pins WHERE owner=?", (key,))}
    added = current - previous.keys()
    # Keep raw keys for old hosts. Capture the old bindings before removing a
    # spelling, including untracked references supplied by legacy writers.
    bindings = {}
    if added:
        for target in previous.keys() | set(prior):
            try:
                resolved = identity(target, key_for)
            except (ValueError, TypeError):
                continue
            pin = previous.get(target)
            # If legacy aliases disagree, do not guess which one was verified.
            if resolved in bindings and bindings[resolved] != pin:
                pin = None
            bindings[resolved] = pin
    for target in previous.keys() - current:
        db.execute("DELETE FROM citation_pins WHERE owner=? AND target=?", (key, target))
    for target in added:
        try:
            resolved = identity(target, key_for)
            pin = bindings.get(resolved)
            if pin is not None:
                db.execute("INSERT INTO citation_pins VALUES (?,?,?,?,?)", (key, target, *pin))
                continue
            row = project.get(db, resolved[0])
            if (legacy or resolved in bindings) and row["revision"] != 1:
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
    wanted = row["id"], normalized_fragment(fragment)
    matched = []
    for ref in targets(project.text(owner)):
        try:
            if identity(ref, key_for) == wanted:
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
        lines, _, end = passage(project, db, row, fragment)
        return {"reason": "out_of_range" if end > len(lines) else "unverified_citation"}
    if row["revision"] == pin["revision"]:
        return None
    lines, start, end = passage(project, db, row, fragment)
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
