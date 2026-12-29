"""Local wiki citations, bounded text previews and integrity checks."""
from collections import defaultdict, deque
import hashlib

from .anchors import drift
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
        parent_key = resolve(parent, project.project)[1]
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
                changed = drift(project, db, parent_key, target, dest, fragment)
                if changed:
                    row["linked"].append({**origin, "ref": ref, **changed, "error": "Recheck the cited passage"})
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


def fragment_error(project, db, row, fragment, counts):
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
            if view:
                row = project.get(db, row["id"])
            counts[key] = len(project.text(row, view).splitlines())
        except (ValueError, OSError):
            return "text_unavailable"
    if part["lines"][-1] > counts[key]:
        return "out_of_range"
    return None


def check(project, resolve, focus=None, *, backlinks_only=False):
    if type(backlinks_only) is not bool:
        raise ValueError("Expected a boolean for backlinks_only")
    incoming = set()
    links, broken, external = [], [], []
    copies = defaultdict(list)
    counts = {}
    with project.transaction() as db:
        query = "SELECT id,title,media_type,filename,file,revision FROM objects ORDER BY rowid"
        rows = {r["id"]: r for r in db.execute(query)}
        if focus is not None and focus not in rows:
            raise ValueError("Unknown object reference")
        for key, row in rows.items():
            source = project.ref(key)
            if not backlinks_only and key != INDEX:
                with (project.root / row["file"]).open("rb") as file:
                    copies[hashlib.file_digest(file, "sha256").digest()].append(source)
            if row["media_type"]:
                continue
            text = project.body(row).decode()
            lines = None
            for n, target in citations(text):
                edge = {"ref": source, "line": n, "target": target}
                try:
                    owner, dest, fragment = resolve(target, project.project)
                except (ValueError, TypeError):
                    if not backlinks_only and focus in (None, key):
                        broken.append(edge)
                    continue
                if owner != project.project or target.startswith("wiki-notes://"):
                    if not backlinks_only and focus in (None, key):
                        external.append(edge)
                    continue
                if backlinks_only:
                    if focus not in (None, dest) or (dest not in rows and dest != CATALOG):
                        continue
                    if lines is None:
                        lines = text.splitlines()
                    links.append({**edge, "target": project.ref(dest), "title": row["title"],
                                  "match_ref": f"{source}#L{n}", "snippet": lines[n-1]})
                    continue
                if key != dest:
                    incoming.add(dest)
                if dest in rows or dest == CATALOG:
                    if fragment and dest in rows and focus in (None, key):
                        reason = fragment_error(project, db, rows[dest], fragment, counts)
                        changed = None
                        if reason in (None, "out_of_range"):
                            row_at_dest = project.get(db, dest) if fragment.startswith("search_text=") else rows[dest]
                            changed = drift(project, db, key, target, row_at_dest, fragment)
                        if changed or reason:
                            broken.append({**edge, **(changed or {"reason": reason})})
                    if focus in (None, dest):
                        links.append({**edge, "target": project.ref(dest)})
                elif focus in (None, key):
                    broken.append(edge)
    if backlinks_only:
        return {"backlinks": links}
    return {
        "backlinks": links, "broken_links": broken, "external_links": external,
        "orphans": [project.ref(k) for k in rows if k != INDEX and k not in incoming and focus in (None, k)],
        "duplicates": [group for group in copies.values() if len(group) > 1 and
                       (focus is None or project.ref(focus) in group)],
    }
