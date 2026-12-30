"""Derived PDF text belongs to the current attachment. It is never a separate note."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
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


def prepare_pdfs(project, include, refresh, key=None):
    """Extract outside project transactions. Publish each finished file independently."""
    with project.transaction() as db:
        files = [row["file"] for row in project.search_rows(db, key, media=True)
                 if include(row) and document_kind(row["media_type"], row["filename"]) == "pdf"
                 and not row["search_text"]]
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
        if key is None or len(files) > 1:
            cached = dict(db.execute("SELECT file,stamp FROM pdf_text"))
        else:
            cached = dict(db.execute("SELECT file,stamp FROM pdf_text WHERE file=?", (files[0],)))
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
