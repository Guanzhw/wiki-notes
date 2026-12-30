"""Explain replay differences without generating, changing scores or replacing a first pass."""

from datetime import datetime, timezone
from functools import partial
from pathlib import Path
import re
import tempfile
from unittest.mock import patch

from . import check_prompts, meter, replay, sensitivity
from .cases import BASE, upstream
from .meter import load, obj, save
from .stores import Store


def replay_day(checkpoint):
    """The completion file's UTC date is a candidate only. Check the entire request against the receipt."""
    return datetime.fromtimestamp(checkpoint.stat().st_mtime, timezone.utc).date().isoformat()


def mem0_dates(history, affected):
    from mem0.memory import main as native

    if not affected:
        return []
    verified = []
    stats = dict(write_prompts=0, write_mismatch=[])
    with (
        tempfile.TemporaryDirectory(dir=BASE) as directory,
        patch.object(meter, "RUN", history),
        patch.object(replay, "RUN", history),
    ):
        for b, (docs, _) in enumerate(replay.sql_groups(), 1):
            if b == 1:
                continue
            store = Store("mem0", Path(directory))
            key = "sql-mem0-b" + str(b)
            try:
                store.archive(docs)
                expected = load(history / "records" / (key + "-write.json"))
                for doc, event in zip(docs, expected["events"][1:], strict=True):
                    assert doc.key == event["label"]
                    ident = key + "-" + doc.key
                    turn = ident + "-000"
                    source = history / "private" / (turn + ".json")
                    day = replay_day(source)
                    # Use Mem0's own date parameter. Never edit the document, response or checkpoint.
                    dated = partial(native.generate_additive_extraction_prompt, current_date=day)
                    playback = replay.Playback(ident, stats, "write")
                    with patch.object(native, "generate_additive_extraction_prompt", dated):
                        actual = store.db.add(doc, playback)
                    assert actual == event["result"]
                    assert playback.receipts == event["receipts"]
                    if turn in affected and turn not in stats["write_mismatch"]:
                        verified.append(dict(key=turn, day=day))
            finally:
                store.close()
    assert stats["write_prompts"] == 25
    return verified


def query_steps(root, record):
    steps = []
    for pos, call in enumerate(record["receipts"]):
        if len(steps) == len(record["observations"]):
            break
        response = load(root / "private" / (call["key"] + ".json"))
        assert response["receipt"] == call
        msg = obj(response["content"])
        if str(msg.get("action", "")).upper() == "QUERY":
            steps.append((pos, msg["content"]))
    assert len(steps) == len(record["observations"])
    return steps


def variation_kind(event, query):
    if event["live_timeout"] != event["replay_timeout"]:
        return "timeout"
    if re.search(r"\border\s+by\s+random\s*\(\s*\)", query, re.I):
        return "random_order"
    return "other"


def one_timeout_check(root, history, record, initial):
    """One unscored execution of the original actions under the same official query timeout."""
    path = root / "timeout-check" / (record["key"] + ".json")
    if not path.exists():

        class OriginalLimit(replay.Playback):
            def call(self, messages, limit=1200):
                return super().call(messages, limit if root == history else 4096)

        with (
            patch.object(replay, "RUN", root),
            patch.object(meter, "RUN", root),
            patch.object(check_prompts, "RUN", root),
            patch.object(check_prompts, "Playback", OriginalLimit),
            patch.object(sensitivity, "PARENT", history),
        ):
            check = check_prompts.inspect_one(record, initial, upstream())
            save(path, check)
    value = load(path)
    assert value["initial"] == initial and value["key"] == record["key"]
    return value


def compare(manifest):
    result = {}
    checked_days = {}
    for name, trial in manifest["runs"].items():
        if "request_replay" not in trial:
            continue
        print("secondary check", name, flush=True)
        root = BASE / name
        history = BASE / "main" if name == "sensitivity" else root
        reports = trial["request_replay"]
        writes = [k for arm in reports for k in arm["write_mismatch"] if "-mem0-" in k]
        cache = history, tuple(writes)
        if cache not in checked_days:
            checked_days[cache] = mem0_dates(history, writes)
        cases = sorted({x["key"] for x in trial["variation"]})
        differences = []
        rechecked = []
        for key in cases:
            row = load(root / "records" / (key + ".json"))
            steps = query_steps(root, row)
            for changed in (r for r in trial["variation"] if r["key"] == key):
                pos, query = steps[changed["query"] - 1]
                differences.append(
                    dict(key=key, query=changed["query"], call_index=pos, kind=variation_kind(changed, query))
                )
            sequence = [r["kind"] for r in differences if r["key"] == key]
            pending = [k for group in reports for k in group["solve_mismatch"] if k.rsplit("-", 1)[0] == key]
            if pending and set(sequence) == {"timeout"}:
                rechecked.append(one_timeout_check(root, history, row, pending))
        result[name] = dict(date_verified=checked_days[cache], differences=differences, retry=rechecked)
    return result


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("audit", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    save(args.output, compare(load(args.audit)))
