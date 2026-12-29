"""Rebuild the stores and the exact prompts from saved replies. This path cannot generate."""

import argparse
import contextlib
import re
import tempfile
from pathlib import Path
import random
from unittest.mock import patch

from .answer import solve
from .audit import answer_value, data
from .cases import ARMS, BASE, Database, Doc, PROFILES, handover, long_case, select_lme, upstream
from .meter import Meter, RUN, load, save
from .stores import Store, View


class ObservedView(View):
    """Reconstruct discovery from the exact returned strings. Keep no text or terms in the report."""

    def __init__(self, *args):
        super().__init__(*args)
        self.requests = []

    def invoke(self, action, arg="", *args, **kw):
        requested = []
        if action == "READ":
            for token in arg.split(",")[:4]:
                source = token.strip().strip("[]").split("|")[0].split("#", 1)[0]
                if source in self.exposed:
                    requested.append(source)
        self.requests.append(requested)
        return super().invoke(action, arg, *args, **kw)

    def path(self, item):
        needed = {k for k, _ in item.evidence}
        if not needed:
            return {}
        first, seen, requested = {}, set(), set()
        all_ids = full = None
        for action, text, targets in zip(self.calls, self.texts, self.requests, strict=True):
            requested.update(set(targets) & needed)
            for source in set(re.findall(r"\bS\d{2,}\b", text)) & needed:
                first.setdefault(source, action["action"])
            if not all_ids and set(first) == needed:
                all_ids = action["action"]
            seen.update(j for j, (_, line) in enumerate(item.evidence) if line in text)
            if not full and len(seen) == len(item.evidence):
                full = action["action"]
        return dict(
            ids_complete=all_ids,
            originals_complete=full,
            requested_from_open=any(first[k] == "OPEN" for k in requested),
            requested_from_search=any(first[k] == "SEARCH" for k in requested),
        )


class Playback(Meter):
    def __init__(self, key, report, stage):
        super().__init__(key)
        self.report, self.stage = report, stage

    def send(self, *args, **kwargs):
        raise FileNotFoundError("Missing recorded turn of " + self.key)

    def call(self, messages, limit=1200):
        self.report[self.stage + "_prompts"] += 1
        try:
            return super().call(messages, limit)
        except RuntimeError as err:
            if not str(err).startswith("Prompt changed since checkpoint"):
                raise
            # Preserve the actual response. Report any difference instead of generating another.
            ident = self.key + f"-{len(self.receipts):03d}"
            self.report[self.stage + "_mismatch"].append(ident)
            value = load(RUN / "private" / (ident + ".json"))
            self.receipts.append(value["receipt"])
            return value["content"] if value["receipt"]["finish"] == "stop" else ""


def rebuild_and_check(project, arm, records, groups, types=None, *, sql_returns=None):
    report = {
        "project": project,
        "arm": arm,
        "solve_prompts": 0,
        "write_prompts": 0,
        "solve_mismatch": [],
        "write_mismatch": [],
        "different_outputs": [],
        "different_tools": [],
        "changed_grade": [],
        "questions": 0,
        "tool_returns": 0,
        "evidence": [],
    }
    database = Database(types) if types else None
    with tempfile.TemporaryDirectory(dir=BASE) as t:
        for b, (docs, items) in enumerate(groups, 1):
            prefix = f"{project}-{arm}-b{b}"
            if types and b == 1 and arm != "none":
                continue
            receipt = records[prefix]
            store = Store(arm, Path(t))
            try:
                if docs and arm != "none":
                    store.archive(docs)
                    generated = []
                    if arm in ("mem0", "cookbook"):
                        for d in docs:
                            m = Playback(prefix + "-" + d.key, report, "write")
                            fn = store.db.add if arm == "mem0" else store.db.update
                            generated.append(fn(d, m))
                    if arm in ("cookbook", "index"):
                        m = Playback(prefix + "-organize", report, "write")
                        generated.append(store.organize(docs, m))
                    if generated != [e["result"] for e in receipt["events"] if e["label"] != "archive"]:
                        report["different_outputs"].append(prefix)
                for item in items:
                    caps = [12000]
                    if project.startswith("h") and arm != "none":
                        caps.append(2000)
                        random.Random(prefix + "-" + item.key + "-0").shuffle(caps)
                    for cap in caps:
                        key = prefix + f"-{item if types else item.key}-{cap}"
                        expected = records[key]
                        m = Playback(key, report, "solve")
                        if types:
                            database.task._current_question_idx = item - 1
                            database.task._queries_this_question = 0
                            database.task._awaiting_action = True
                            context = contextlib.nullcontext()
                            if sql_returns is not None:
                                # _execute_sql runs after incrementing the task's 1-based counter.
                                def recorded(_sql):
                                    j = database.task._queries_this_question - 1
                                    return sql_returns[key][j].split("\n\n", 1)[1]

                                context = patch.object(database.task, "_execute_sql", recorded)
                            with context:
                                row, _ = solve(store, key, cap, database=database, meter=m)
                            if row["observations"] != expected["observations"]:
                                report.setdefault("observation_mismatch", []).append(key)
                        else:
                            view = ObservedView(store, cap)
                            with patch("research.compare.answer.View", return_value=view):
                                row, _ = solve(store, key, cap, item=item, meter=m)
                        report["questions"] += 1
                        report["tool_returns"] += len(expected["memory"])
                        if [c["result"] for c in row["memory"]] != [c["result"] for c in expected["memory"]]:
                            report["different_tools"].append(key)
                        fields = (
                            "correct",
                            "failure",
                            "covered",
                            "shown",
                            "grounded",
                            "cited_right",
                            "required_lines",
                            "regret",
                            "queries",
                            "answer_hash",
                            "reward",
                        )
                        if any(row.get(k) != expected.get(k) for k in fields):
                            report["changed_grade"].append(key)
                        if not types:
                            match = key not in report["different_tools"]
                            path = view.path(item) if match else {}
                            if path:
                                assert bool(path["originals_complete"]) == expected["covered"]
                            value = answer_value(expected).strip(' \t\n."*').casefold()
                            report["evidence"].append(
                                dict(key=key, same_returns=match, unknown=value == "unknown", **path)
                            )
            finally:
                store.close()
    if database:
        database.close()
    return report


