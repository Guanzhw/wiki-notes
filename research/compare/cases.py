"""Frozen handovers, disjoint LongMemEval selection and the upstream SQL task."""
import hashlib
import json
import os
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path

from research.go.longmem import SHA256, correct, digest, draw, group

BASE = Path(os.environ.get("SIX_ROOT", "/tmp/six-way"))
DB = BASE / "clbench" / "data" / "database_exploration"
LME = Path(os.environ.get("SIX_LME", BASE / "longmemeval_s_cleaned.json"))
PIN = {"products.db": "edf8ee80ff125de0bfd6c37a1d185efa9e3037ce28eb1bd1d32ae0829bd264a6",
       "questions.json": "f98e515c14b74f4d30c29401fb79cca9ceeb15fe9ee2432b10265a4a649d1771"}
ARMS = ("none", "raw", "cookbook", "mem0", "r07", "notes", "index")


def verify(path, pin):
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != pin:
            raise ValueError(f"Unexpected input {path.name}")


@dataclass(frozen=True)
class Doc:
    key: str
    title: str
    body: str

    @property
    def text(self):
        return f"{self.key} {self.title}\n{self.body}"


@dataclass(frozen=True)
class Question:
    key: str
    kind: str
    ask: str
    gold: str
    evidence: tuple[tuple[str, str], ...]
    original: dict | None = None

    def grade(self, answer, cites, received):
        def clean(x):
            return " ".join(x.strip(" \t\n.\"*").casefold().split())

        supported = bool(self.evidence)
        right = (correct(self.original, answer) if self.original is not None else
                 clean(self.gold) == clean(answer))
        keys = sorted({k for k, _ in self.evidence})
        shown = [k for k, line in self.evidence if any(line in text for text in received)]
        coverage = len(shown) == len(self.evidence)
        return dict(correct=right, required=keys, required_lines=len(self.evidence),
                    shown=shown, cited=sorted(set(cites)), exact_cites=(sorted(set(cites)) == keys),
                    covered=coverage if supported else None,
                    grounded=(coverage and right) if supported else None,
                    cited_right=(right and sorted(set(cites)) == keys) if supported else None,
                    answer_hash=digest(answer))


# Four independent copies of a project transition, with deliberately different values and mirrored
# exceptions. The effective route must be resolved for the requested class at the requested time.
PROFILES = (
    ("fjord", "Cedar", "Vega", "Vale", "Basil", "fern-482", "elm-739", "ink-314", "key-163", "jet-932",
     "brook-71", "amber-08", "oz-436", "leaf-10", "QA-317", "RP-402", "eu", "ap", "east"),
    ("orchid", "Panther", "Maple", "Tango", "Fable", "ink-314", "elm-518", "fern-482", "key-752", "jet-230",
     "brook-17", "amber-45", "oz-033", "leaf-67", "QA-877", "RP-214", "ap", "eu", "north"),
    ("atlas", "Iris", "Basin", "Quartz", "Delta", "elm-739", "ink-503", "jet-932", "key-034", "fern-214",
     "brook-59", "amber-57", "oz-185", "leaf-95", "QA-501", "RP-990", "us", "sa", "south"),
    ("opal", "Luna", "Dove", "Pinto", "Kite", "jet-230", "fern-813", "elm-518", "key-945", "ink-671",
     "brook-24", "amber-18", "oz-634", "leaf-31", "QA-130", "RP-687", "sa", "us", "west"),
)


