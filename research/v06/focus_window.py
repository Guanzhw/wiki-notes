"""Does a displayed text hit actually contain the word selected by question search?"""

from collections import Counter
from itertools import product
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from plugin import WikiNotes
from .engines import parent


def run():
    terms = [
        ("latin", "ZIRCON", "zircon"),
        ("fold", "STRASSE", "Straße"),
        ("han", "冬至", "冬至"),
        ("number", "493081", "493081"),
    ]
    budgets = (180, 240, 400, 600, 800)
    tally = Counter()
    rows = []
    with parent("v0.5.15") as old:
        for (name, question, term), position in product(terms, ("start", "middle", "end")):
            with TemporaryDirectory() as folder:
                a, b = [w(Path(folder), "lab") for w in (old, WikiNotes)]
                before = "🪴" * 35000 if position != "start" else ""
                after = "🪴" * 35000 if position != "end" else ""
                text = "preamble\n" + before + " " + term + " 854 " + after
                ref = a.request("create", kind="source", text=text, title="Original evidence for delivery")[
                    "ref"
                ]
                for cap in budgets:
                    views = [w.prepare("test", question, focus_chars=cap) for w in (a, b)]
                    assert views[0]["editable_index"] == views[1]["editable_index"]
                    if cap == 800:
                        assert views[0] == views[1]
                    record = dict(language=name, position=position, cap=cap)
                    for key, view in zip(("before", "after"), views, strict=True):
                        focus = view["index"].split("\n\n", 1)[1].split("\n\n", 1)[0]
                        assert focus.startswith("Possible matches") and len(focus) <= cap
                        target = re.search(r"\[\[(.*?)\]\] r1 · ", focus)[1]
                        assert target == ref.split("lab/")[1] + "#L2"
                        original = b.read(target, structured=True)["text"]
                        assert original == text.splitlines()[1]
                        found = term in focus
                        record[key] = dict(chars=len(focus), found=found, neighbor=(term + " 854" in focus))
                        tally[key] += int(found)
                    rows.append(record)
                assert a.prepare("other", question) == b.prepare("other", question)
    assert len(rows) == 60 and tally["after"] == 60 > tally["before"]
    return dict(matches=dict(tally), cases=rows)


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
