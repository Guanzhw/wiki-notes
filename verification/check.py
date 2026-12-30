"""Build the Lean oracle and replay its inputs through the real Python/SQLite API."""
import argparse
import io
from itertools import permutations, product
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PAGES = 3


def search_inputs():
    # At equal token length the single-term score increases with frequency.
    for a, b, c in product((1, 2, 3), repeat=3):
        scores = [a]*5 + [b]*4 + [c]*6 + [1, 2, 3]
        for offset, limit in [(0,1), (0,5), (1,3), (4,2), (7,4), (11,7), (16,2), (17,2)]:
            yield dict(scores=scores, offset=offset, limit=limit)


def ranked(wiki, refs, scores, offset, limit):
    key = tuple(scores)
    if key not in refs:
        body = "\n".join(" ".join(["active"]*s + ["gap"]*(3-s)) for s in scores)
        refs[key] = wiki.request("create", kind="source", text=body, title="states")["ref"]
    args = dict(ref=refs[key], query="active", match="terms", format="grouped")
    if offset:
        args["cursor"] = wiki.search(**args, limit=offset)["next_cursor"]
    result = wiki.search(**args, limit=limit)["groups"][0]
    return [[h["line_range"][0] for h in result["hits"]], result["has_more"]]


def citation_inputs():
    # Two owners cite before the change, two after. Some edges have two spellings.
    for mode, order in product(("plain", "aliases", "respelled"), permutations(range(4))):
        edges = [dict(owner=i, target=0, stale=i<2) for i in order for _ in range(2 if mode == "aliases" else 1)]
        yield mode, order, edges


def citations(wiki, mode, order):
    def create(text, kind="page"):
        return wiki.request("create", kind=kind, text=text)["ref"]
    ref = create("header\nold evidence", "source")
    full = ref+"#L2"
    local = full.removeprefix("wiki://lab/")
    links = f"[[{full}]]" + (f" [[{local}]]" if mode == "aliases" else "")
    owners = []
    for i in range(4):
        if i == 2:
            wiki.request("edit", ref=ref, before="old", after="verified")
        owners.append(create(f"{i} {links}"))
    if mode == "respelled":
        for owner in owners:
            wiki.request("edit", ref=owner, before=full, after=local)
    root = create(" ".join(f"[[{owners[i]}]]" for i in order))
    result = wiki.read(root, linked_chars=5000, link_depth=2)
    assert not result["links_truncated"]
    observations = []
    for item in result["linked"]:
        if item["ref"] in owners:
            continue
        assert item["ref"] == full, item
        if item.get("reason") == "changed_citation":
            observations.append(["warning", [owners.index(item["via"]), 0]])
        else:
            assert item["text"] == "verified evidence", item
            observations.append(["text", [0]])
    return observations


def edit(ref, before, after, expected=None):
    return dict(ref=ref, before=before, after=after, expected=expected, checking=False)


def request(*edits, guards=(), key=None, dry=False):
    return dict(manifest=dict(guards=list(guards), edits=list(edits)), key=key, dry=dry)


def batch_inputs():
    # Every failure position, including two independent errors and changes after an earlier error.
    for versions in product((1, 2, None), repeat=PAGES):
        ops = [edit(i, i, i+10, v) for i, v in enumerate(versions)]
        good = [edit(i, i, i+10, 1) for i in range(PAGES)]
        yield [request(*ops, key=1, dry=True), request(*ops, key=1),
               request(*good, key=1), request(*good, key=1)]
    # Initial guards and guards on the second edit to the same page are distinct.
    for first, second, no_change in product((1, 2), (1, 2, None), (False, True)):
        body = 0 if no_change else 4
        yield [request(edit(0, 0, body), edit(0, body, 8, second), guards=[(0, first)])]
    # Cached receipts survive intervening writes and mismatched or dry retries.
    for i in range(PAGES):
        a = edit(i, i, 10, 1)
        b = edit(i, 10, 11, 2)
        yield [request(edit(i, 99, 10), key=0), request(a, key=0), request(b, key=2),
               request(a, key=0), request(a, key=0, dry=True), request(b, key=0), request(b, key=2)]
        for slot in range(4):
            ops = [edit(1, 1, 8), edit(0, 0, 7), edit(1, 8, 3, 2)]
            ops.insert(slot, edit(i, 99, 10))
            yield [request(*ops), request(a), request(a)]


