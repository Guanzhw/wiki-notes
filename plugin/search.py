"""Literal search on one current project snapshot, shared by union and grouped results."""
from contextlib import nullcontext
from datetime import datetime, timezone
import fnmatch
import re

from .document_search import pdf_body, prepare_pdfs
from .documents import decode_text, document_kind
from .migration import ORIGINALS
from .check import linked_text
from .relevance import Relevance, anchor_starts
from .ranges import citations, bounds, decode_cursor, encode_cursor, fingerprint, positive, validate_bounds


def arxiv_id(text):
    return re.sub(r"^arxiv:\s*", "", text.strip().casefold())


def identifiers(info):
    if info["arxiv"]:
        return {arxiv_id(info["arxiv"])}
    return set(re.findall(r"(?<![\d.])\d{4}\.\d{4,5}(?:v\d+)?(?!\d)",
                          (info["title"] + " " + info["filename"]).casefold()))


def rank(info, terms):
    names = (info["title"].casefold(), info["filename"].casefold())
    desc = info["description"].casefold()
    return (
        len(terms),
        bool(identifiers(info).intersection(arxiv_id(t) for t in terms)),
        any(name in terms for name in names if name),
        sum(any(term in name for name in names) for term in terms),
        sum(term in desc for term in terms),
    )


