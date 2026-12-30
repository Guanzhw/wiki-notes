"""Shared one-based text selections and stateless, snapshot-bound continuations."""
import base64
from bisect import bisect_right
from itertools import accumulate
import hashlib
import json
import re


LINE_END = re.compile(r"\r\n|[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]")
OPEN_LINK = re.compile(r"(?<!\\)\[\[")
LINK = re.compile(r"\[\[([^\[\]|]+)(?:\|[^\[\]]*)?\]\]")
READ_OPTIONS = ("start_line", "end_line", "section", "paragraph", "context_lines", "physical_page",
                "char_offset", "expected_revision", "max_chars", "cursor", "view", "linked_chars", "max_link_chars", "link_depth")


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def selection_fingerprint(ref, revision, options, text):
    """Same JSON bytes as fingerprint([ref, revision, options, text]), without a second full body."""
    size = 65536
    if len(text) <= size:
        return fingerprint([ref, revision, options, text])
    fields = json.dumps([ref, revision, options], sort_keys=True, ensure_ascii=False)
    digest = hashlib.sha256((fields[:-1] + ', "').encode())
    for pos in range(0, len(text), size):
        part = text[pos:pos+size]
        if part.isascii() and '"' not in part and '\\' not in part and part.isprintable():
            digest.update(part.encode())
        else:
            # With ensure_ascii=False JSON escapes each code point independently.
            quoted = json.dumps(part, ensure_ascii=False).encode()
            digest.update(memoryview(quoted)[1:-1])
    digest.update(b'"]')
    return digest.hexdigest()


# The prefix identifies the operation and wire version. Keep the entire
# snapshot fingerprint in binary, with the offset and selection as UTF-8.
_PREFIX = {"read": "r1.", "search": "s1.", "changes": "c1."}


def encode_cursor(*, kind, signature, offset, options=None):
    fields = json.dumps([offset, options], separators=(",", ":"), ensure_ascii=False).encode()
    return _PREFIX[kind] + base64.urlsafe_b64encode(bytes.fromhex(signature) + fields).decode()


def decode_cursor(value, kind):
    if isinstance(value, str):
        try:
            if value.startswith(_PREFIX[kind]):
                raw = base64.b64decode(value[len(_PREFIX[kind]):], altchars=b"-_", validate=True)
                fields = json.loads(raw[32:])
                if isinstance(fields, list) and len(fields) == 2:
                    offset, options = fields
                    result = {"kind": kind, "signature": raw[:32].hex(), "offset": offset}
                    if kind == "read":
                        result["options"] = options
                    return result
            else:
                # Cursors issued through v0.5.2 used a single JSON object.
                data = json.loads(base64.b64decode(value, altchars=b"-_", validate=True))
                if isinstance(data, dict) and data.get("kind") == kind:
                    return data
        except ValueError:
            pass
    raise ValueError(f"Invalid {kind} cursor")


def positive(value, name, minimum=1):
    if type(value) is not int or value < minimum:
        raise ValueError(f"Expected an integer >= {minimum} for {name}")
    return value


def validate_bounds(options):
    for key in ("start_line", "end_line", "paragraph", "physical_page", "max_chars", "linked_chars"):
        if key in options:
            positive(options[key], key)
    for key in ("max_link_chars", "link_depth"):
        if key in options:
            positive(options[key], key)
            if "linked_chars" not in options:
                raise ValueError(f"Supply linked_chars with {key}")
    positive(options.get("context_lines", 0), "context_lines", 0)
    if "end_line" in options and options["end_line"] < options.get("start_line", 1):
        raise ValueError("end_line precedes start_line")
    if "section" in options and (not isinstance(options["section"], str) or not options["section"].strip()):
        raise ValueError("Expected a nonempty section heading")


def markdown_lines(lines):
    """Keep physical positions while ignoring Markdown fence contents."""
    fence = ""
    for line in lines:
        if fence:
            if re.fullmatch(r" {0,3}" + fence[0] + "{" + str(len(fence)) + r",}\s*", line):
                fence = ""
            yield None
        elif start := re.match(r" {0,3}(`{3,}|~{3,})", line):
            fence = start[1]
            yield None
        else:
            yield line


