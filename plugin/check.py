"""Read-only checks on the current project's wiki links and original bytes."""
from collections import defaultdict
import hashlib
import re

from .migration import CATALOG, INDEX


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
            for n, line in enumerate(project.body(row).decode().splitlines(), 1):
                for match in re.finditer(r"\[\[([^\]|]+)(?:\|[^\]]*)?\]\]", line):
                    target = match[1]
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