def timestamp(value):
    date = datetime.fromisoformat(value)
    return (date if date.tzinfo else date.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


def filters(project, req):
    since = timestamp(req["updated_after"]) if "updated_after" in req else None
    until = timestamp(req["updated_before"]) if "updated_before" in req else None

    def include(row):
        if req.get("kind") and row["kind"] != req["kind"]:
            return False
        if req.get("media_type") and not fnmatch.fnmatchcase(row["media_type"], req["media_type"]):
            return False
        if "title" in req and row["title"].casefold() != req["title"].casefold():
            return False
        if "arxiv" in req and arxiv_id(req["arxiv"]) not in identifiers(project.info(row)):
            return False
        if since or until:
            updated = project.info(row)["updated"]
            if not updated or (since and timestamp(updated) < since) or (until and timestamp(updated) > until):
                return False
        return True

    return include


def content(project, db, row, stamps, scan):
    if not row["media_type"]:
        return project.body(row).decode(), "text", "ready", []
    if not scan:
        return "", None, "skipped", []
    if row["supplied"]:
        text = row["search_text"] or project.transcript(db, row["id"])
        return text, "search_text", "ready", []
    doc = document_kind(row["media_type"], row["filename"])
    if doc == "pdf":
        text, warnings = pdf_body(db, row["file"], stamps)
        status = "failed" if not text.strip() else "partial" if warnings else "ready"
        return text, doc, status, warnings
    if doc == "text":
        try:
            return decode_text(project.body(row), row["media_type"]), doc, "ready", []
        except (ValueError, OSError):
            return "", doc, "failed", ["Cannot read or decode the text attachment."]
    return "", None, "unsupported", []


def columns(line, term, *, whole=False, budget=None):
    """One-based original positions up to the furthest possible snippet end."""
    lower = line.casefold()
    expanded = len(lower) != len(line)
    folded = original = 0
    stop = len(line)
    result = []
    for start in anchor_starts(lower, term, whole):
        if expanded:
            # Project sorted starts back to source characters without a per-character map.
            while folded <= start and original < stop:
                folded += len(line[original].casefold())
                original += 1
            if folded <= start:
                break
            pos = original
        else:
            pos = start + 1
        if pos > stop:
            break
        if not result and budget:
            # The crop can start at or before its first match. The exact
            # left padding, and hence the final cut, is chosen by excerpt.
            stop = min(stop, pos - 1 + budget)
        if not result or result[-1] != pos:
            result.append(pos)
        if pos == stop:
            break
    return result


def locations(text, doc, terms, req, ref, relevance=None):
    """Report one position per matching line or multiline passage within a page."""
    radius = req.get("context_lines", 0)
    qualifier = req.get("line_contains", "").casefold().replace("\r\n", "\n").replace("\r", "\n")
    by_height = {}
    for q, term in terms.items():
        by_height.setdefault(1 if relevance else 1 + term.count("\n"), {})[q] = term
    # One literal on one line is the common path. Avoid a height loop and
    # a temporary list on every nonmatching line. Keep full Unicode folding.
    simple = not relevance and len(terms) == 1 and 1 in by_height
    needle = next(iter(terms.values())) if simple else None
    for page, part in enumerate(text.split("\f") if doc == "pdf" else [text], 1):
        if page != req.get("physical_page", page):
            continue
        if simple and part.isascii() and needle not in part.casefold():
            continue
        lines = part.splitlines()
        selected = bounds(lines, req)
        if selected is None:
            continue
        first, stop = selected
        for i in range(first, stop):
            if simple and needle not in lines[i].casefold():
                continue
            for height, needles in by_height.items():
                end = i + height
                if end > stop:
                    continue
                snippet = lines[i] if height == 1 else "\n".join(lines[i:end])
                if relevance:
                    if qualifier and qualifier not in snippet.casefold():
                        continue
                    matches, offsets = relevance.observe(snippet)
                else:
                    lower = snippet.casefold()
                    if qualifier and qualifier not in lower:
                        continue
                    matches = [q for q, term in needles.items() if term in lower]
                    offsets = {}
                if not matches:
                    continue
                fragment = f"L{i+1}" if height == 1 else f"L{i+1}-L{end}"
                if doc == "pdf":
                    fragment = f"page={page}"
                elif doc == "search_text":
                    fragment = "search_text=" + fragment
                if radius and "snippet_chars" in req:
                    offsets["_prefix"] = sum(len(line) + 1 for line in lines[max(0, i-radius):i])
                yield matches, {
                    **offsets, "match_ref": ref + "#" + fragment, "snippet": snippet,
                    "context": "\n".join(lines[max(0, i-radius):end+radius]) if radius else snippet,
                    "line_range": [i+1, end], "physical_page": page if doc == "pdf" else None,
                    "field": "search_text" if doc == "search_text" else "text",
                }


def excerpt(entry, term, budget):
    """Crop after sorting. Never mutate hits reused by a repeated query."""
    hit = entry.copy()
    prefix = hit.pop("_prefix", 0)
    positions = columns(hit["snippet"], term, whole="anchor" in hit, budget=budget)
    hit["columns"] = positions
    if budget is None:
        return hit
    anchor = positions[0] - 1 if positions else 0
    padding = max(0, budget - len(term)) // 2
    hit["truncated"] = False
    for field, offset in (("snippet", 0), ("context", prefix)):
        text = hit[field]
        start = max(0, min(anchor + offset - padding, len(text) - budget))
        hit[field] = text[start:start + budget]
        hit["truncated"] |= len(text) > budget
        if field == "snippet":
            hit["snippet_offset"] = start
            hit["columns"] = [p for p in positions if start < p <= start + budget]
    return hit


def passage(hit):
    """Keep the evidence locator and excerpt. Full object metadata stays in grouped."""
    out = {k: hit[k] for k in ("match_ref", "title", "kind", "revision", "field", "line_range",
                                "snippet", "truncated", "extraction_status", "warnings",
                                "linked", "links_truncated", "matched_terms") if k in hit}
    if hit.get("physical_page") is not None:
        out["physical_page"] = hit["physical_page"]
    if hit.get("snippet_offset"):
        out["snippet_offset"] = hit["snippet_offset"]
    if hit["context"] != hit["snippet"]:
        out["context"] = hit["context"]
    return out


def metadata(row, info, terms, relevance=None):
    fields = {k: info[k] or "" for k in ("title", "filename", "arxiv", "description")}
    if row["id"].startswith(ORIGINALS + "/"):
        fields["source_path"] = row["id"]
    matches = {}
    for field, value in fields.items():
        if relevance:
            names, details = relevance.observe(value)
        else:
            lower = value.casefold()
            names = [q for q, term in terms.items()
                     if term in lower or (field == "arxiv" and value and arxiv_id(term) == arxiv_id(value))]
            details = {}
        for query in names:
            matches.setdefault(query, {**details, "field": field, "snippet": value, "context": value,
                                       "match_ref": info["ref"], "line_range": None, "physical_page": None})
    return matches


def search(project, req, queries, key, resolve, session=None, *, snapshot=None):
    validate_bounds(req)
    mode = req.get("match", "literal")
    if mode not in ("literal", "terms"):
        raise ValueError("Expected literal or terms for match")
    output = req.get("format", "passages" if mode == "terms" else "compact")
    brief = output == "passages"
    grouped = output == "grouped" or brief
    if mode == "terms" and not grouped:
        raise ValueError("Use format=passages or grouped for match=terms")
    if brief:
        req = {"limit": 5, "snippet_chars": 400, **req}
    if output not in ("compact", "details", "refs", "report", "grouped", "passages"):
        raise ValueError("Expected compact, details, refs, report, grouped or passages for search format")
    linked = req.get("linked_chars")
    if linked is not None and not grouped:
        raise ValueError("Use format=grouped or passages with linked_chars")
    budget = positive(req["snippet_chars"], "snippet_chars") if "snippet_chars" in req else None
    if budget and not grouped:
        raise ValueError("Use format=grouped or passages with snippet_chars")
    terms = {query: query.casefold().replace("\r\n", "\n").replace("\r", "\n") for query in queries}
    scoped = any(k in req for k in ("start_line", "end_line", "section", "physical_page"))
    qualified = "line_contains" in req
    if qualified and (not isinstance(req["line_contains"], str) or not req["line_contains"]):
        raise ValueError("Supply a nonempty string for line_contains")
    if (grouped or scoped or qualified) and (not terms or "" in terms):
        raise ValueError("Supply nonempty queries for grouped or scoped search")
    if "physical_page" in req and any(k in req for k in ("section", "start_line", "end_line")):
        raise ValueError("Use physical_page separately from line or section filters")
    relevance = Relevance(terms) if mode == "terms" else None
    attachments = req.get("attachments", "include")
    if attachments not in ("include", "metadata", "refresh"):
        raise ValueError("Expected include, metadata or refresh for attachments")
    limit = positive(req["limit"], "limit") if "limit" in req else (25 if grouped else None)
    cursor = decode_cursor(req["cursor"], "search") if "cursor" in req else None
    if cursor and not grouped and output != "report":
        raise ValueError("Use format=grouped, passages or report with a cursor")
    offset = positive(cursor.get("offset"), "cursor offset") if cursor else 0
    include = filters(project, req)
    scan = bool(terms) and attachments != "metadata" and req.get("kind") in (None, "source")
    scan_pdf = scan and not any(k in req for k in ("section", "start_line", "end_line"))
    stamps = prepare_pdfs(project, include, attachments == "refresh", key) if scan_pdf else {}
    hits, warnings, pdf_snapshots = [], [], {}
    groups = {q: [] for q in terms}
    transaction = nullcontext(snapshot) if snapshot is not None else project.transaction(write=bool(linked and session))
    with transaction as db:
        version = db.execute("SELECT version FROM state").fetchone()[0]
        # Unfiltered searches need every matching attachment body. For
        # metadata filters, defer the copy until the row passes include().
        inline = scan and not {"title", "arxiv", "updated_after", "updated_before",
                               "media_type", "physical_page"}.intersection(req)
        for row in project.search_rows(db, key, inline=inline):
            if not include(row):
                continue
            if scoped:
                pdf = (row["media_type"] and document_kind(row["media_type"], row["filename"]) == "pdf"
                       and not row["supplied"])
                if bool(pdf) != ("physical_page" in req):
                    continue
            info = project.info(row)
            meta = {} if scoped or qualified else metadata(row, info, terms, relevance)
            matched = set(meta)
            first, pages = None, []
            if terms:
                text, doc, status, issues = content(project, db, row, stamps, scan)
                if doc == "pdf" and (grouped or output == "report"):
                    pdf_snapshots[row["id"]] = fingerprint([status, text])
                info["extraction_status"] = status
                if issues:
                    info["warnings"] = issues
                    warnings.append({"ref": info["ref"], "title": info["title"], "warnings": issues,
                                     "extraction_status": status})
                if doc:
                    counts = {}
                    edges = {}
                    if linked and not row["media_type"] and "[[" in text:
                        for n, target in citations(text):
                            edges.setdefault(n, []).append((n, target))
                    for names, loc in locations(text, doc, terms, req, info["ref"], relevance):
                        matched.update(names)
                        first = first or loc
                        if doc == "pdf" and (not pages or pages[-1] != loc["physical_page"]):
                            pages.append(loc["physical_page"])
                        if grouped:
                            if relevance and not relevance.retain(loc, offset + limit + 1):
                                # Even an invisible body match suppresses the metadata fallback.
                                for q in names:
                                    meta.pop(q, None)
                                continue
                            if edges:
                                begin, end = loc["line_range"]
                                loc["_links"] = [edge for n in range(begin, end + 1) for edge in edges.get(n, ())]
                            hit = None
                            for q in names:
                                meta.pop(q, None)
                                if not relevance:
                                    counts[q] = counts.get(q, 0) + 1
                                    if counts[q] > offset + limit + 1:
                                        continue
                                if hit is None:
                                    hit = {**info, **loc}
                                groups[q].append(hit)
                            # Within one ref all locations of a term rank equally.
                            # The extra hit proves has_more without scanning its tail.
                            if not relevance and len(terms) == 1 and counts[names[0]] > offset + limit:
                                break
                        elif doc != "pdf" and len(matched) == len(terms):
                            break
            if grouped:
                for q, loc in meta.items():
                    groups[q].append({**info, **loc})
            elif matched or not terms:
                location = first or next(iter(meta.values()), {"snippet": None})
                hit = {**info, **location, "matched_queries": [q for q in terms if q in matched]}
                if pages:
                    hit["pages"] = pages
                hits.append(hit)

        summary = {"warnings": warnings, "version": version,
                   "index_status": "partial" if warnings else "metadata_only" if attachments == "metadata" else "current"}
        params = {k: v for k, v in req.items() if k not in ("cursor", "limit", "query", "queries", "session", "default_session")}
        def signature(names):
            return fingerprint([project.project, version, params, names, pdf_snapshots])

        if cursor and cursor.get("signature") != signature(queries):
            raise ValueError("Stale or mismatched search cursor. Restart the search.")

        def paging(names, more):
            token = encode_cursor(kind="search", signature=signature(names), offset=offset+limit) if more else None
            return {"has_more": more, "next_cursor": token}

        stop = offset + limit if limit else None
        if grouped:
            results = []
            for q in queries:
                entries = groups[q]
                if relevance:
                    relevance.order(entries, q)
                    selected = (relevance.select(hit, q) for hit in entries[offset:stop])
                    page = [excerpt(hit, hit["anchor"], budget) for hit in selected]
                else:
                    entries.sort(key=lambda hit: rank(hit, {terms[q]}), reverse=True)
                    page = [excerpt(hit, terms[q], budget) for hit in entries[offset:stop]]
                if linked:
                    remaining = linked
                    preview = {k: req[k] for k in ("max_link_chars", "link_depth") if k in req}
                    for hit in page:
                        preview["linked_chars"] = remaining
                        linked_text(project, db, resolve, hit, preview, session, hit.pop("_links", []))
                        remaining -= sum(len(c.get("text", "")) for c in hit["linked"])
                if brief:
                    page = [passage(hit) for hit in page]
                results.append({"query": q, "hits": page, **paging([q], len(entries) > stop)})
            return {**summary, "groups": results, **paging(queries, any(g["has_more"] for g in results))}
    if terms:
        hits.sort(key=lambda hit: rank(hit, {terms[q] for q in hit["matched_queries"]}), reverse=True)
    items = hits[offset:stop]
    if output == "report":
        return {**summary, "items": items, **paging(queries, stop is not None and len(hits) > stop)}
    if output == "refs":
        return [hit["ref"] for hit in items]
    if output == "compact":
        def compact(hit):
            keys = ["ref", "title", "matched_queries", "warnings"]
            if hit["media_type"] and hit.get("field") in ("text", "search_text"):
                keys.append("match_ref")
            return {k: hit[k] for k in keys if k in hit}
        return [compact(hit) for hit in items]
    return items
