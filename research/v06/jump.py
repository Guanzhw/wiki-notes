"""An exact match near the end of a long line is not yet the supporting qualification."""

import base64
import json
from pathlib import Path
import tempfile

from plugin import WikiNotes


def fixture(w):
    cases = {}
    for i, size in enumerate((4000, 5360, 8790, 9600, 14440, 17250, 23370, 30000)):
        fact = f"仅核准额度 UQ-{i}。"
        term = f"STRASSE-{i}"
        original = "🍎" * size + f"Straße-{i}" + "中" * 90 + fact
        body = "起始说明\r\n" + original + "\r\n附注"
        title = f"资料 {i}"
        if i < 4:
            req = dict(kind="source" if i >= 2 else "page", text=body)
        elif i < 6:
            req = dict(
                attachment=dict(
                    filename=f"raw{i}.txt", base64=base64.b64encode(body.encode("utf-16")).decode()
                )
            )
        else:
            req = dict(attachment=dict(filename=f"scan{i}.bin", base64="AA=="), search_text=body)
        ref = w.request("create", title=title, **req)["ref"]
        cases[term] = (ref, fact, original)
    return cases


def run(jump=True):
    with tempfile.TemporaryDirectory() as tmp:
        w = WikiNotes(Path(tmp), "lab")
        cases = fixture(w)
        groups = w.search(queries=list(cases), format="passages", snippet_chars=80)["groups"]
        costs, args, expected = [], [], []
        for row in groups:
            (hit,) = row["hits"]
            ref, evidence, original = cases[row["query"]]
            assert hit["match_ref"].split("#")[0] == ref and evidence not in hit["snippet"]
            assert hit["snippet"] == original[hit["snippet_offset"] :][:80]
            window = dict(ref=hit["match_ref"], max_chars=240, format="report")
            delivered = ""
            calls = 0
            while evidence not in delivered:
                (result,) = w.read(**window)["items"]
                delivered += result["text"]
                calls += 1
                if not result["has_more"]:
                    break
                window["cursor"] = result["next_cursor"]
            assert evidence in delivered
            costs.append([calls, len(delivered)])
            args.append(
                dict(
                    ref=hit["match_ref"], char_offset=hit["snippet_offset"], expected_revision=hit["revision"]
                )
            )
            expected.append((hit["snippet"], evidence))
        out = {
            "sequential": dict(
                per_item=costs,
                windows=sum(c[0] for c in costs),
                chars=sum(c[1] for c in costs),
                batch_rounds=max(c[0] for c in costs),
            )
        }
        if jump:
            items = w.read(refs=args, total_chars=1920, max_chars=240, format="report")["items"]
            assert all(
                row["text"].startswith(start) and fact in row["text"]
                for row, (start, fact) in zip(items, expected, strict=True)
            )
            out["jump"] = dict(windows=len(items), batch_rounds=1, chars=sum(len(r["text"]) for r in items))
        return out


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
