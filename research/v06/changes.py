"""Find sparse maintenance inputs. Measure caller-facing responses and check the retained state."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from integrations.gardener import review
from plugin import WikiNotes
from plugin.review import baseline
from plugin.store import Project
from .engines import parent


def listing(w, mode):
    cursor, size, calls, rows = None, 0, 0, []
    while True:
        page = w.request("list", format=mode, limit=25, cursor=cursor)
        calls += 1
        size += len(json.dumps(page, ensure_ascii=False, separators=(",", ":")))
        rows.extend(page["items"])
        if not page["has_more"]:
            break
        cursor = page["next_cursor"]
    return rows, dict(calls=calls, chars=size, rows=len(rows))


def run():
    with TemporaryDirectory() as folder, parent("v0.5.10") as previous:
        root = Path(folder)
        new, old = WikiNotes(root, "lab"), previous(root, "lab")
        tasks = [dict(op="create", title=f"Topic {i:03d}", text=f"topic {i}") for i in range(509)]
        tasks += [
            dict(op="create", kind="source", title="conditions", text="deadline limited"),
            dict(op="create", attachment=dict(filename="scan.pdf", base64="AA==")),
        ]
        data = old.batch(tasks)
        assert data["committed"] and data["ok"]
        refs = [r["ref"] for r in data["items"]]
        owner = old.request("create", text=f"supported by [[{refs[-2]}]]")["ref"]
        with (
            patch.dict(os.environ, WIKI_NOTES_STORE=str(root), WIKI_NOTES_PROJECT="lab"),
            patch("integrations.gardener.run_host"),
        ):
            assert review(root, ["fixture"]) == "review completed"
        project = Project(root, "lab")
        _, versions = baseline(project)
        before = {project.ref(k): v for k, v in versions.items()}
        assert len(before) == 513
        batch = old.batch(
            [
                dict(op="edit", ref=refs[192], before="topic", after="new topic"),
                dict(op="edit", ref=refs[-1], field="description", before="", after="new description"),
                dict(op="delete", ref=refs[-2]),
                dict(op="create", kind="source", text="effective rule"),
            ]
        )
        assert batch["ok"]
        added = batch["items"][-1]["ref"]
        rows, a = listing(old, "report")
        assert listing(new, "report")[0] == rows
        current = {r["ref"]: r["revision"] for r in rows}
        computed = {
            k: current.get(k) for k in before.keys() | current.keys() if before.get(k) != current.get(k)
        }
        with patch.object(Project, "body", side_effect=AssertionError("opened a note")):
            changes, b = listing(new, "changes")
        observed = {r["ref"]: r["revision"] for r in changes}
        assert computed == observed == {refs[192]: 2, refs[-1]: 2, refs[-2]: None, added: 1}
        assert len(changes) == 4 and b["calls"] == 1 and b["chars"] * 10 <= a["chars"]
        report = new.request("check", refs=list(observed), impact_depth=2)["items"]
        (target,) = [item for item in report if item["ref"] == refs[-2]]
        assert target["error"] == "missing_target" and [x["ref"] for x in target["impacted"]] == [owner]
        return dict(
            full=a,
            changes=b,
            reduction_pct=round((1 - b["chars"] / a["chars"]) * 100, 2),
            classifications=[r["change"] for r in changes],
            retained_refs=len(versions),
            manifest_bytes=len(json.dumps(versions).encode()),
            recovered_owners=1,
        )


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
