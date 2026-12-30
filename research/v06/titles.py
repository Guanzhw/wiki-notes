"""Count entire encoded responses, including repeated default titles and metadata."""

import json
from pathlib import Path
import tempfile

from plugin import WikiNotes
from .engines import parent


def payloads(w, refs, **opts):
    return dict(
        listing=w.request("list", format="report", **opts),
        read=w.read(refs=refs, max_chars=80, format="report", **opts),
        search=w.search("关键处", format="passages", limit=len(refs), snippet_chars=80, **opts),
        opening=w.prepare("other", **opts),
        notices=w.request("context", session="observer", **opts),
    )


def size(item):
    return len(json.dumps(item, separators=(",", ":"), ensure_ascii=False))


def run():
    with tempfile.TemporaryDirectory() as tmp, parent("v0.5.9") as previous:
        old, new = previous(Path(tmp), "lab"), WikiNotes(Path(tmp), "lab")
        refs = [
            old.request("create", kind="source", text=f"资料 {i} " + "文🍏" * 10000 + "关键处")["ref"]
            for i in range(6)
        ]
        old.read(refs=refs, max_chars=10, session="observer")
        for ref in refs:
            old.request("edit", ref=ref, before="关键处", after="关键处修订")
        before = payloads(old, refs)
        assert payloads(new, refs) == before
        after = payloads(new, refs, max_title_chars=48)
        assert len(after["search"]["groups"][0]["hits"]) == 6
        assert len(after["notices"]["changes"]) == 6
        assert all(k["revision"] == 2 for k in after["notices"]["changes"])
        assert all(k["title_truncated"] for k in after["read"]["items"])
        assert [k["text"] for k in before["read"]["items"]] == [k["text"] for k in after["read"]["items"]]
        assert payloads(old, refs) == before
        results = {}
        for name in before:
            full, short = size(before[name]), size(after[name])
            assert 10 * short <= full, name
            results[name] = dict(full=full, short=short, reduction_pct=round(100 * (1 - short / full), 2))
        return results


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
