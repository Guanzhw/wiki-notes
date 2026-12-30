"""One project, one current state, shared by all hosts."""

import argparse
from contextlib import ExitStack
import json
import re
import sqlite3
import sys
from pathlib import Path, PurePosixPath, PureWindowsPath
from urllib.parse import unquote

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from plugin.migration import CATALOG, INDEX
from plugin.documents import ExtractionError
from plugin.ranges import READ_OPTIONS, TextPlan, positive, read_options, shares, window
from plugin.store import Project, ReadConflict, qualified
from plugin.writes import batch, writing
from plugin.search import search
from plugin.review import changes
from plugin.relevance import words
from plugin.check import check, linked_text

GARDENER_REF = "wiki-notes://guides/gardener"
GUIDANCE = (
    """
Keep knowledge useful to future work. Skip session recaps and action logs. When a fact changes,
edit the existing entry to state the current fact. Delete obsolete entries. If nothing reusable
changed, write nothing. For a requested review or a cross-page issue, wiki_read """
    + GARDENER_REF
    + "."
)


def logical(name):
    path = PureWindowsPath(name)
    if path.anchor or "\x00" in name:
        raise ValueError("Expected a project-relative logical file name")
    parts = []
    for part in path.parts:
        if part == "..":
            if not parts:
                raise ValueError("Reference leaves the project")
            parts.pop()
        elif PureWindowsPath(part).drive:
            raise ValueError("Expected a project-relative logical file name")
        else:
            parts.append(part)
    if not parts:
        raise ValueError("Expected a file reference")
    return PurePosixPath(*parts)


def resolve(ref, current, selected=None):
    if not isinstance(ref, str):
        raise TypeError("Expected a wiki reference")
    if ref.startswith("[[") and ref.endswith("]]"):
        ref = ref[2:-2].split("|", 1)[0]
    ref, _, fragment = ref.partition("#")
    ref = ref.partition("?view=")[0]  # Legacy citations now follow the live original.
    if ref.startswith("wiki://"):
        project, _, path = ref[7:].partition("/")
        project = unquote(project)
        if selected and selected != project:
            raise ValueError("Project and source reference name different projects")
        selected, ref = project, unquote(path)
    key = logical(ref).as_posix().removeprefix("memory/")
    if key in ("INDEX", "INDEX.md", "10-Projects/evaluation/INDEX.md"):
        key = INDEX
    if key.startswith("source-archive/") and not key.endswith(".md"):
        key += ".md"
    return selected or current, key, fragment or None


def values(req, single, plural):
    items = req.get(plural, [])
    if (
        not isinstance(items, list)
        or (plural in req and not items)
        or not all(isinstance(x, str) or (plural == "refs" and isinstance(x, dict)) for x in items)
    ):
        raise ValueError(f"Supply {plural} as a nonempty array of strings")
    if single in req:
        if not isinstance(req[single], str):
            raise ValueError(f"Expected text for {single}")
        return [req[single], *items]
    return items


def display_title(title, cap):
    return title[:cap-1] + "…" if cap and len(title) > cap else title


def shorten_titles(value, cap):
    """Apply to read-only responses after selection, ordering and cursor generation."""
    if isinstance(value, list):
        for child in value:
            shorten_titles(child, cap)
    elif isinstance(value, dict):
        if isinstance(value.get("title"), str) and len(value["title"]) > cap:
            value.update(title=display_title(value["title"], cap), title_truncated=True)
        if "preview" in value:  # INDEX has a legacy list of title strings.
            value["preview"] = [display_title(title, cap) for title in value["preview"]]
        for child in value.values():
            if isinstance(child, (dict, list)):
                shorten_titles(child, cap)


