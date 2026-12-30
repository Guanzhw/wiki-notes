"""Local wiki citations, bounded text previews and integrity checks."""
from collections import defaultdict, deque
import hashlib

from .anchors import drift, normalized_fragment
from .documents import document_kind
from .migration import CATALOG, INDEX
from .ranges import citations, positive, read_options
from .store import locator


def linked_text(project, db, resolve, row, options, session, links):
    """Never open another project or decode a binary just to preview a link."""
    budget, depth = options["linked_chars"], options.get("link_depth", 1)
    cap = options.get("max_link_chars", budget)
    seen = {row["ref"]}
    checked = set()
    warned = set()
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
                canonical = project.ref(key) + ("#" + normalized_fragment(fragment) if fragment else "")
                # Content is shared, but each owner has its own evidence binding.
                edge = parent_key, target
                if edge in checked or (not fragment and ref in seen):
                    continue
                checked.add(edge)
                if not budget and canonical not in seen:
                    row["links_truncated"] = True
                    return
                dest = project.get(db, key)
                selection, _ = read_options({}, fragment)
                mime = dest["media_type"]
                if mime and "view" not in selection and document_kind(mime, dest["filename"]) != "text":
                    continue
                changed = drift(project, db, parent_key, target, dest, fragment)
                if changed:
                    if (parent_key, canonical) in warned:
                        continue
                    warned.add((parent_key, canonical))
                    row["linked"].append({**origin, "ref": ref, **changed, "error": "Recheck the cited passage"})
                    continue
                if canonical in seen:
                    continue
                seen.add(canonical)
                selection.update(citation=True, max_chars=min(cap, budget))
                more = [] if level < depth else None
                child = project.read_row(db, key, None, selection, None, "text", links=more)
            except (ValueError, OSError, TypeError) as exc:
                row["linked"].append({**origin, "ref": target, "error": str(exc)})
                continue
            if session:
                project.delivered(db, session, key, child["revision"], child["title"])
            item = {k: child[k] for k in ("title", "revision", "text", "has_more")}
            if "max_link_chars" in options:
                if child["has_more"]:
                    item["next_cursor"] = child["next_cursor"]
                # An automatic title can be the entire first line of a source.
                if dest["auto_title"] and len(item["title"]) > cap:
                    item.update(title=item["title"][:cap], title_truncated=True)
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


def validate_writes(writer, items, resolve):
    """Check the post-batch snapshot before commit, including inbound deletions."""
    project, db = writer.project, writer.db
    checked = set(writer.dirty)
    changed = {}
    for item in items:
        if item["op"] == "check_revision":
            continue  # Attribute errors to the write, even when it is followed by a check.
        if item["op"] == "confirm_citation":
            checked.add(resolve(item["ref"], project.project)[1])
        if not item.get("deleted"):
            changed[item["ref"]] = item
        for rewrite in item.get("rewritten", ()):
            changed[rewrite["ref"]] = item
    removed = {r["ref"]: r for r in items if r["ok"] and r.get("deleted")}
    if removed:
        keys = [r[0] for r in db.execute("SELECT id FROM objects WHERE media_type=''")]
    else:
        keys = sorted(checked)
    counts = {}
    for key in keys:
        source = project.ref(key)
        responsible = changed.get(source) if key in checked else None
        row = project.get(db, key)
        malformed = []
        for line, target in citations(project.text(row), malformed=malformed):
            item, reason = responsible, None
            try:
                owner, dest, fragment = resolve(target, project.project)
                if owner != project.project or target.startswith("wiki-notes://") or dest == CATALOG:
                    continue
                item = item or removed.get(project.ref(dest))
                if not item:
                    continue
                current = project.get(db, dest)
                if fragment:
                    reason = fragment_error(project, db, current, fragment, counts)
                    if not reason:
                        stale = drift(project, db, key, target, current, fragment)
                        reason = stale and stale["reason"]
            except (ValueError, TypeError):
                reason = "missing_target"
            if reason and item:
                item.setdefault("link_errors", []).append(
                    {"ref": source, "line": line, "target": target, "reason": reason})
        if responsible:
            for line, target in malformed:
                responsible.setdefault("link_errors", []).append(
                    {"ref": source, "line": line, "target": target, "reason": "malformed"})
    for item in items:
        if item.get("link_errors"):
            item.update(ok=False, error="invalid_link", revision=None)
            item.pop("created", None)
            if item["op"] == "create":
                item["ref"] = None
            item.pop("deleted", None)
            item.pop("rewritten", None)


def indexed(edges, field):
    index = defaultdict(list)
    for edge in edges:
        index[edge[field]].append(edge)
    return index