def sql_groups():
    for b in range(1, 7):
        docs = (
            [Doc(**load(RUN / "donors" / f"{i}.json")) for i in range(5 * b - 9, 5 * b - 4)] if b > 1 else []
        )
        yield docs, list(range(5 * b - 4, 5 * b + 1))


def replay_sql_requests(root, rows, results):
    """Second, offline check of each store, each tool view and each request's original digest."""
    from . import meter

    raised = root.name == "sensitivity"
    history = BASE / "main" if raised else root
    records = {r["key"]: r for r in rows if r["project"] == "sql"}
    assert set(results) == {k for k, r in records.items() if r["type"] == "answer"}

    class OriginalLimits(Playback):
        def call(self, messages, limit=1200):
            writing = self.stage == "write"
            source = history if writing else root
            with patch.object(meter, "RUN", source), patch(__name__ + ".RUN", source):
                return super().call(messages, 4096 if raised and not writing else limit)

    types = upstream()
    verified = []
    with patch(__name__ + ".RUN", history), patch(__name__ + ".Playback", OriginalLimits):
        groups = list(sql_groups())
        for arm in ARMS:
            s = rebuild_and_check("sql", arm, records, groups, types, sql_returns=results)
            assert s["questions"] == (30 if arm == "none" else 25)
            verified.append(s)
    return verified


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("tracks", nargs="+", choices=("sql", "hand", "long"))
    args = parser.parse_args()
    types = upstream() if "sql" in args.tracks else None
    records = {r["key"]: r for r in data()}
    projects = {}
    if "hand" in args.tracks:
        projects.update({f"h{i + 1}": handover(i) for i in range(len(PROFILES))})
    if "sql" in args.tracks and (RUN / "donors" / "30.json").is_file():
        projects["sql"] = list(sql_groups())
    if "long" in args.tracks:
        projects.update({f"l{i:02d}": [long_case(r)] for i, r in enumerate(select_lme(), 1)})
    for project, groups in projects.items():
        for arm in ARMS:
            expected = sum(
                1
                for r in records.values()
                if r["project"] == project and r["arm"] == arm and r["type"] == "answer"
            )
            final = RUN / "replay" / f"{project}-{arm}.json"
            if final.is_file() and "evidence" in load(final):
                continue
            n = {"s": 30 if arm == "none" else 25, "l": 1, "h": 12 if arm == "none" else 24}[project[0]]
            if expected != n:
                continue
            stats = rebuild_and_check(project, arm, records, groups, types if project == "sql" else None)
            assert stats["questions"] == n
            save(final, stats)
            print(
                "replay", project, arm, *(len(x) for x in stats.values() if isinstance(x, list)), flush=True
            )


if __name__ == "__main__":
    main()
