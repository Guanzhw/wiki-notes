"""Derived PDF text belongs to the current attachment. It is never a separate note."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
import fnmatch
import importlib.util
import json
from pathlib import Path
import shutil
import sqlite3

from .documents import document_kind, extract_pdf, read_pdf


def _stamp(path):
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns


def _tools():
    # Upgrading the extractor or adding Unicode recovery should repair an old cache.
    paths = [shutil.which(name) for name in ("pdftotext", "pdffonts")]
    pdf = importlib.util.find_spec("pymupdf")
    paths.append(pdf.origin if pdf else None)
    return [(name, _stamp(Path(name))) for name in paths if name]


def prepare_pdfs(project, media_type, refresh):
    """Extract outside project transactions. Publish each finished file independently."""
    with project.transaction() as db:
        files = [file for file, name, mime in db.execute(
            "SELECT file,filename,media_type FROM objects WHERE media_type != ''"
        ) if (not media_type or fnmatch.fnmatchcase(mime, media_type)) and document_kind(mime, name) == "pdf"]
    if not files:
        return {}

    stamps = {}
    tools = _tools()
    with closing(sqlite3.connect(project.db, timeout=30, isolation_level=None)) as db, ThreadPoolExecutor() as pool:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS pdf_text(
                file TEXT PRIMARY KEY, stamp TEXT, body TEXT, warnings TEXT);
            CREATE TRIGGER IF NOT EXISTS forget_pdf AFTER DELETE ON objects
                BEGIN DELETE FROM pdf_text WHERE file=old.file; END;
        """)
        cached = dict(db.execute("SELECT file,stamp FROM pdf_text"))
        pending = {}
        for file in files:
            path = project.root / file
            try:
                stamp = json.dumps((_stamp(path), tools))
            except OSError:
                continue
            stamps[file] = stamp
            if refresh or cached.get(file) != stamp:
                pending[pool.submit(extract_pdf, path)] = file
        # Only independent CLI processes run concurrently. Keep MuPDF and SQLite on this thread.
        for job in as_completed(pending):
            file = pending.pop(job)
            try:
                result = read_pdf(project.root / file, None, False, extracted=job.result())
            except ValueError as exc:
                result = {"text": "", "warnings": [str(exc)]}
            # A concurrent delete must not recreate the removed attachment's text.
            db.execute("""INSERT OR REPLACE INTO pdf_text
                          SELECT file,?,?,? FROM objects WHERE file=?""",
                       (stamps[file], result["text"], json.dumps(result.get("warnings", [])), file))
    return stamps


def pdf_body(db, file, stamps):
    if file in stamps:
        cached = db.execute("SELECT body,warnings FROM pdf_text WHERE file=? AND stamp=?",
                            (file, stamps[file])).fetchone()
        if cached:
            return cached[0], json.loads(cached[1])
    return "", ["PDF text unavailable. Retry with attachments=refresh."]


def find_body(text, terms, pdf, ref):
    """Preserve physical page numbers across empty pages and handle Unicode case folding."""
    found = set()
    evidence = {}
    for page, part in enumerate(text.split("\f") if pdf else [text], 1):
        folded = part.casefold()
        matches = {query for query, term in terms.items() if term in folded}
        if not matches:
            continue
        found.update(matches)
        if pdf:
            evidence.setdefault("pages", []).append(page)
        if "match_ref" not in evidence:
            for n, line in enumerate(part.splitlines(), 1):
                lower = line.casefold()
                if any(terms[q] in lower for q in matches):
                    evidence["match_ref"] = ref + (f"#page={page}" if pdf else f"#L{n}")
                    evidence["snippet"] = line
                    break
    return found, evidence
