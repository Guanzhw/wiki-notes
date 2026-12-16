"""Render source-bound observations and filed actions using only public completed material."""

from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

CANDIDATES = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(CANDIDATES / name) for name in ("source_wiki", "evidence_wiki")]
import evidence
from source_wiki import source_files, source_info


class Number(str):
    """Keep the spelling, precision and sign of a JSON numeric token for display."""


def distinct(pairs):
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError("ambiguous duplicate key")
    return values


def invalid_number(_):
    raise ValueError("non-finite numeric token")


DECODER = json.JSONDecoder(object_pairs_hook=distinct, parse_int=Number, parse_float=Number, parse_constant=invalid_number)


def encode(value):
    if isinstance(value, Number):
        return value
    if isinstance(value, dict):
        return "{" + ", ".join(encode(k) + ": " + encode(v) for k, v in value.items()) + "}"
    if isinstance(value, list):
        return "[" + ", ".join(encode(v) for v in value) + "]"
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def keypath(parent, name):
    return parent + "/" + str(name).replace("~", "~0").replace("/", "~1")


def rows(value, path):
    """Every projected row carries its original ordinal/path and named fields."""
    if isinstance(value, dict) and value:
        for name, cell in value.items():
            yield from rows(cell, keypath(path, name))
    elif isinstance(value, list) and value:
        for i, row in enumerate(value):
            # Keep the field names on each row so a missing column never shifts the next cell.
            yield f"{keypath(path, i)}  {encode(row)}"
    else:
        yield f"{path}  {encode(value)}"


OPAQUE_ACTION = object()


BLOCK = re.compile(r"(?m)^[ \t]*(?=[{\[])")


def display(text, path="$"):
    """Recognize standalone JSON blocks in prose. Preserve every surrounding qualification."""
    # In particular, do not collapse duplicate keys in a syntactically complete JSON value.
    if text.lstrip().startswith(("{", "[")):
        try:
            json.loads(text)
        except ValueError:
            pass
        else:
            try:
                DECODER.decode(text)
            except ValueError:
                return text
    blocks = []
    cursor = 0
    for match in BLOCK.finditer(text):
        if match.end() < cursor:
            continue
        try:
            obj, end = DECODER.raw_decode(text, match.end())
        except ValueError:
            continue
        if not isinstance(obj, (list, dict)):
            continue
        blocks.append((match.start(), end, obj))
        cursor = end
    if not blocks:
        table = evidence.csv_rows(text)
        if table:
            return "\n".join(f"{keypath(path, i)}  {encode(dict(row))}" for i, row in enumerate(table))
        return text
    out, cursor = [], 0
    for i, (start, end, obj) in enumerate(blocks):
        if text[cursor:start]:
            out.append(text[cursor:start])
        ref = path if len(blocks) == 1 else f"{path}#block{i+1}"
        out.append("\n".join(rows(obj, ref)))
        cursor = end
    out.append(text[cursor:])
    return "".join(out)


def raw_body(value):
    return value if isinstance(value, str) and not isinstance(value, Number) else encode(value)


def digest(raw):
    return sha256(raw).hexdigest()


def archive(memory):
    entries = []
    for number, path in source_files(memory):
        raw = path.read_bytes()
        n = number
        kind, title = source_info(raw, n)
        text = raw.decode()
        obj = None
        if kind == "own_submission":
            try:
                obj = DECODER.decode(text)
            except ValueError:
                obj = OPAQUE_ACTION
        entries.append((f"S{n}", path.relative_to(memory).as_posix(), title, text, obj))
    return entries


