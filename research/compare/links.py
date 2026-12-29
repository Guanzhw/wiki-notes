"""Trace only those source links that the original solver saw. Never issue a generation."""

from contextlib import nullcontext
import re
from unittest.mock import patch

from . import replay
from .audit import data
from .cases import PROFILES, handover, long_case, select_lme
from .index_cap import ReplayLimit
from .meter import RUN, save

LINK = re.compile(r"\[\[(S\d{2,})(?:\|[^\]\n]*)?\]\]")
ID = re.compile(r"\bS\d{2,}\b")


def trace(evidence, texts, requests):
    linked = set(LINK.findall(texts[0])) & {k for k, _ in evidence}
    other = set(ID.findall(LINK.sub(" ", texts[0])))
    seen = {j for j, (_, line) in enumerate(evidence) if line in texts[0]}
    read, exclusive, added = set(), set(), set()
    for response, targets in zip(texts[1:], requests[1:], strict=True):
        hit = linked.intersection(targets)
        direct = hit - other
        read.update(hit)
        exclusive.update(direct)
        for j, (source, line) in enumerate(evidence):
            if j not in seen and line in response:
                if source in direct:
                    added.add(source)
                seen.add(j)
        other.update(ID.findall(response))
    return dict(
        linked=len(linked),
        requested=len(read),
        only_in_links=len(exclusive),
        new_evidence=len(added),
    )


class Linked(replay.ObservedView):
    def path(self, item):
        row = super().path(item)
        if row:
            row.update(trace(item.evidence, self.texts, self.requests))
        return row


def main():
    assert RUN.name in ("main", "index-cap")
    diagnostic = RUN.name == "index-cap"
    projects = {}
    if not diagnostic:
        projects.update({f"h{i + 1}": handover(i) for i in range(len(PROFILES))})
    projects.update({f"l{i:02d}": [long_case(r)] for i, r in enumerate(select_lme(), 1)})
    records = {r["key"]: r for r in data()}
    above = patch.object(replay, "Playback", ReplayLimit) if diagnostic else nullcontext()
    with patch.object(replay, "ObservedView", Linked), above:
        for project, groups in projects.items():
            for arm in ("index",) if diagnostic else ("notes", "index"):
                proof = replay.rebuild_and_check(project, arm, records, groups)
                assert not any(
                    proof[k]
                    for k in (
                        "solve_mismatch",
                        "write_mismatch",
                        "different_outputs",
                        "different_tools",
                        "changed_grade",
                    )
                )
                assert proof["questions"] == (24 if project.startswith("h") else 1)
                save(RUN / "links" / f"{project}-{arm}.json", proof)
                print("links", project, arm, flush=True)


if __name__ == "__main__":
    main()