def evidence_inputs():
    # Check the source before, between or after edits. It may itself be edited.
    for ref, slot, expected, snapshot in product(range(PAGES), range(3), (1,2), (1,2,None)):
        check = dict(ref=ref, before=99, after=100, expected=expected, checking=True)
        writes = [edit(0, 0, 10, 1), edit(1, 1, 11, 1)]
        writes.insert(slot, check)
        guards = () if snapshot is None else [(ref, snapshot)]
        plan = request(*writes, guards=guards, key=1)
        yield [request(check, key=1), {**plan, "dry": True}, plan, plan,
               request(check, key=1), request(check), {**plan, "dry": True}]


def recovery_inputs():
    # The oracle sees ordinary forward and inverse edits, independently of
    # the snapshot that Python emits. Intervene on every subset of pages.
    for order in permutations(range(PAGES)):
        for changed in product((False, True), repeat=PAGES):
            forward = [edit(i, i, i+10, 1) for i in order]
            inverse = [edit(i, i+10, i, 2) for i in order]
            later = [request(edit(i, i+10, i+20, 2)) for i in order if changed[i]]
            yield [request(*forward), *later, request(*inverse, dry=True),
                   request(*inverse), request(*inverse)]


def batches(wiki, trace, *, recovery=False):
    # Whole unique words prevent substring, empty-passage and ambiguity effects.
    def token(i):
        return f"⟦{i}⟧"
    refs = [wiki.request("create", text=token(i))["ref"] for i in range(PAGES)]
    plan = None
    for step, req in enumerate(trace):
        m = req["manifest"]
        ops = []
        for e in m["edits"]:
            op = dict(op="edit", ref=refs[e["ref"]], before=token(e["before"]), after=token(e["after"]))
            if e["checking"]:
                op = dict(op="check_revision", ref=refs[e["ref"]])
            if e["expected"] is not None:
                op["expected_revision"] = e["expected"]
            ops.append(op)
        try:
            if recovery and step == 0:
                result = wiki.batch(ops, return_undo=True)
                plan = result["undo"]
            elif recovery and step >= len(trace) - 3:
                result = wiki.batch(**plan, dry_run=req["dry"])
            else:
                result = wiki.batch(ops, expected_revision={refs[i]: v for i,v in m["guards"]},
                                    dry_run=req["dry"], idempotency_key=None if req["key"] is None else str(req["key"]))
        except ValueError as err:
            if "idempotency_key already used with different operations" not in str(err):
                raise
            status, items = "key_mismatch", []
        else:
            status = ("replayed" if result["replayed"] else "committed" if result["committed"]
                      else "preview" if result["ok"] else "aborted")
            items = [["ok" if r["ok"] else r["error"], r["revision"]] for r in result["items"]]
            assert result["ok"] == (status != "aborted")
            assert result["committed"] == (status in ("committed","replayed"))
            assert [r["ref"] for r in result["items"]] == [o["ref"] for o in ops]
        rows = wiki.read(refs=refs, structured=True)
        pages = [[row["revision"],int(row["text"][1:-1])] for row in rows]
        assert all(row["text"] == token(page[1]) for row, page in zip(rows, pages, strict=True))
        yield dict(status=status, items=items, pages=pages)


LINK = "[[INDEX.md|索引🌿]]"
BODY = "start\r\n海🍂\r\n" + LINK + "🌳\nend"


def window_inputs():
    for part, text in [("", BODY), ("#L2-L3", "\n".join(BODY.splitlines()[1:3]))]:
        left = text.index(LINK)
        for start in range(len(text)):
            for expected in (1, 2):
                for shares in [[0], [1] * len(text), [0, 1, 2, 0, 3, 8, 0, 100], [len(text)]]:
                    yield part, text, dict(revision=1, expected=expected, limit=len(text),
                                           origin=start, left=left, right=left + len(LINK), shares=shares)


def windows(wiki, ref, part, text, case):
    start = case["origin"]
    req = dict(ref=ref + part, expected_revision=case["expected"], char_offset=start, linked_chars=10)
    actual = []
    for share in case["shares"]:
        # Give the only character to a competing row to force a zero share.
        refs = [req] if share else [ref, req]
        row = wiki.read(refs=refs, total_chars=share or 1)[-1]
        if row.get("conflict"):
            assert not actual and "text" not in row and "linked" not in row and row["revision"] == 1
            return None
        length = len(row["text"])
        links = row["linked"]
        assert all(item["ref"] == "wiki://lab/INDEX.md" and item["text"] == "" for item in links)
        assert row["text"] == text[start:start + share]
        assert row.get("deferred", False) == (share == 0)
        actual.append([row["char_offset"], length, len(links)])
        start += length
        assert row["has_more"] == bool(row["next_cursor"]) == (start < len(text))
        if not row["has_more"]:
            break
        req = dict(ref=ref + part, cursor=row["next_cursor"])
    return actual


