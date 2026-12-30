"""Synchronized, independent processes exercise whole-batch visibility on a real local disk."""

from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import json
import multiprocessing
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from plugin import WikiNotes
from plugin.store import Project


def initialize(barrier):
    global ready
    ready = barrier


def run_together(root, slot, op, args):
    wiki = WikiNotes(root, "shared")
    ready.wait(timeout=45)
    return os.getpid(), slot, wiki.request(op, **args)


def run():
    processes, rounds = 8, 32
    context = multiprocessing.get_context("spawn")
    barrier = context.Barrier(processes)
    with (
        TemporaryDirectory() as temp,
        ProcessPoolExecutor(
            max_workers=processes, mp_context=context, initializer=initialize, initargs=(barrier,)
        ) as pool,
    ):
        root = Path(temp)
        wiki = WikiNotes(root, "shared")

        def together(tasks):
            assert len(tasks) == processes
            calls = [pool.submit(run_together, root, i, op, args) for i, (op, args) in enumerate(tasks)]
            results = [f.result(timeout=90) for f in calls]
            assert len({pid for pid, _, _ in results}) == processes
            return [value for _, _, value in results]

        # One creation for each key, even when all processes arrive at once.
        created = []
        for k in range(rounds):
            request = dict(
                idempotency_key=f"test-{k}",
                validate_links=True,
                operations=[
                    dict(op="create", title=f"ref {k}", text=f"sheet {k}", alias="input"),
                    dict(op="create", text="see [[{{ref:input}}]]"),
                ],
            )
            replies = together([("batch", request)] * processes)
            assert all(r["ok"] and r["committed"] for r in replies)
            assert sum(not r["replayed"] for r in replies) == 1
            assert all(r["items"] == replies[0]["items"] for r in replies)
            a, b = [r["ref"] for r in replies[0]["items"]]
            assert wiki.read(b)["text"] == f"see [[{a}]]"
            created.extend((a, b))
        assert len(set(created)) == 2 * rounds
        assert set(wiki.request("search", kind="page", format="refs")) == set(created)

        # Every writer changes a distinct passage. A stale writer would succeed
        # without the version guard, even after another writer has committed.
        def label(i, v):
            return f"writer {i} = {v:05d}"

        versions = [0] * processes

        def body():
            return "# Decisions\n" + "\n".join(label(i, n) for i, n in enumerate(versions))

        refs = [wiki.request("create", text=body())["ref"] for _ in range(8)]
        for v in range(1, rounds + 1):
            batch = [
                (
                    "batch",
                    dict(
                        expected_revision=dict.fromkeys(refs, v),
                        operations=[
                            dict(
                                op="edit",
                                ref=r,
                                section="Decisions",
                                before=label(i, n),
                                after=label(i, n + 1),
                            )
                            for r in refs
                        ],
                    ),
                )
                for i, n in enumerate(versions)
            ]
            answers = together(batch)
            (winner,) = [i for i, r in enumerate(answers) if r["committed"]]
            versions[winner] += 1
            for i, result in enumerate(answers):
                assert result["ok"] == (i == winner)
                for row in result["items"]:
                    assert row["revision"] == v + 1
                    if i != winner:
                        assert (
                            row["conflict"] and row["error"] == "revision" and row["expected_revision"] == v
                        )
            assert all(r["text"] == body() and r["revision"] == v + 1 for r in wiki.read(refs=refs))

        # New pages have an epoch equal to their revision. Keep the clock
        # independent of scheduling, so either serialized order is legitimate.
        def epoch(v):
            return f"revision {v:05d}"

        reads = [wiki.request("create", text=epoch(1))["ref"] for _ in range(8)]
        peer = WikiNotes(root, "peer").request("create", text="other")["ref"]
        modes = ("read", "search", "checked", "reverse", "forward", "search", "read")
        snapshots = Counter()
        for v in range(1, rounds + 1):
            requests = [
                (
                    "batch",
                    dict(
                        operations=[
                            dict(op="edit", ref=r, before=epoch(v), after=epoch(v + 1), expected_revision=v)
                            for r in reads
                        ]
                    ),
                )
            ]
            roles = modes[v % len(modes) :] + modes[: v % len(modes)]
            for i, mode in enumerate(roles):
                if mode == "search":
                    requests.append(
                        ("search", dict(query="revision", refs=reads, format="passages", limit=8))
                    )
                else:
                    args = dict(refs=reads, total_chars=len(epoch(v)) * 8, format="report")
                    if mode == "checked":
                        args.update(expected_revision=v)
                    if mode in ("reverse", "forward"):
                        args.update(
                            refs=[peer, *reads] if mode == "reverse" else [*reads, peer],
                            session=f"s{i}",
                            total_chars=200,
                        )
                    requests.append(("read", args))
            committed, *results = together(requests)
            assert committed["committed"] and committed["ok"]
            for mode, result in zip(roles, results, strict=True):
                if mode == "search":
                    items = result["groups"][0]["hits"]
                    assert not result["has_more"]
                    assert [h["match_ref"] for h in items] == [r + "#L1" for r in reads]
                    values = [r["snippet"] for r in items]
                else:
                    items = result["items"]
                    if mode in ("reverse", "forward"):
                        neighbor = items.pop(0 if mode == "reverse" else -1)
                        assert neighbor["ref"] == peer and neighbor["text"] == "other"
                    assert [r["ref"] for r in items] == reads
                    values = [r.get("text") for r in items]
                (revision,) = {r["revision"] for r in items}
                assert revision in (v, v + 1)
                if mode == "checked" and revision != v:
                    assert all(r["conflict"] and r["reason"] == "revision" for r in items)
                    assert values == [None] * 8
                else:
                    assert values == [epoch(revision)] * 8
                snapshots[mode] += 1

        p = Project(root, "shared")
        with p.transaction() as db:
            assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            files = {r[0] for r in db.execute("SELECT file FROM objects WHERE file!=''")}
        assert files == {x.relative_to(p.root).as_posix() for x in (p.root / "pages").iterdir()}
        assert len(files) == 2 * rounds + 16
        return dict(
            processes=processes,
            rounds=rounds,
            created=len(created),
            replayed=rounds * (processes - 1),
            guarded_commits=rounds,
            guarded_conflicts=rounds * (processes - 1),
            reads=dict(sorted(snapshots.items())),
            snapshots=sum(snapshots.values()),
            current_files=len(files),
        )


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
