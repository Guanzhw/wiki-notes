"""Local wiki citations, bounded text previews and integrity checks."""
from collections import defaultdict, deque
import hashlib

from .documents import document_kind
from .migration import CATALOG, INDEX
from .ranges import citations, read_options
from .store import locator


def linked_text(project, db, resolve, row, options, session, links):
    """Never open another project or decode a binary just to preview a link."""
    budget, depth = options["linked_chars"], options.get("link_depth", 1)
    seen = {row["ref"]}
    row["linked"] = []
    row["links_truncated"] = False
    pending = deque([(row["ref"], links, 1)])
    while pending:
        parent, targets, level = pending.popleft()
        origin = {"via": parent, "depth": level} if depth > 1 else {}
        for _, target in targets:
            try:
                owner, key, fragment = resolve(target, project.project)
                if owner != project.project or target.startswith("wiki-notes://") or key == CATALOG:
                    continue
                ref = project.ref(key) + ("#" + fragment if fragment else "")
                if ref in seen:
                    continue
                seen.add(ref)
                if not budget:
                    row["links_truncated"] = True
                    return
                dest = project.get(db, key)
                selection, _ = read_options({"max_chars": budget}, fragment)
                mime = dest["media_type"]
                if mime and "view" not in selection and document_kind(mime, dest["filename"]) != "text":
                    continue
                selection["citation"] = True
                more = [] if level < depth else None
                child = project.read_row(db, key, None, selection, None, "text", links=more)
            except (ValueError, OSError, TypeError) as exc:
                row["linked"].append({**origin, "ref": target, "error": str(exc)})
                continue
            if session:
                project.delivered(db, session, key, child["revision"], child["title"])
            item = {k: child[k] for k in ("title", "revision", "text", "has_more")}
            row["linked"].append({**origin, "ref": ref, **item})
            if more:
                pending.append((ref, more, level + 1))
            budget -= len(child["text"])
            row["links_truncated"] |= child["has_more"]


def fragment_error(project, row, fragment, counts):
    """Validate text bounds only. Do not launch a PDF renderer or media player."""
    try:
        options, _ = read_options({}, fragment)
        part = locator(options["part"])
    except (ValueError, TypeError):
        return "invalid_locator"
    mime = row["media_type"]
    view = options.get("view")
    if mime and not view and document_kind(mime, row["filename"]) != "text":
        return "not_text" if "lines" in part else None
    if "lines" not in part:
        return "not_text_locator"
    key = row["id"], view
    if key not in counts:
        try:
            counts[key] = len(project.text(row, view).splitlines())
        except (ValueError, OSError):
            return "text_unavailable"
    if part["lines"][-1] > counts[key]:
        return "out_of_range"
    return None


def check(project, resolve, focus=None):
    incoming = set()
    links, broken, external = [], [], []
    copies = defaultdict(list)
    counts = {}
    with project.transaction() as db:
        rows = {r["id"]: r for r in db.execute(project.select_objects(db) + " ORDER BY o.rowid")}
        if focus is not None and focus not in rows:
            raise ValueError("Unknown object reference")
        for key, row in rows.items():
            source = project.ref(key)
            if key != INDEX:
                with (project.root / row["file"]).open("rb") as file:
                    copies[hashlib.file_digest(file, "sha256").digest()].append(source)
            if row["media_type"]:
                continue
            for n, target in citations(project.body(row).decode()):
                edge = {"ref": source, "line": n, "target": target}
                try:
                    owner, dest, fragment = resolve(target, project.project)
                except (ValueError, TypeError):
                    if focus in (None, key):
                        broken.append(edge)
                    continue
                if owner != project.project or target.startswith("wiki-notes://"):
                    if focus in (None, key):
                        external.append(edge)
                    continue
                if key != dest:
                    incoming.add(dest)
                if dest in rows or dest == CATALOG:
                    if fragment and dest in rows and focus in (None, key):
                        reason = fragment_error(project, rows[dest], fragment, counts)
                        if reason:
                            broken.append({**edge, "reason": reason})
                    if focus in (None, dest):
                        links.append({**edge, "target": project.ref(dest)})
                elif focus in (None, key):
                    broken.append(edge)
    return {
        "backlinks": links, "broken_links": broken, "external_links": external,
        "orphans": [project.ref(k) for k in rows if k != INDEX and k not in incoming and focus in (None, k)],
        "duplicates": [group for group in copies.values() if len(group) > 1 and
                       (focus is None or project.ref(focus) in group)],
    }