def affected(incoming, root, depth):
    """Shortest incoming paths, sharing the backlink scan and its snapshot."""
    queue, seen = deque([(root, 0)]), {root}
    while queue:
        parent, level = queue.popleft()
        if level == depth:
            continue
        for edge in incoming.get(parent, ()):
            ref = edge["ref"]
            if ref not in seen:
                seen.add(ref)
                item = dict(edge, depth=level+1)
                item["via"] = item.pop("target")
                yield item
                queue.append((ref, level+1))


def selections(project, resolve, refs):
    for ref in refs:
        try:
            owner, key, _ = resolve(ref, project.project)
            if owner != project.project or ref.removeprefix("[[").startswith("wiki-notes://") or key == CATALOG:
                raise ValueError("Expected a stored ref in the selected project")
            yield key, {"ref": project.ref(key)}
        except (ValueError, TypeError) as exc:
            yield None, {"ref": ref, "ok": False, "revision": None, "error": str(exc)}


def grouped(items, rows, links, depth, full):
    incoming = indexed(links, "target")
    if full:
        broken = indexed(full["broken_links"], "ref")
        external = indexed(full["external_links"], "ref")
        orphans = set(full["orphans"])
        copies = {ref: group for group in full["duplicates"] for ref in group}
    for key, item in items:
        if key is None:
            continue
        ref = item["ref"]
        if key in rows:
            item.update(ok=True, revision=rows[key]["revision"])
        else:
            item.update(ok=False, revision=None, error="missing_target")
        if depth is not None:
            item["impacted"] = list(affected(incoming, ref, depth))
        else:
            item["backlinks"] = incoming.get(ref, [])
        if full:
            item.update(broken_links=broken.get(ref, []), external_links=external.get(ref, []),
                        orphans=[ref] if ref in orphans else [],
                        duplicates=[copies[ref]] if ref in copies else [])
    return {"items": [item for _, item in items]}


def check(project, resolve, focus=None, *, backlinks_only=False, impact_depth=None, refs=None):
    if type(backlinks_only) is not bool:
        raise ValueError("Expected a boolean for backlinks_only")
    if impact_depth is not None:
        positive(impact_depth, "impact_depth")
        if focus is None and refs is None:
            raise ValueError("Supply a ref for impact_depth")
        backlinks_only = True
    batch = refs is not None
    items = list(selections(project, resolve, refs)) if batch else []
    wanted = {key for key, _ in items if key is not None} if batch else {focus}
    if batch and not wanted:
        return {"items": [item for _, item in items]}

    def selected(key):
        return None in wanted or key in wanted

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
            malformed = [] if not backlinks_only and selected(key) else None
            for n, target in citations(text, malformed=malformed):
                edge = {"ref": source, "line": n, "target": target}
                try:
                    owner, dest, fragment = resolve(target, project.project)
                except (ValueError, TypeError):
                    if not backlinks_only and selected(key):
                        broken.append(edge)
                    continue
                if owner != project.project or target.startswith("wiki-notes://"):
                    if not backlinks_only and selected(key):
                        external.append(edge)
                    continue
                exists = dest in rows or dest == CATALOG
                # A missing root can still have live incoming links. Never follow other broken paths.
                referenced = exists or (batch and dest in wanted)
                if backlinks_only:
                    if (impact_depth is None and not selected(dest)) or not referenced:
                        continue
                    if batch:
                        edge["revision"] = row["revision"]
                    if lines is None:
                        lines = text.splitlines()
                    links.append({**edge, "target": project.ref(dest), "title": row["title"],
                                  "match_ref": f"{source}#L{n}", "snippet": lines[n-1]})
                    continue
                if key != dest:
                    incoming.add(dest)
                if exists:
                    if fragment and dest in rows and selected(key):
                        reason = fragment_error(project, db, rows[dest], fragment, counts)
                        changed = None
                        if reason in (None, "out_of_range"):
                            row_at_dest = project.get(db, dest) if fragment.startswith("search_text=") else rows[dest]
                            changed = drift(project, db, key, target, row_at_dest, fragment)
                        if changed or reason:
                            broken.append({**edge, **(changed or {"reason": reason})})
                elif selected(key):
                    broken.append(edge)
                if referenced and selected(dest):
                    links.append({**edge, "target": project.ref(dest)})
                    if batch:
                        links[-1]["revision"] = row["revision"]
            for line, target in malformed or ():
                broken.append({"ref": source, "line": line, "target": target, "reason": "malformed"})
    if backlinks_only:
        if batch:
            return grouped(items, rows, links, impact_depth, None)
        if impact_depth is not None:
            return {"impacted": list(affected(indexed(links, "target"), project.ref(focus), impact_depth))}
        return {"backlinks": links}
    full = {
        "backlinks": links, "broken_links": broken, "external_links": external,
        "orphans": [project.ref(k) for k in rows if k != INDEX and k not in incoming and selected(k)],
        "duplicates": [group for group in copies.values() if len(group) > 1 and
                       (focus is None or project.ref(focus) in group)],
    }
    return grouped(items, rows, links, None, full) if batch else full
