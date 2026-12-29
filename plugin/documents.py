"""Read stored attachments on demand. Only PDFs need external tools."""
import base64
import codecs
from email.message import Message
from pathlib import Path
import re
import shutil
import subprocess

from .pdf_unicode import recover


class ExtractionError(ValueError):
    """The original is preserved but no readable representation was delivered."""


TEXT_EXTENSIONS = set("""
    .txt .md .markdown .rst .csv .tsv .json .jsonl .ndjson .yaml .yml .toml .xml .ini .sql
    .py .js .jsx .ts .tsx .mjs .cjs .go .rs .java .c .h .cpp .hpp .cs .rb .sh .ps1 .html .css
""".split())


def document_kind(mime, filename):
    mime = mime.partition(";")[0].strip().lower()
    ext = Path(filename).suffix.lower()
    if mime == "application/pdf" or ext == ".pdf":
        return "pdf"
    if (
        mime.startswith("text/")
        or mime in ("application/json", "application/xml", "application/javascript")
        or mime.endswith("+json")
        or ext in TEXT_EXTENSIONS
    ):
        return "text"
    return None


def decode_text(data, mime):
    if data.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        return data.decode("utf-32")
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16")
    header = Message()
    header["Content-Type"] = mime
    encoding = header.get_content_charset() or "utf-8-sig"
    try:
        return data.decode(encoding)
    except (LookupError, UnicodeError) as exc:
        raise ValueError(f"Cannot decode attachment as {encoding}") from exc


def mapping_problem(path, page, extraction):
    # Xpdf can drop all Chinese text yet return exit code 0 and a valid Latin header.
    errors = extraction.stderr.lower()
    if any(word in errors for word in (
        b"cmap", b"tounicode", b"unknown character collection", b"failed to parse font", b"no font in show"
    )):
        return "pdftotext reported a font or CMap error."
    # Optional check for silent corruption. Standard fonts can work without ToUnicode.
    if not extraction.stdout.strip() or not shutil.which("pdffonts"):
        return None
    try:
        fonts = pdf_command("pdffonts", page, path.name, cwd=path.parent)
    except ValueError:
        return None
    # Poppler reports encoding, emb, sub, uni. Xpdf instead marks problematic fonts with X.
    if any(
        re.search(rb"\bCID .+\sIdentity-[HV]\s+(?:yes|no)\s+(?:yes|no)\s+no\s", line)
        or re.search(rb"\bno\s+X\s+(?:\d+\s+\d+|\[none\])\s*$", line)
        for line in fonts.stdout.splitlines()
    ):
        return "pdffonts flagged a possible Unicode mapping problem."
    return None


def pdf_command(tool, page, *args, **options):
    pages = ["-f", str(page), "-l", str(page)] if page else []
    try:
        proc = subprocess.run([tool, *pages, *args], capture_output=True, **options)
    except OSError as exc:
        raise ValueError(f"Cannot start {tool}. Install Poppler and put {tool} on PATH.") from exc
    if proc.returncode:
        message = proc.stderr.decode(errors="replace").strip().splitlines()
        raise ValueError(f"{tool}: " + (message[-1] if message else f"exit {proc.returncode}"))
    return proc


def extract_pdf(path, page=None):
    # Xpdf 4.00 needs a filename. Pass the stored ASCII basename even on Unicode paths.
    proc = pdf_command("pdftotext", page, "-layout", "-enc", "UTF-8", path.name, "-", cwd=path.parent)
    problem = mapping_problem(path, page, proc)
    return proc.stdout.decode(errors="replace").removesuffix("\f").rstrip("\r\n"), problem


def read_pdf(path, page, images, *, extracted=None):
    warnings = []
    try:
        text, problem = extracted if extracted is not None else extract_pdf(path, page)
    except ValueError as exc:
        text, problem = "", None
        warnings.append(str(exc))
    if not problem and re.search(r"[\x00-\x08\x0b\x0e-\x1f\ufffd]", text):
        problem = "Unexpected control or replacement characters in PDF text."
    method = None
    if not warnings and (problem or not text.strip() or not shutil.which("pdffonts")):
        try:
            text, method = recover(path, page, text)
        except ImportError:
            if problem:
                warnings.append("Install PyMuPDF in the host Python to try local character recovery.")
        except (OSError, RuntimeError, ValueError):
            warnings.append("Alternate PDF decoding failed. Verify the page image with #page=N.")
    if problem or method:
        note = f"Recovered text via {method}." if method else "Text may be missing or wrong."
        warnings.append(f"{problem or 'PDF character mapping issue.'} {note} Verify the page image with #page=N.")
    status = "failed" if not text.strip() else "partial" if warnings else "ready"
    result = {"representation": "document", "text": text, "extraction_status": status}
    if page and images:
        # Keep the renderer's working directory (and its font cache) outside the store.
        try:
            with path.open("rb") as pdf:
                png = pdf_command("pdftoppm", page, "-singlefile", "-png", "-scale-to", "1800", "-", stdin=pdf)
            if png.stdout:
                result["page_png"] = base64.b64encode(png.stdout).decode()
        except ValueError as exc:
            warnings.append(str(exc))
    if not text.strip() and "page_png" not in result:
        if not warnings:
            warnings.append("No extractable PDF text. Use #page=N in an image-capable host.")
        raise ExtractionError(" ".join(warnings))
    if warnings:
        result["warnings"] = warnings
    return result