def citations(text, *, first=1, normalized=False, start=0, end=None, malformed=None, positions=False,
              visible_from=0, with_end=False):
    """Parse in the original Markdown context, even for a slice inside a fence."""
    lines = text.splitlines(keepends=True)
    pos = 0
    for n, (raw, line) in enumerate(zip(lines, markdown_lines(lines)), 1):
        if n < first:
            continue
        if end is not None and pos >= end:
            break
        if line and "[[" in line:
            # Mask same-line code spans without changing the offsets in a partial read.
            if "`" in line:
                line = re.sub(r"(?<!`)(`+)(?!`).*?(?<!`)\1(?!`)", lambda m: " " * len(m[0]), line)
            boundary = len(line) if end is None or malformed is not None else end - pos
            for opening in OPEN_LINK.finditer(line, 0, boundary):
                match = LINK.match(line, opening.start())
                if match is None:
                    if malformed is not None:
                        malformed.append((n, line[opening.start():].strip()))
                # A cursor can split even the opening brackets. Assign the
                # citation to the window containing its final character.
                elif (pos + match.start() >= visible_from and pos + match.end() > start
                      and (end is None or pos + match.end() <= end)):
                    if positions:
                        yield pos + match.start(1), pos + match.end(1), match[1]
                    elif with_end:
                        yield pos + match.end(), n, match[1]
                    else:
                        yield n, match[1]
        pos += len(raw.splitlines()[0]) + 1 if normalized else len(raw)


def headings(lines):
    for i, line in enumerate(markdown_lines(lines)):
        if not line:
            continue
        heading = re.match(r" {0,3}(#{1,6})\s+(.+)", line)
        if heading:
            yield i, len(heading[1]), re.sub(r"\s+#+\s*$", "", heading[2]).strip()


class Sections:
    """Index unique heading ranges in the same normalized text returned by read."""

    def __init__(self, text):
        lines = text.splitlines()
        self.text = "\n".join(lines)
        self.starts = list(accumulate((len(line) + 1 for line in lines), initial=0))
        self.raw = list(accumulate(map(len, text.splitlines(keepends=True)), initial=0))
        self.spans = {}
        pending = []

        def close(stop, depth):
            while pending and pending[-1][0] >= depth:
                _, first, title = pending.pop()
                # Exclude the terminator before the next heading, just as read does.
                span = self.starts[first], self.starts[stop] - 1
                self.spans[title] = None if title in self.spans else span

        for first, depth, title in headings(lines):
            close(first, depth)
            pending.append((depth, first, title.casefold()))
        close(len(lines), 0)

    def original(self, pos):
        line = bisect_right(self.starts, pos) - 1
        return self.raw[line] + pos - self.starts[line]


def bounds(lines, options):
    """Return a half-open range. Missing sections and paragraphs do not match."""
    first, stop = 0, len(lines)
    if "section" in options:
        target = options["section"].strip().casefold()
        level = None
        for i, depth, title in headings(lines):
            if level is not None and depth <= level:
                stop = i
                break
            if level is None and title.casefold() == target:
                first, level = i, depth
        if level is None:
            return None
        if "paragraph" in options:
            first += 1
    if "paragraph" in options:
        n = options["paragraph"]
        for i in range(first, stop):
            if not lines[i].strip():
                continue
            if i == first or not lines[i-1].strip():
                n -= 1
                if not n:
                    first = i
                    stop = next((j for j in range(i+1, stop) if not lines[j].strip()), stop)
                    break
        if n:
            return None
    first = max(first, options.get("start_line", 1) - 1)
    stop = min(stop, options.get("end_line", stop))
    return first, stop


def read_options(req, part):
    options = {k: req[k] for k in READ_OPTIONS if k in req}
    cursor = None
    if isinstance(part, str) and part.startswith("search_text="):
        options["view"], part = "search_text", part.split("=", 1)[1]
    if part is not None:
        options["part"] = part
    if "cursor" in options:
        cursor = decode_cursor(options.pop("cursor"), "read")
        old = cursor.get("options")
        if not isinstance(old, dict) or any(k != "max_chars" and old.get(k) != v for k, v in options.items()):
            raise ValueError("Read cursor does not match the selection")
        options = {**old, **options}
    validate_bounds(options)
    if "char_offset" in options:
        positive(options["char_offset"], "char_offset", 0)
    if "expected_revision" in options:
        positive(options["expected_revision"], "expected_revision")
    if "view" in options and options["view"] != "search_text":
        raise ValueError("Expected view=search_text")
    return options, cursor