def focus_excerpt(hit, room):
    """Recenter a long first hit after subtracting the actual header, ref and title."""
    text = hit["snippet"]
    offset = hit["snippet_offset"]
    if not hit["columns"]:
        return ""
    # Columns refer to the unabridged line. Case folding may expand a single character.
    first = hit["columns"][0] - 1 - offset
    end, needed = first, len(hit["anchor"])
    while end < len(text) and needed > 0:
        needed -= len(text[end].casefold())
        end += 1
    # A character and its overlapping two-character term can tie in unspaced text.
    if end == first + 1 and end < len(text) and text[first:end+1].casefold() in hit["matched_terms"]:
        end += 1
    width = end - first
    # Leave room for both cut edges if the original excerpt was truncated.
    left = bool(offset or first)
    right = hit["truncated"] or end < len(text)
    count = room - int(left) - int(right)
    if needed > 0 or count < width:
        return ""
    begin = max(0, min(first - (count - width) // 2, len(text) - count))
    prefix = "…" if offset or begin else ""
    suffix = "…" if hit["truncated"] or begin + count < len(text) else ""
    return prefix + text[begin:begin+count] + suffix


def task_matches(project, db, request):
    """A plain-text view of current local evidence, never part of the editable INDEX."""
    budget = positive(request.get("focus_chars", 0), "focus_chars", 0)
    prompt = request.get("prompt")
    if not budget or not prompt:
        return ""
    if not isinstance(prompt, str):
        raise ValueError("Expected text for prompt")
    if not any(words(prompt)):
        return ""
    options = dict(match="terms", format="grouped", limit=8, snippet_chars=min(600, budget),
                   attachments="metadata")
    response = search(project, options, [prompt], None, resolve, snapshot=db)
    header = "Possible matches (verify the linked lines):"
    lines = []
    remaining = budget - len(header)
    for hit in response["groups"][0]["hits"]:
        if not hit["line_range"] or hit["kind"] == "index":
            continue
        ref = unquote(hit["match_ref"].split("/", 3)[3])
        title = " ".join(hit["title"].split())
        text = hit["snippet"]
        short = display_title(title[:60] + ("…" if len(title) > 60 else ""), request.get("max_title_chars"))
        label = "" if not title or text.startswith(title) else short + " · "
        location = f"\n- [[{ref}]] r{hit['revision']} · "
        lead = location + label
        excerpt = ("…" if hit.get("snippet_offset") else "") + text + ("…" if hit["truncated"] else "")
        if len(lead) + len(excerpt) > remaining:
            if lines:
                continue
            excerpt = focus_excerpt(hit, remaining - len(lead))
            if not excerpt and label:
                lead = location
                excerpt = focus_excerpt(hit, remaining - len(lead))
            if not excerpt:
                continue
        lines.append(lead + excerpt)
        remaining -= len(lines[-1])
    return header + "".join(lines) if lines else ""


def navigation(project, session, shared=False, request=None):
    with project.transaction() as db:
        state = project.context(db, session)
        focus = task_matches(project, db, request) if request else ""
        preview = [] if focus else project.preview(db)
    text = state["text"]
    if shared:

        def scope(match):
            ref, suffix = match.groups()
            if ref.startswith(("wiki://", "wiki-notes://")):
                return match[0]
            return "[[" + qualified(project.project, ref) + suffix + "]]"

        text = re.sub(r"\[\[([^#|\]\n]+)([^\]\n]*)\]\]", scope, text)
    heading = f"### Shared INDEX — {project.project}" if shared else "# Project INDEX"
    lines = [f"{heading} · {state['index_ref']}", text, focus or "Directory preview (wiki_list to browse):"]
    for item in preview:
        ref = item["ref"]
        title = display_title(item["title"], (request or {}).get("max_title_chars"))
        if "/source-archive/" not in ref:
            lines.append(f"- {title}")
            continue
        if not shared:
            ref = unquote(ref.split("/", 3)[3])
        lines.append(f"- [[{ref}|{title}]]")
    return state, "\n".join(lines)


def prepare(store, target, req, peers):
    project = Project(store, target)
    state, index = navigation(project, req.get("session"), request=req)
    links, indexes = [], []
    for name, entry in peers.items():
        if name == target:
            continue
        purpose = entry if isinstance(entry, str) else entry["description"]
        mode = entry.get("mode", "link") if isinstance(entry, dict) else "link"
        links.append(f"- {name} — {purpose} (project={json.dumps(name, ensure_ascii=False)}, mode={mode})")
        if mode == "index":
            _, shared = navigation(Project(store, name), None, shared=True,
                                   request={"max_title_chars": req.get("max_title_chars")})
            indexes.append(shared)
    sections = [index]
    if state["text"].strip():
        sections.append("If this INDEX names the topic, start with wiki_read on its linked ref. "
                        "Check the original for missing facts or changed citations before drawing a conclusion.")
    if links:
        sections.extend(["\n## Shared projects", *links, *indexes])
    sections.append(GUIDANCE)
    return {
        "index": "\n".join(sections),
        "editable_index": state,
        "project": target,
        "session": req.get("session"),
    }


def read(store, current, req):
    selections = values(req, "ref", "refs")
    refs = [item.get("ref") if isinstance(item, dict) else item for item in selections]
    if not refs:
        raise ValueError("Supply ref or refs")
    report = req.get("format") == "report"
    batch = "refs" in req or report
    delivery = req.get("delivery", "mcp" if report else None)
    if "cursor" in req and len(refs) != 1:
        raise ValueError("Resume one ref per read cursor")
    total = positive(req["total_chars"], "total_chars") if "total_chars" in req else None
    plans = [TextPlan(total) if total else None for _ in refs]
    result = [None] * len(refs)
    follow = {}
    groups = {}

    def fail(i, exc):
        if isinstance(exc, ReadConflict):
            result[i] = {"ref": refs[i], "error": str(exc), "reason": "revision", "conflict": True,
                         "revision": exc.actual, "expected_revision": exc.expected}
            return
        if isinstance(exc, ExtractionError):
            result[i] = {"ref": refs[i], "error": str(exc), "extraction_status": "failed"}
            return
        if not batch:
            raise exc
        result[i] = {"ref": refs[i], "error": str(exc)}

    for i, ref in enumerate(refs):
        try:
            choice = selections[i]
            if isinstance(choice, dict):
                unknown = choice.keys() - {"ref", *READ_OPTIONS}
                if unknown:
                    raise ValueError("Unknown read selection: " + min(unknown))
                selection = {**req, **choice}
            else:
                selection = req
            local = total is not None or any(k in selection for k in READ_OPTIONS)
            if ref == GARDENER_REF:
                text = Path(__file__).with_name("gardener.md").read_text(encoding="utf-8")
                guide = {"ref": ref, "text": text}
                result[i] = window(guide, *read_options(selection, None), plan=plans[i]) if local else guide if batch else text
                continue
            target, key, fragment = resolve(ref, current, req.get("project"))
            groups.setdefault(target, []).append((i, key, fragment, selection, local))
        except (TypeError, ValueError) as exc:
            fail(i, exc)

    def load(project, db, items, session):
        for i, key, fragment, selection, local in items:
            try:
                options, cursor = read_options(selection, selection.get("part", fragment))
                links = [] if "linked_chars" in options else None
                if key == CATALOG:
                    rows = project.catalog(db)
                    text = "\n".join(f"- [[{r['ref']}|{r['title']}]]" for _, r in rows if r["kind"] == "source")
                    row = {"text": text, "ref": project.ref(key)}
                    if local:
                        window(row, options, cursor, links=links, plan=plans[i])
                else:
                    obj = project.get(db, key)
                    row = project.read_row(db, obj, session, options, cursor, delivery, links=links, plan=plans[i])
                if plans[i] and plans[i].render:
                    follow[i] = project, db, key, session, options, links
                elif links is not None:
                    linked_text(project, db, resolve, row, options, session, links)
                if key == INDEX and not local and not fragment and not req.get("part"):
                    row["preview"] = [r["title"] for r in project.preview(db)]
                plain = (
                    key == CATALOG
                    or (key == INDEX and fragment)
                    or (
                        row.get("kind") == "source"
                        and row.get("representation") == "text"
                        and not req.get("structured")
                    )
                )
                result[i] = row["text"] if not batch and plain and not local and "view" not in row else row
            except (TypeError, ValueError, FileNotFoundError) as exc:
                fail(i, exc)

    if total is None:
        for target, items in groups.items():
            project = Project(store, target)
            session = req.get("session") or (req.get("default_session") if target == current else None)
            with project.transaction(write=bool(session)) as db:
                load(project, db, items, session)
    else:
        # Hold one snapshot per physical project until all shares are known.
        # Lock in path order even for reverse-order requests or project aliases.
        projects = {name: Project(store, name) for name in groups}
        sessions = {name: req.get("session") or (req.get("default_session") if name == current else None)
                    for name in groups}
        writers = {p.db for name, p in projects.items() if sessions[name]}
        with ExitStack() as stack:
            opened = {}
            for name in sorted(projects, key=lambda k: projects[k].db):
                project = projects[name]
                if project.db not in opened:
                    opened[project.db] = stack.enter_context(project.transaction(write=project.db in writers))
                load(project, opened[project.db], groups[name], sessions[name])
            for i, size in enumerate(shares([p.size for p in plans], total)):
                if plans[i].render:
                    plans[i].render(size)
                if i in follow:
                    project, db, key, session, options, links = follow[i]
                    row = result[i]
                    if session and key != CATALOG and not row.get("deferred"):
                        project.delivered(db, session, key, row["revision"], row["title"])
                    if links is not None:
                        linked_text(project, db, resolve, row, options, session, links)
    if report:
        return {"items": [{"ref": refs[i], "revision": None, "error": None, **row,
                           "index": i, "ok": "error" not in row} for i, row in enumerate(result)]}
    return result if batch else result[0]


def route_request(store, current, request, *, peers=None, directory="."):
    op = request["op"]
    cap = 0
    if "max_title_chars" in request and op in ("read", "list", "search", "check", "prepare", "context"):
        cap = positive(request["max_title_chars"], "max_title_chars", 0)
        if op not in ("prepare", "context"):
            request = {k: v for k, v in request.items() if k != "max_title_chars"}
    result = execute(store, current, request, peers, directory)
    if cap:
        shorten_titles(result, cap)
    return result


def execute(store, current, request, peers, directory):
    op = request["op"]
    selected = request.get("project")
    if selected is not None and (not isinstance(selected, str) or not selected):
        raise ValueError("Expected a project name")
    target = selected or current
    if op == "read":
        return read(store, current, request)
    if op == "prepare":
        return prepare(store, target, request, (peers or {}) if target == current else {})
    key, refs = None, request.get("refs")
    if op in ("search", "check") and "refs" in request:
        if "ref" in request:
            raise ValueError(f"Choose ref or refs for wiki_{op}")
        if not isinstance(refs, list) or not refs or not all(isinstance(ref, str) for ref in refs):
            raise ValueError("Supply refs as a nonempty array of strings")
        if op == "search":
            # A search scope is a set of objects in one project. Normalize it
            # before building cursors so aliases and order never affect paging.
            key = tuple(sorted({resolve(ref, target, target)[1] for ref in refs}))
            request = {**request, "refs": key}
    elif op in ("edit", "delete") or (op in ("search", "check") and "ref" in request):
        target, key, _ = resolve(request["ref"], current, selected)
    project = Project(store, target)

    def key_for(ref):
        return resolve(ref, target, target)[1]

    if op == "check":
        return check(project, resolve, key, refs=refs, backlinks_only=request.get("backlinks_only", False),
                     impact_depth=request.get("impact_depth"))
    if op == "batch":
        return batch(project, request, key_for, directory, resolve)
    if op == "ingest":
        request = {"op": "create", "kind": "source", "text": request["source"]}
    if op in ("create", "ingest", "edit", "delete"):
        with writing(project, directory, key_for) as writer:
            return writer.apply(request, key)
    if op == "search":
        session = request.get("session") or (request.get("default_session") if target == current else None)
        return search(project, request, values(request, "query", "queries"), key, resolve, session)
    if op == "list":
        if request.get("format") == "changes":
            return changes(project, request.get("limit", 25), request.get("cursor"))
        items, next_cursor = project.list_page(request.get("limit", 25), request.get("cursor"))
        structured = request.get("structured") or request.get("format") == "report"
        if request.get("format") not in ("details", "report"):
            items = [row["ref"] for row in items]
            if not selected:
                items = [
                    unquote(r.split("/", 3)[3]) if "/source-archive/" in r or r.endswith("/INDEX.md") else r
                    for r in items
                ]
        # Preserve the original array for complete, unpaged listings of small projects.
        if not structured and next_cursor is None and "limit" not in request and "cursor" not in request:
            return items
        page = {"items": items, "next_cursor": next_cursor}
        if structured:
            page["has_more"] = next_cursor is not None
        return page
    session = request.get("session")
    if op == "context":
        receipts = request.get("delivered", [])
        with project.transaction(write=bool(receipts)) as db:
            for item in receipts:
                owner, key, _ = resolve(item["ref"], current)
                if owner == target:
                    project.delivered(db, session, key, item["revision"], item["title"])
            state = project.context(db, session)
            focus = task_matches(project, db, request)
            if focus:
                state["focus"] = focus
            return state
    if op == "ack":
        with project.transaction(write=True) as db:
            if "index_revision" in request:
                project.delivered(db, session, INDEX, request["index_revision"], "INDEX")
            for change in request["changes"]:
                _, key, _ = resolve(change["ref"], current)
                db.execute(
                    "UPDATE observations SET notified=? WHERE session=? AND id=? AND seen=?",
                    (change["revision"], session, key, change["seen"]),
                )
        return True
    raise ValueError("Unknown operation")


class WikiNotes:
    """Python convenience API and the same request interface used by the hosts."""

    def __init__(self, store, project):
        self.store, self.project = store, project

    def request(self, op, **fields):
        return route_request(self.store, self.project, {"op": op, **fields})

    def ingest(self, source):
        return self.request("ingest", source=source.decode() if isinstance(source, bytes) else source)

    def prepare(self, session, prompt="", *, focus_chars=0, max_title_chars=0):
        return self.request("prepare", session=session, prompt=prompt, focus_chars=focus_chars,
                            max_title_chars=max_title_chars)

    def read(self, ref=None, session=None, **options):
        if ref is not None:
            options["ref"] = ref
        return self.request("read", session=session, **options)

    def search(self, query=None, session=None, **options):
        if query is not None:
            options["query"] = query
        return self.request("search", session=session, **options)

    def batch(self, operations, **options):
        return self.request("batch", operations=operations, **options)

    def list_files(self, session=None):
        refs, cursor = [], None
        while True:
            page = self.request("list", session=session, format="refs", cursor=cursor)
            refs.extend(page["items"])
            cursor = page["next_cursor"]
            if cursor is None:
                return refs

    def delete(self, ref, **options):
        return self.request("delete", ref=ref, **options)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", type=Path, required=True)
    parser.add_argument("--project", required=True)
    opts = parser.parse_args()
    for line in sys.stdin:
        try:
            result = {"ok": True, "result": route_request(opts.store, opts.project, json.loads(line))}
        except (OSError, KeyError, ValueError, TypeError, sqlite3.Error) as exc:
            result = {"ok": False, "error": str(exc)}
        print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
