"""Reproduce an outdated eight-page patch without a missing link. Never use a real store."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from plugin import WikiNotes
from .engines import parent

SCENARIOS = ("unchanged", "source", "missing", "unrelated", *(f"page{i}" for i in range(8)))
MODES = ("links_only", "same_title", "check_revision")
BODY = "# 国内\n有效期 30 天\n# 其他\n有效期 30 天"


def seed(db):
    source = dict(op="create", kind="source", text=BODY, title="适用规则")
    pages = [
        dict(op="create", title=f"专题 {i}", text=f"# 国内\n来源待补\n# 其他\n来源待补\n附记 {i}")
        for i in range(8)
    ]
    rows = db.batch([source, *pages])["items"]
    assert all(r["revision"] == 1 for r in rows)
    key, *refs = [r["ref"] for r in rows]
    index = "\n".join(f"专题 [[{ref}]]" for ref in refs)
    db.request("edit", ref="INDEX.md", before="", after=index)
    return key, refs


def plan(db, key, refs, mode, days):
    text = f"有效期 {days} 天"
    (location,) = db.search(text, ref=key, format="grouped", section="国内")["groups"][0]["hits"]
    assert location["match_ref"] == key + "#L2"
    pages = db.read(refs=refs, section="国内", format="report", total_chars=256)["items"]
    checks = []
    guard = dict(ref=key, expected_revision=location["revision"])
    if mode == "check_revision":
        checks.append(dict(op=mode, **guard))
    if mode == "same_title":
        title = location["title"]
        checks.append(dict(op="edit", field="title", before=title, after=title, **guard))
    changes = []
    for page in pages:
        assert page["ok"] and page["text"].endswith("来源待补")
        changes.append(
            dict(
                op="edit",
                ref=page["ref"],
                section="国内",
                expected_revision=page["revision"],
                before="来源待补",
                after=f"{text} [[{location['match_ref']}]]",
            )
        )
    return dict(
        operations=checks + changes,
        validate_links=True,
        atomic=True,
        idempotency_key=f"terms-{days}",
        return_undo=True,
    )


def interfere(peer, scenario, key, refs):
    if scenario == "source":
        peer.request("edit", ref=key, before="国内\n有效期 30 天", after="国内\n有效期 7 天")
    if scenario == "missing":
        peer.request("delete", ref=key)
    if scenario == "unrelated":
        peer.request("create", text="另一项决定")
    if scenario.startswith("page"):
        peer.request("edit", ref=refs[int(scenario[4:])], before="附记", after="保留修改")


def guard_rejected(db, args, key):
    try:
        db.batch(**args, expected_revision={key: 1}, dry_run=True)
    except ValueError as e:
        assert "without a matching operation" in str(e)
    else:
        raise AssertionError("Baseline unexpectedly accepts unrelated revisions")


def state(db, refs):
    return [(r["text"], r["revision"]) for r in db.read(refs=refs)]


def case(legacy, previous, scenario, mode, root):
    peer = legacy(root, "lab")
    db = (WikiNotes if mode == "check_revision" else previous)(root, "lab")
    key, refs = seed(peer)
    args = plan(db, key, refs, mode, 30)
    if mode == "links_only":
        guard_rejected(db, args, key)
    preview = db.batch(**args, dry_run=True)
    assert preview["ok"] and not preview["committed"]
    interfere(peer, scenario, key, refs)
    initial = state(peer, refs)
    source = None if scenario == "missing" else state(peer, [key])
    outcome = db.batch(**args)
    assert source is None or source == state(peer, [key])
    current = state(peer, refs)
    wrong = sum("有效期 30 天" in body and scenario == "source" for body, _ in current)
    day = 30
    if not outcome["committed"]:
        assert not outcome["ok"] and not any(r["ok"] for r in outcome["items"])
        assert current == initial and "undo" not in outcome
        if mode == "check_revision":
            if scenario in ("source", "missing"):
                conflict = outcome["items"][0]
                assert conflict["conflict"] and conflict["reason"] == "revision"
                assert conflict["revision"] == (0 if scenario == "missing" else 2)
            if scenario == "missing":
                return dict(committed=False, wrong=wrong, retried=False)
            day = 7 if scenario == "source" else 30
            args = plan(db, key, refs, mode, day)
    committed = outcome["committed"]
    if mode == "check_revision" or committed:
        result = outcome if committed else db.batch(**args)
        assert result["committed"] and len(result["undo"]["operations"]) == 8
        assert source == state(peer, [key])
        for (before, v), (after, new) in zip(initial, state(peer, refs), strict=True):
            assert after == before.replace("来源待补", f"有效期 {day} 天 [[{key}#L2]]", 1) and new == v + 1
        replayed = db.batch(**args)
        assert replayed["replayed"] and "undo" not in replayed
        (impact,) = db.request("check", refs=[key], impact_depth=2)["items"]
        assert len(impact["impacted"]) == 9
        found = db.search(
            "专题", refs=["INDEX.md"], format="passages", linked_chars=12000, link_depth=2, limit=8
        )
        lines = found["groups"][0]["hits"]
        assert len(lines) == 8
        for hit in lines:
            page, rule = hit["linked"]
            assert "error" not in rule and rule["depth"] == 2 and rule["via"] == page["ref"]
            assert rule["text"] == "有效期 7 天" if scenario == "source" else rule["text"] == "有效期 30 天"
        restored = db.batch(**result["undo"])
        assert restored["committed"] and source == state(peer, [key])
        assert state(peer, refs) == [(body, v + 2) for body, v in initial]
    return dict(committed=committed, wrong=wrong, retried=not committed and mode == "check_revision")


def validate(samples):
    for mode in MODES:
        assert set(samples[mode]) == set(SCENARIOS)
        for scenario, row in samples[mode].items():
            stale = mode == "links_only" and scenario == "source"
            assert row["committed"] == (scenario in ("unchanged", "unrelated") or stale)
            assert row["wrong"] == (8 if stale else 0)
            assert row["retried"] == (
                mode == "check_revision" and (scenario == "source" or scenario.startswith("page"))
            )


def run():
    out = {}
    with parent("v0.5.0") as legacy, parent("v0.5.18") as previous:
        for mode in MODES:
            out[mode] = {}
            for scenario in SCENARIOS:
                with TemporaryDirectory() as tmp:
                    out[mode][scenario] = case(legacy, previous, scenario, mode, Path(tmp))
    validate(out)
    return out


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