def shares(sizes, total):
    """Round-robin by character without looping once per character."""
    low, high = 0, min(total, max(sizes, default=0))
    while low < high:
        mid = (low + high + 1) // 2
        if sum(min(n, mid) for n in sizes) <= total:
            low = mid
        else:
            high = mid - 1
    counts = [min(n, low) for n in sizes]
    spare = total - sum(counts)
    for i, n in enumerate(sizes):
        if not spare:
            break
        if counts[i] < n:
            counts[i] += 1
            spare -= 1
    return counts


class TextPlan:
    """One selected snapshot, rendered after all successful requests have a size."""
    def __init__(self, total):
        self.total = total
        self.size = 0
        self.render = None


def line_at(text, start_line, index):
    # A CRLF split by a one-character budget is still one line ending.
    if 0 < index < len(text) and text[index-1:index+1] == "\r\n":
        index -= 1
    return start_line + len(LINE_END.findall(text[:index]))


def window(result, options, cursor, *, pdf=False, links=None, plan=None):
    if "expected_revision" in options and "revision" not in result:
        raise ValueError("expected_revision requires a stored ref")
    text = result["text"]
    start_line = 1
    selected_lines = None
    part = result.get("part") or {}
    selection = {k: options[k] for k in ("start_line", "end_line", "paragraph", "section") if k in options}
    if options.get("citation") and part and "lines" not in part:
        raise ValueError("Expected text line citation")
    if "lines" in part:
        if "start_line" in selection or "end_line" in selection:
            raise ValueError("Supply a line locator or start_line/end_line")
        selection.update(start_line=part["lines"][0], end_line=part["lines"][-1])
    if pdf and (selection or "context_lines" in options):
        raise ValueError("Use physical_page for a PDF, not text line selectors")
    if selection:
        lines = text.splitlines()
        if options.get("citation") and selection.get("end_line", 0) > len(lines):
            raise ValueError("Citation exceeds current line count")
        span = bounds(lines, selection)
        if span is None:
            raise ValueError("Section or paragraph not found")
        first, stop = span
        context = options.get("context_lines", 0)
        first, stop = (max(0, first-context), stop+context) if first < stop else (first, first)
        selected_lines = lines[first:stop]
        text = "\n".join(selected_lines)
        start_line = first + 1
    initial = options.get("char_offset", 0)
    if initial and initial >= len(text):
        raise ValueError("char_offset exceeds selected text")
    offset, budget = initial, options.get("max_chars", len(text))

    def signature():
        params = {k: v for k, v in options.items() if k != "max_chars"}
        return selection_fingerprint(result["ref"], result.get("revision"), params, text)

    signed = signature() if cursor else None
    if cursor:
        offset = positive(cursor.get("offset"), "cursor offset", 0)
        if cursor.get("signature") != signed or offset < initial or offset >= len(text):
            raise ValueError("Stale or mismatched read cursor. Read the ref again.")

    length = len(text)
    demand = min(budget, length - offset)
    last_line = start_line + len(selected_lines) - 1 if selected_lines else None
    local = offset
    candidates = None
    if plan is not None:
        # No individual share can exceed the entire pool. Discard the raw body
        # and retain only the largest possible slice while other refs are read.
        stop = offset + min(plan.total, demand)
        if links is not None:
            candidates = list(citations(result["text"], first=start_line, normalized=bool(selection),
                                        start=offset, end=stop, visible_from=initial, with_end=True))
        if offset or stop < length:
            signed = signed or signature()  # Always bind the entire selection.
            if offset and not pdf:
                start_line = line_at(text, start_line, offset)
            text = text[offset:stop]
            local = 0
        result.pop("text")

    def render(size):
        end = offset + size
        if not size and offset < length:
            result["deferred"] = True
        if "char_offset" in options:
            result["char_offset"] = offset
        if candidates is not None:
            links.extend((n, target) for closing, n, target in candidates if closing <= end)
        elif links is not None:
            links.extend(citations(result["text"], first=start_line, normalized=bool(selection),
                                   start=offset, end=end, visible_from=initial))
        result.update(text=text[local:local+size], has_more=end < length, next_cursor=None)
        if result["has_more"]:
            result["next_cursor"] = encode_cursor(kind="read", signature=signed or signature(),
                                                   offset=end, options=options)
        if not pdf:
            result["line_range"] = None
            if size or (not length and last_line is not None):
                last = last_line if last_line is not None and end == length else (
                    line_at(text, start_line, local + max(0, size-1)))
                result["line_range"] = [line_at(text, start_line, local), last]
        return result

    if plan is None:
        return render(demand)
    plan.size = demand
    plan.render = render
    return result