def budget_inputs():
    for sizes in product(range(4), repeat=3):
        for total in range(1, 11):
            yield sizes, total


def review_inputs():
    pairs = [(None,None), (None,1), (None,2), (1,None), (1,1), (1,2), (1,3), (2,None), (2,2), (2,3)]
    yield from product(pairs, repeat=2)


def changes(wiki, pairs):
    from integrations.gardener import review
    from unittest.mock import patch

    def stage(index, ref, goal):
        if goal is None:
            if ref is not None:
                wiki.delete(ref)
            return ref
        if ref is None:
            ref = wiki.request("create", text=f"{index} v1")["ref"]
        version = wiki.read(ref)["revision"]
        for v in range(version, goal):
            wiki.request("edit", ref=ref, before=f"v{v}", after=f"v{v+1}")
        assert wiki.read(ref)["revision"] == goal
        return ref

    wiki.request("create", text="unchanged")
    refs = [stage(i, None, old) for i, (old, _) in enumerate(pairs)]
    with patch.dict(os.environ, WIKI_NOTES_STORE=str(wiki.store), WIKI_NOTES_PROJECT="lab"), \
            patch("integrations.gardener.run_host"):
        assert review(wiki.store, ["fixture"]) == "review completed"
    refs = [stage(i, refs[i], now) for i, (_, now) in enumerate(pairs)]
    page = wiki.request("list", format="changes", limit=1)
    assert page["review_version"] is not None
    rows = {}
    while True:
        for item in page["items"]:
            assert item["ref"] in refs and item["ref"] not in rows
            rows[item["ref"]] = [item["change"], item["revision"]]
        if not page["has_more"]:
            break
        page = wiki.request("list", format="changes", limit=1, cursor=page["next_cursor"])
    return [rows.get(ref, ["same", None]) for ref in refs]


def compare(engine, suite):
    sys.path.insert(0, str(engine))
    from plugin import WikiNotes
    mismatches = dict(plain=0, aliases=0, respelled=0, batches=0)
    for (mode, order, _), expected in zip(citation_inputs(), suite["citations"], strict=True):
        with tempfile.TemporaryDirectory() as tmp:
            actual = citations(WikiNotes(Path(tmp), "lab"), mode, order)
            if sorted(actual) != sorted(expected):
                if not mismatches[mode]:
                    print(mode, order, "expected", expected, "got", actual, file=sys.stderr)
                mismatches[mode] += 1
    for trace, expected in zip(batch_inputs(), suite["batches"], strict=True):
        with tempfile.TemporaryDirectory() as tmp:
            actual = list(batches(WikiNotes(Path(tmp), "lab"), trace))
            if actual != expected:
                if not mismatches["batches"]:
                    print(trace, "expected", expected, "got", actual, file=sys.stderr)
                mismatches["batches"] += 1
    if "recovery" in suite:
        mismatches["searches"] = 0
        with tempfile.TemporaryDirectory() as tmp:
            wiki = WikiNotes(Path(tmp), "lab")
            refs = {}
            for case, expected in zip(search_inputs(), suite["searches"], strict=True):
                actual = ranked(wiki, refs, **case)
                if actual != expected:
                    if not mismatches["searches"]:
                        print(case, "expected", expected, "got", actual, file=sys.stderr)
                    mismatches["searches"] += 1
        mismatches["budgets"] = 0
        with tempfile.TemporaryDirectory() as tmp:
            wiki = WikiNotes(Path(tmp), "lab")
            refs = ["INDEX.md"] + [wiki.request("create", text="🌿" * n)["ref"] for n in range(1, 4)]
            for (sizes, total), expected in zip(budget_inputs(), suite["budgets"], strict=True):
                rows = wiki.read(refs=[refs[n] for n in sizes], total_chars=total)
                actual = [len(row["text"]) for row in rows]
                if actual != expected:
                    if not mismatches["budgets"]:
                        print(sizes, total, "expected", expected, "got", actual, file=sys.stderr)
                    mismatches["budgets"] += 1
        mismatches["windows"] = 0
        with tempfile.TemporaryDirectory() as tmp:
            wiki = WikiNotes(Path(tmp), "lab")
            ref = wiki.request("create", text=BODY)["ref"]
            for args, expected in zip(window_inputs(), suite["windows"], strict=True):
                actual = windows(wiki, ref, *args)
                if actual != expected:
                    if not mismatches["windows"]:
                        print(args, "expected", expected, "got", actual, file=sys.stderr)
                    mismatches["windows"] += 1
        mismatches["reviews"] = 0
        for pairs, expected in zip(review_inputs(), suite["reviews"], strict=True):
            with tempfile.TemporaryDirectory() as tmp:
                actual = changes(WikiNotes(Path(tmp), "lab"), pairs)
                if actual != expected:
                    if not mismatches["reviews"]:
                        print(pairs, "expected", expected, "got", actual, file=sys.stderr)
                    mismatches["reviews"] += 1
        mismatches["evidence"] = 0
        for trace, expected in zip(evidence_inputs(), suite["evidence"], strict=True):
            with tempfile.TemporaryDirectory() as tmp:
                actual = list(batches(WikiNotes(Path(tmp), "lab"), trace))
                if actual != expected:
                    if not mismatches["evidence"]:
                        print(trace, "expected", expected, "got", actual, file=sys.stderr)
                    mismatches["evidence"] += 1
        mismatches["recovery"] = 0
        for trace, expected in zip(recovery_inputs(), suite["recovery"], strict=True):
            with tempfile.TemporaryDirectory() as tmp:
                actual = list(batches(WikiNotes(Path(tmp), "lab"), trace, recovery=True))
                if actual != expected:
                    if not mismatches["recovery"]:
                        print(trace, "expected", expected, "got", actual, file=sys.stderr)
                    mismatches["recovery"] += 1
    return mismatches


