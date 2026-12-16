"""Lossless session-local references for repeated string-valued prior input attachments."""

from collections import defaultdict
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import sys

CANDIDATES = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(CANDIDATES / d) for d in ("evidence_wiki","source_wiki")]
from evidence import VIEW_CHARACTERS
from source_wiki import source_files, source_info


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def ws(text, i):
    while i < len(text) and text[i] in " \n\r\t":
        i += 1
    return i


DECODER = json.JSONDecoder()


def members(text, start):
    """Decode an object, retaining the exact character spans of its immediate values."""
    pos = ws(text, start)
    if text[pos:pos + 1] != "{":
        raise ValueError("expected object")
    fields = {}
    pos = ws(text, pos + 1)
    if text[pos:pos + 1] == "}":
        return fields
    while pos < len(text):
        key, end = DECODER.raw_decode(text, pos)
        pos = ws(text, end)
        if not isinstance(key, str) or key in fields or text[pos:pos + 1] != ":":
            raise ValueError("ambiguous JSON field")
        begin = ws(text, pos + 1)
        value, end = DECODER.raw_decode(text, begin)
        fields[key] = (begin, end, value)
        pos = ws(text, end)
        if text[pos:pos + 1] == "}":
            return fields
        if text[pos:pos + 1] != ",":
            raise ValueError("incomplete JSON field")
        pos = ws(text, pos + 1)
    raise ValueError("unclosed JSON object")


@dataclass(frozen=True)
class Attachment:
    name: str
    start: int
    end: int
    content: bytes
    sha: str


def candidates(text):
    try:
        container = members(text, 0)
        if "past_inputs" not in container:
            return []
        inputs = members(text, container["past_inputs"][0])
    except ValueError:
        # Leave even the reading view untouched when a repeated field cannot be identified uniquely.
        return []
    items = []
    for name, (begin, end, value) in inputs.items():
        if isinstance(value, str) and len(value) > VIEW_CHARACTERS:
            try:
                raw = value.encode()
            except UnicodeEncodeError:
                continue
            items.append(Attachment(name, begin, end, raw, digest(raw)))
    return items


def project(memory, work):
    """Return relative path -> bytes overlays and source references and byte spans.

    Does not write or render the INDEX. An empty projection is the original R01 view.
    """
    origins = defaultdict(set)
    records = []
    for number, path in source_files(memory):
        raw = path.read_bytes()
        ordinal = number
        name = path.relative_to(memory).as_posix()
        text = raw.decode()
        kind, _ = source_info(raw, ordinal)
        if kind == "own_submission":
            items = candidates(text)
            if items:
                records.append((name, raw, text, items))
                for item in items:
                    origins[item.sha].add(ordinal)
        elif len(text) > VIEW_CHARACTERS:
            origins[digest(raw)].add(ordinal)
    if not records:
        return {}, {}
    current = {digest(path.read_bytes()) for path in work.rglob("*") if path.is_file() and path.stat().st_size > VIEW_CHARACTERS}
    overlays = {}
    proofs = {}
    for name, raw, text, items in records:
        selected = [item for item in items if item.sha in current or len(origins[item.sha]) > 1]
        if not selected:
            continue
        original = f"source-archive/verbatim/{Path(name).stem}.json"
        overlays[original] = raw
        cursor = 0
        pieces, changes = [], []
        for item in selected:
            target = f"source-archive/inputs/{item.sha}.txt"
            overlays[target] = item.content
            note = (f"Reading view: repeated historical input. Exact input: [[{target}]]. "
                    f"Entire verbatim record: [[{original}]].")
            encoded = json.dumps(note, ensure_ascii=False)
            pieces.extend([text[cursor:item.start], encoded])
            start = len(text[:item.start].encode())
            old = text[item.start:item.end].encode()
            changes.append({"name":item.name, "start_byte":start, "end_byte":start + len(old),
                            "replacement":encoded,
                            "input_path":target,
                            "distinct_prior_sources":sorted(origins[item.sha]), "matches_current_bytes":item.sha in current})
            cursor = item.end
        pieces.append(text[cursor:])
        view = "".join(pieces).encode()
        overlays[name] = view
        proofs[name] = {"original_path":original,
                        "changes":changes}
    return overlays, proofs
