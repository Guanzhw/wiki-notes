"""Local wiki citations, bounded text previews and integrity checks."""
from collections import defaultdict, deque
import hashlib
import re

from .documents import document_kind
from .migration import CATALOG, INDEX
from .ranges import read_options


def citations(text):
    for n, line in enumerate(text.splitlines(), 1):
        for match in re.finditer(r"\[\[([^\]|]+)(?:\|[^\]]*)?\]\]", line):
            yield n, match[1]


def linked_text(project, db, resolve, row, options, session):
    """Never open another project or decode a binary just to preview a link."""
    budget, depth = options["linked_chars"], options.get("link_depth", 1)
    seen = {row["ref"]}
    row["linked"] = []
    row["links_truncated"] = False
    pending = deque([(row["ref"], row["text"], 1)])
    while pending:
        parent, text, level = pending.popleft()
        origin = {"via": parent, "depth": level} if depth > 1 else {}
        for _, target in citations(text):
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
                child = project.read_row(db, key, None, selection, None, "text")
                if fragment and not child.get("line_range"):
                    raise ValueError("Empty citation range")
            except (ValueError, OSError, TypeError) as exc:
                row["linked"].append({**origin, "ref": target, "error": str(exc)})
                continue
            if session:
                project.delivered(db, session, key, child["revision"], child["title"])
            item = {k: child[k] for k in ("title", "revision", "text", "has_more")}
            row["linked"].append({**origin, "ref": ref, **item})
            if level < depth:
                pending.append((ref, child["text"], level + 1))
            budget -= len(child["text"])
            row["links_truncated"] |= child["has_more"]


def check(project, resolve, focus=None):
    incoming = set()
    links, broken, external = [], [], []
    copies = defaultdict(list)
    with project.transaction() as db:
        rows = {r["id"]: r for r in db.execute("SELECT id,media_type,file FROM objects ORDER BY rowid")}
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
                    owner, dest, _ = resolve(target, project.project)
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