def main(history):
    subprocess.run(["lake", "build"], cwd=HERE, check=True)
    inputs = dict(citations=[v[2] for v in citation_inputs()], batches=list(batch_inputs()),
                  budgets=list(budget_inputs()), reviews=list(review_inputs()),
                  windows=[v[2] for v in window_inputs()], searches=list(search_inputs()), pageCount=PAGES)
    binary = HERE / ".lake/build/bin" / ("oracle.exe" if os.name == "nt" else "oracle")
    reference = subprocess.check_output([binary], text=True, input=json.dumps(inputs)+"\n")
    print("Citations", len(inputs["citations"]), "traces",len(inputs["batches"]),
          "batch calls",sum(map(len,inputs["batches"])), flush=True)
    extra = dict(citations=[], batches=list(recovery_inputs()), budgets=[], reviews=[], windows=[], searches=[], pageCount=PAGES)
    recovery = subprocess.check_output([binary], text=True, input=json.dumps(extra)+"\n")
    checks = {**extra, "batches": list(evidence_inputs())}
    evidence = subprocess.check_output([binary], text=True, input=json.dumps(checks)+"\n")
    current = json.dumps({**json.loads(reference), "recovery": json.loads(recovery)["batches"],
                          "evidence": json.loads(evidence)["batches"]})
    print("Evidence traces", len(checks["batches"]), "batch calls", sum(map(len, checks["batches"])), flush=True)
    print("Recovery traces", len(extra["batches"]), "batch calls", sum(map(len, extra["batches"])), flush=True)
    expected = {"current": dict(plain=0,aliases=0,respelled=0,batches=0,recovery=0,budgets=0,reviews=0,windows=0,searches=0,evidence=0)}
    print("Ranked search cases", len(inputs["searches"]), flush=True)
    print("Review cases", len(inputs["reviews"]), flush=True)
    print("Read window cases", len(inputs["windows"]), flush=True)
    print("Budget cases", len(inputs["budgets"]), flush=True)
    if history:
        expected["v0.3.9"] = dict(plain=24,aliases=24,respelled=24,batches=0)
        expected["v0.4.0"] = dict(plain=0,aliases=24,respelled=24,batches=0)
    for version, wanted in expected.items():
        with tempfile.TemporaryDirectory() as scratch:
            engine = ROOT
            if version != "current":
                engine = Path(scratch)
                archive = subprocess.check_output(["git","archive",version,"plugin"], cwd=ROOT)
                with tarfile.open(fileobj=io.BytesIO(archive)) as src:
                    src.extractall(engine,filter="data")
            result = subprocess.check_output([sys.executable,"-IB",__file__,"--engine",engine],
                                             input=current if version == "current" else reference, text=True)
            print(version, "mismatches", result.strip(), flush=True)
            if json.loads(result) != wanted:
                raise SystemExit(f"{version} diverged from the expected counts")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--history",action="store_true")
    parser.add_argument("--engine",type=Path,help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.engine:
        print(json.dumps(compare(args.engine, json.load(sys.stdin))))
    else:
        main(args.history)
