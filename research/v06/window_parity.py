"""Compare complete pooled replies, including quotations and cursors, with v0.5.14."""

import json
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory

from plugin import WikiNotes
from .engines import parent


def run():
    rng = Random(1415)
    with TemporaryDirectory() as temp, parent("v0.5.14") as previous:
        a, b = [w(Path(temp), "lab") for w in (previous, WikiNotes)]
        leaf = a.request("create", text="🌾first\n# Main\n🌴second")["ref"]
        link = f"[[{leaf}#L3|leaf]]"
        parent_ref = a.request("create", text=f"middle {link}")["ref"]
        variants = [
            "",
            "🌧",
            "β\r\n\n",
            "## Title",
            "\r",
            "long " + "中" * 310,
            link,
            f"[[{parent_ref}]]",
            f"skip \u0060{link}\u0060",
            f"\\{link}",
            "~~~",
            "tail",
            "a\u0300",
        ]
        pool = []
        for i in range(18):
            text = "# Start\r\n" + link + "\r\n"
            for _ in range(9):
                text += rng.choice(variants) + rng.choice(["\r", "\n", "\r\n", "\v", "\u2029"])
            text += "\r\n# End\n" + link + "\r\n\r\n"
            pool.append(
                a.request("create", text=text, kind="page" if i % 2 else "source", title=str(i))["ref"]
            )
        counts = dict(requests=0, items=0, resumed=0, deferred=0, links=0)
        for _ in range(240):
            refs = []
            for ref in rng.choices(pool, k=rng.randrange(1, 7)):
                args = rng.choice(
                    [
                        {},
                        dict(section="Start"),
                        dict(start_line=1, end_line=7),
                        dict(section="End"),
                        dict(paragraph=1),
                        dict(start_line=3, context_lines=1),
                    ]
                )
                if rng.randrange(2):
                    args.update(linked_chars=35, link_depth=2, max_link_chars=rng.randrange(5, 40))
                if rng.randrange(2):
                    args["max_chars"] = rng.randrange(20, 240)
                if rng.randrange(4):
                    args["char_offset"] = rng.choice([0, 1, 2, 11, 32, 90, 350])
                if rng.randrange(4) == 0:
                    args["expected_revision"] = rng.choice([1, 2])
                refs.append(dict(ref=ref, **args))
            step = 0
            while refs:
                total = rng.choice([1, 2, 13, 67, 124, 255, 1350]) if step < 3 else 1600
                args = dict(refs=refs, format="report", total_chars=total)
                old, new = a.read(**args), b.read(**args)
                assert json.dumps(old, ensure_ascii=False, sort_keys=True) == json.dumps(
                    new, ensure_ascii=False, sort_keys=True
                )
                counts["requests"] += 1
                counts["items"] += len(refs)
                refs = []
                for row in new["items"]:
                    counts["deferred"] += int(row.get("deferred", False))
                    counts["links"] += len(row.get("linked", []))
                    if row.get("has_more"):
                        refs.append(dict(ref=row["ref"], cursor=row["next_cursor"], max_chars=1200))
                        counts["resumed"] += 1
                rng.shuffle(refs)
                step += 1
                assert step < 30
        return counts


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
