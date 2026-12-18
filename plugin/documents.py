"""Read the current attachment in memory. Poppler is only needed for PDFs."""
import base64
import codecs
from email.message import Message
from pathlib import Path
import subprocess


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


def read_pdf(data, page, images):
    # Both commands accept stdin. No working copy or second source in the store.
    pages = ["-f", str(page), "-l", str(page)] if page else []
    warnings = []

    def run(tool, *args):
        try:
            proc = subprocess.run([tool, *pages, *args], input=data, capture_output=True)
        except OSError:
            warnings.append(f"Cannot start {tool}. Install Poppler and put {tool} on PATH.")
            return b""
        if proc.returncode:
            message = proc.stderr.decode(errors="replace").strip().splitlines()
            warnings.append(f"{tool}: " + (message[-1] if message else f"exit {proc.returncode}"))
            return b""
        return proc.stdout

    text = run("pdftotext", "-layout", "-enc", "UTF-8", "-", "-").decode().rstrip("\f\r\n")
    result = {"representation": "document", "text": text}
    if page and images:
        png = run("pdftoppm", "-singlefile", "-png", "-scale-to", "1800", "-")
        if png:
            result["page_png"] = base64.b64encode(png).decode()
    if not text.strip() and "page_png" not in result:
        if not warnings:
            warnings.append("No extractable PDF text. Use #page=N in an image-capable host.")
        raise ValueError(" ".join(warnings))
    if warnings:
        result["warnings"] = warnings
    return result
