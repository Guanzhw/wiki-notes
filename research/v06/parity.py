"""Differential literal search on scopes, Unicode, fixed metadata and revisions."""

import base64
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
from plugin import WikiNotes
from .engines import parent


def check(old, new, args):
    calls = 0
    while True:
        before = old.search(**args)
        after = new.search(**args)
        assert before == after, args
        calls += 1
        if not isinstance(before, dict) or not before.get("has_more"):
            return calls
        args = dict(args, cursor=after["next_cursor"])


def run(path, previous):
    w = WikiNotes(path, "lab")
    original = previous(path, "lab")
    text = "# Guide\r\nStraße\nβ\nβ\n" + "x Straße limit\n" * 10 + "ßß\n🍏\rLast"
    encoded = base64.b64encode(text.encode()).decode()
    a = w.request("create", title="Straße", text=text, kind="source")["ref"]
    b = w.request(
        "create",
        title="private",
        description="Straße",
        text="# Guide\n" + f"β [[{a}#L2]]\u2028" * 7 + "\n# NEXT\nßß",
    )["ref"]
    c = w.request("create", title="Outside", text="ASCII only.\n" + "limit set\n" * 9)["ref"]
    w.request("create", title="archive", attachment={"filename": "abc.txt", "base64": encoded})
    w.request(
        "create", title="archive", attachment={"filename": "abc.bin", "base64": "AA=="}, search_text=text
    )
    w.request("edit", ref="INDEX.md", before="", after=f"β [[{b}]]\nßß")
    sample = [
        ["Strasse"],
        ["STRASSE", "β", "STRASSE"],
        ["Straße\r\nβ"],
        ["β"],
        ["S"],
        ["🍏"],
        ["limit"],
        ["absent"],
        ["β\nβ"],
        ["ss"],
        ["limit", "🍏", "Straße\nβ"],
    ]
    options = [
        {},
        {"section": "guide"},
        {"ref": b},
        {"start_line": 3, "end_line": 8},
        {"kind": "source"},
        {"line_contains": "limit"},
        {"attachments": "metadata"},
        {"title": "Straße"},
    ]
    count = 0
    for queries, opts, fmt in product(sample, options, ("compact", "report", "passages", "grouped")):
        args = dict(opts, queries=queries, format=fmt, limit=3)
        if fmt in {"passages", "grouped"}:
            args.update(snippet_chars=7, context_lines=2, linked_chars=10, max_link_chars=3)
        count += check(original, w, args)
    for ref in a, b, c:
        body = w.read(ref, structured=True)["text"]
        w.request("edit", ref=ref, before=body, after="new\nvalue\nß\n")
        count += check(original, w, dict(query="new", format="passages", limit=1))
        w.request("delete", ref=ref)
        count += check(original, w, dict(query="S", format="grouped", limit=2))
    return count


if __name__ == "__main__":
    with parent("v0.5.4") as previous, TemporaryDirectory() as tmp:
        print("Equal search pages", run(Path(tmp), previous))