def render(memory, prompt, work):
    """Yield INDEX, derived pages, displayed-source anchors, and coverage. Does not write."""
    entries = archive(memory)
    if not entries:
        return "# Project INDEX\n", {}, [], {}
    current = {p.read_bytes() for p in work.rglob("*") if p.is_file()}
    uses = Counter()
    for _, _, _, _, action in entries:
        if isinstance(action, dict):
            uses.update(set(raw_body(v).encode() for v in action["past_inputs"].values()))
    pages, anchors, coverage = {}, [], {}
    primary = ["## Independent project material"]
    filings = ["## Previously filed actions"]
    selected = None
    readable = evidence.VIEW_CHARACTERS

    def put(index, source, locator, label, body, fallback):
        index.append(label + ": " + body)
        anchors.append({"source_path":source, "locator":locator,
                        "projection":fallback})

    for code, source, title, text, action in entries:
        link = f"[[records/{code}]]"
        original = f"[[{source.removesuffix('.md')}|Verbatim {code}]]"
        page = [f"# {code} · {title}", "", original]
        if action is OPAQUE_ACTION:
            page += ["", "## Original filed record", text]
            filings += ["", f"{link} · {title}", "Ambiguous field names; inspect the original filed record."]
            coverage[code] = "linked"
        elif action is None:
            shown = display(text)
            page += ["", "## Source content", shown]
            primary += ["", f"{link} · {title}"]
            if text.encode() in current:
                primary.append("Source also available as current work material. " + link)
                coverage[code] = "linked"
            elif len(shown) <= readable:
                put(primary, source, "$", "Complete content", shown, "source with named record paths")
                coverage[code] = "complete"
            else:
                if selected is None:
                    selected = defaultdict(list)
                    for item in evidence.select(memory, prompt, work):
                        selected[item.source].append(item)
                excerpts = selected[source]
                primary.append("Full source in " + link + ("; indexed excerpts follow." if excerpts else "."))
                for item in excerpts:
                    put(primary, source, item.locator, item.locator, item.text, "historical excerpt")
                coverage[code] = "excerpts" if excerpts else "linked"
        else:
            request = action["past_task"]
            actual = "\n".join(rows(action["own_submission"], "$/own_submission"))
            has_reply = "observed_feedback" in action
            reply = raw_body(action["observed_feedback"]) if has_reply else None
            page += ["", "## Original request", request, "", "## Inputs to this action"]
            filings += ["", f"{link} · {title}"]
            for name, item in action["past_inputs"].items():
                body = raw_body(item)
                key = body.encode()
                shared = uses[key] > 1 or len(body) > readable or key in current
                locator = keypath("$/past_inputs", name)
                if shared:
                    target = f"records/data/{digest(key)}.txt"
                    pages[target] = body.encode()
                    excerpt = f"[[{target}|{name}]]"
                else:
                    excerpt = body
                page += [locator, excerpt]
                # An external reply can only be interpreted in the context of the historical input.
                # Current material and large attachments remain linked.
                if has_reply:
                    put(filings, source, locator, f"Earlier input {name}", excerpt, "prior input or exact-file reference")
            page += ["", "## Actual submission", actual, "", "## External reply",
                     reply if has_reply else "No external reply was recorded."]
            for locator, label, content in [("$/own_submission","Filed values",actual),
                                            ("$/observed_feedback","External reply",reply)]:
                if content is None:
                    filings.append("No external reply recorded.")
                    continue
                if len(content) <= readable and content.encode() not in current:
                    put(filings, source, locator, label, content, "named filed values or recorded reply")
                    coverage[code + locator] = "complete"
                else:
                    filings.append(f"{label}: {link} (complete section).")
                    coverage[code + locator] = "linked"
        pages[f"records/{code}.md"] = ("\n".join(page) + "\n").encode()

    header = ["# Project INDEX", "",
              "Source numbers and paths identify the original record and row. Omitted fields are unrecorded; keep explicit values literal. "
              "An earlier filing or simple acknowledgement does not establish external verification. Open its source page for the original request, inputs, result and reply."]
    if len(primary) > 1:
        header += [""] + primary
    if len(filings) > 1:
        header += [""] + filings
    return "\n".join(header) + "\n", pages, anchors, coverage