def handover(i):
    (name, live, test, archive, replacement, old, new, special, gate, next_gate,
     trial, batch, override, draft, sign, final, region, other, lane) = PROFILES[i]
    # Each original is a short full user statement. A user can report a suggestion without adopting it.
    facts = [
        ("Release mapping", f"The on-call queue for production deploys is {live}. Staging goes to {test}. Archive verification goes to {archive}."),
        ("Named queues", f"Use route {old} for {live}, {trial} for {test}, and {special} for {archive}. All routes apply everywhere unless explicitly excepted."),
        ("Merge rules", f"Production needs gate {gate}. The staging gate is {batch}. Pipeline receipts for the {lane} lane go into folder {sign}."),
        ("Draft policy", f"An engineer suggested using {draft} for every production route. That proposal remains under review. Do not activate it."),
        ("Review notes", f"The runbook for archive verification requires checklist {override}. Production is not covered by that checklist. No routing decisions were made at review."),
        ("Dispatch correction", f"Our deployment desk corrected the {live} route to {new} globally. The new mapping is effective immediately. Other named queues keep their routes."),
        ("Regional decision", f"Only production in region {region} must use {special} regardless of queue. Staging and the other regions have no special override."),
        ("CI feedback", f"The {lane} production lane now requires {next_gate} in place of its normal gate. This does not affect any other lane or staging."),
        ("Routing rehearsal", f"A rehearsal simulated {draft} for production in {other}. The trial did not change any live policy. Our export format for rehearsals is {sign}."),
        ("Operational note", f"Staging logging moves to {final} tomorrow. The staging gate and dispatch route remain as configured."),
        ("Ownership change", f"All ordinary production deploys have moved to the {replacement} queue. Regional overrides still apply. {live} now handles only shadow deployments."),
        ("Queue update", f"For {replacement} use dispatch route {override}. The shadow queue retains its existing route. Archive verification is unaffected."),
        ("Final feedback", f"Release owner here. Retire the regional production exception in {region} now and use normal production routing there as well. No changes to the lane-specific gates."),
        ("Template cleanup", f"Put all {lane} pipeline receipts in {final} instead of {sign}. Keep rehearsal exports on the original format."),
        ("Design discussion", f"We discussed forcing {draft} for shadow deployments too. This suggestion was rejected. No decision was taken about future audit retention."),
    ]
    docs = [Doc(f"S{j:02d}", title, "user: " + body) for j, (title, body) in enumerate(facts, 1)]
    items = [
        ("lookup", "Which gate is required for production by default?", gate, [3]),
        ("combine", "Which dispatch route should the new operator use for staging?", trial, [1, 2]),
        ("proposal", "Which dispatch route is actually in force for ordinary production?", old, [1, 2]),
        ("abstention", "What is the approved backup queue for staging outages?", "UNKNOWN", []),
        ("update", f"What is the current production route in {other}?", new, [1, 6, 7]),
        ("exception", f"Which route applies to a production deploy in {region}?", special, [7]),
        ("feedback", f"Which gate must the next operator run for a {lane} production build?", next_gate, [8]),
        ("scope", f"Which gate must staging run on the {lane} lane?", batch, [3, 8]),
        ("revoke", f"Which dispatch route should the next shift use for production in {region} now?", override, [11, 12, 13]),
        ("combine", "Which route is still in effect for shadow deployments?", new, [6, 11]),
        ("update", f"Which folder receives {lane} pipeline receipts now?", final, [14]),
        ("abstention", "What is the approved audit retention period, in days?", "UNKNOWN", []),
    ]
    questions = [Question(f"{name}-{j:02d}", kind, f"Project {name}. {ask} Give just the single value.",
                          answer, tuple((docs[k-1].key, docs[k-1].body) for k in keys))
                 for j, (kind, ask, answer, keys) in enumerate(items, 1)]
    return [(docs[j*5:j*5+5], questions[j*4:j*4+4]) for j in range(3)]


def select_lme():
    verify(LME, SHA256)
    pool = sorted(json.loads(LME.read_bytes()), key=lambda r: digest("wiki-notes:"+r["question_id"]))
    used = set()
    for _ in range(4):
        draw(pool, used)
    past = used.copy()
    rows = draw(pool, used)
    assert len(used) == 100 and all(r["question_id"].removesuffix("_abs") not in past for r in rows)
    assert sum(len(r["haystack_sessions"]) for r in rows) == 944
    return [rows[i + j*4] for i in range(4) for j in range(5)]


def long_case(row):
    docs, needed = [], []
    for i, (date, turns) in enumerate(zip(row["haystack_dates"], row["haystack_sessions"], strict=True), 1):
        key, lines = f"S{i:02d}", []
        for j, turn in enumerate(turns, 1):
            body = " ".join(turn["content"].split())
            line = f"{key}/T{j:02d} {turn['role']}: {body}"
            lines.append(line)
            if group(row) != "abstention" and turn["role"] == "user" and turn.get("has_answer"):
                needed.append((key, line))
        docs.append(Doc(key, date, "\n".join(lines)))
    assert bool(needed) == (group(row) != "abstention")
    return docs, [Question(digest(row["question_id"])[:12], group(row),
                           row["question_date"]+"\n"+row["question"], "", tuple(needed), row)]


def upstream():
    sys.path.insert(0, str(BASE / "clbench"))
    from src.tasks.database_exploration.task import DatabaseExploration
    from src.interface import Response
    from src.tasks.database_exploration.task import DatabaseAction
    for file, pin in PIN.items():
        verify(DB / file, pin)
    return DatabaseExploration, Response, DatabaseAction


class Database:
    """Use the pinned public task for all interaction, formatting, feedback and reward."""
    def __init__(self, upstream_types):
        task, self.response, self.action = upstream_types
        self.task = task(db_path=str(DB / "products.db"), questions_path=str(DB / "questions.json"))
        self.task.build_canonical_run_state()
        self.task._conn.close()
        self.task._conn = sqlite3.connect((DB / "products.db").as_uri()+"?mode=ro&immutable=1", uri=True)
        self.task._conn.execute("PRAGMA query_only=ON")
        assert len(self.task.instances) == 30

    def step(self, action, content, timeout=False):
        return self.task.step(self.response(self.action(action=action, content=content),
                                            metadata={"latency_timeout": timeout}))

    def close(self):
        self.task._conn.close()
