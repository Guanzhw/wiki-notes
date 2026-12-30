"""Fixed automatic openings. Only synthetic observations and current questions reach the provider."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from collections import Counter
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from plugin.ranges import citations
from research.compare.answer import solve
from research.compare.cases import BASE, PROFILES, digest, handover
from research.compare.meter import MODEL, RUN, allowance, load, packet, save
from research.compare.stores import Store
from .evidence import stats

PIN = "778bf2968819c2300cc3336082c702fc485a6a6d07cba4bd861025f8c52a3d9f"
MAIN = BASE / "main"
ORDERS = ("ABDC", "BCAD", "CDBA", "DACB")


class FrozenIndex:
    def __init__(self, name):
        self.record = load(MAIN / "private" / f"{name}-organize-000.json")

    def call(self, messages, limit):
        payload = dict(
            model=MODEL,
            messages=messages,
            max_tokens=limit,
            reasoning_effort="low",
            temperature=0,
            response_format={"type": "json_object"},
        )
        receipt = self.record["receipt"]
        assert receipt["request"] == digest(packet(payload))
        return self.record["content"] if receipt["finish"] == "stop" else ""


def restore(root):
    indexes, shared, rows = [], [], []
    for i in range(len(PROFILES)):
        s = Store("index", root / f"h{i + 1}")
        for j, (docs, questions) in enumerate(handover(i), 1):
            prefix = f"h{i + 1}-index-b{j}"
            s.archive(docs)
            model = FrozenIndex(prefix)
            state = s.organize(docs, model)
            receipt = model.record["receipt"]
            shared.append(
                {
                    **state,
                    **{
                        k: receipt[k]
                        for k in (
                            "id",
                            "request",
                            "input",
                            "output",
                            "allowance",
                            "billing",
                            "model",
                            "cost",
                        )
                    },
                }
            )
            indexes.append(s.alias(s.db.read("INDEX.md")["text"]))
            target = root / prefix
            shutil.copytree(s.root, target)
            for n, q in enumerate(questions):
                rows.append((target, q, ORDERS[(i + n) % 4]))
    assert digest("\n".join(indexes)) == PIN
    assert len(rows) == 48 and len(shared) == 12 and sum(r["valid"] for r in shared) == 11
    return rows, shared


class Navigation(Store):
    def __init__(self, root, method):
        super().__init__("index", root)
        self.method = method
        self.selected = []
        self.navigation = ""

    def open(self, question, session):
        self.session = session
        if self.method == "A":
            text = super().open(question, session)
        else:
            text = self.ranked(question)
        self.opened = text[:1000]
        return text

    def ranked(self, question):
        query = dict(match="terms", format="grouped", limit=8, start_line=1)
        lines = self.db.search(question, ref="INDEX.md", **query)["groups"][0]["hits"]
        nav = "INDEX.md (matching lines)"
        chosen = []
        for hit in lines:
            text = hit["snippet"]
            line = f"\nL{hit['line_range'][0]} · " + self.alias(text)
            if len(nav) + len(line) <= 500:
                nav += line
                chosen.append(text)
        self.navigation = nav
        if self.method == "B":
            return nav
        if self.method == "C":
            targets = [target for text in chosen for _, target in citations(text)]
        else:
            assert self.method == "D"
            ranked = self.db.search(question, kind="source", **query)["groups"][0]["hits"]
            targets = [h["ref"] for h in ranked]
        # These fixed operator indexes only contain unqualified whole-source links.
        inverse = {ref: key for key, ref in self.refs.items()}
        refs = list(dict.fromkeys(r for r in targets if r in inverse))[:3]
        self.selected = [inverse[r] for r in refs]
        if not refs:
            return nav
        originals = self.db.read(refs=refs, format="report", total_chars=480, session=self.session)["items"]
        evidence = []
        for ref, row in zip(refs, originals, strict=True):
            assert row["ok"] and row["ref"] == ref and row["text"].startswith(inverse[ref] + " ")
            evidence.append(row["text"] + ("…" if row["has_more"] else ""))
        result = nav + "\nOriginals:\n" + "\n".join(evidence)
        assert len(result) <= 1000
        return result

    def opening(self, question):
        return dict(
            **stats(self.opened, question), selected=self.selected, nav_hash=digest(self.navigation)
        )


def pilot(rows):
    counts = Counter()
    for folder, item, _ in rows:
        starts = {}
        for method in "ABCD":
            s = Navigation(folder, method)
            s.open(item.ask, "test")
            if method == "A":
                row = load(MAIN / "records" / f"{folder.name}-{item.key}-2000.json")
                assert digest(s.opened) == row["memory"][0]["result"], item.key
            elif method in "CD":
                assert starts["B"] == s.navigation and s.opened.startswith(s.navigation)
            starts[method] = s.opened
            counts[method + "-chars"] += len(s.opened)
        for arm in ("AC", "BC", "CD", "BD"):
            counts[arm + "-identical"] += starts[arm[0]] == starts[arm[1]]
    print(dict(counts), flush=True)


def trial(row, seq, replay):
    folder, item, order = row
    for pos, method in enumerate(order):
        key = f"navigation-{item.key}-{method}"
        dest = RUN / "records" / (key + ".json")
        if dest.exists() and not replay:
            continue
        with TemporaryDirectory() as tmp:
            root = shutil.copytree(folder, Path(tmp) / "store")
            s = Navigation(root, method)
            result, _ = solve(s, key, 2000, item=item)
            result.update(
                track="navigation", arm=method, sequence=seq, position=pos, opening=s.opening(item)
            )
            assert result["memory"][0]["result"] == digest(s.opened)
            if replay:
                saved = load(dest)
                for copy in (saved, result):
                    copy.pop("ms")
                    for step in copy["memory"]:
                        step.pop("ms")
                assert saved == result, key
            else:
                save(dest, result)


def main(action):
    with TemporaryDirectory() as tmp:
        rows, shared = restore(Path(tmp))
        pilot(rows)
        if action == "check":
            return
        assert RUN.name == "v06-navigation"
        replay = action == "replay"
        assert (RUN / "enabled").is_file() != replay
        historical = RUN / "maintenance.json"
        if historical.is_file():
            assert load(historical) == shared
        else:
            assert not replay
            save(historical, shared)
        if not replay:
            print("Starting", allowance(), flush=True)
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = [pool.submit(trial, row, i, replay) for i, row in enumerate(rows)]
            for i, f in enumerate(as_completed(futures), 1):
                f.result()
                if i % 4 == 0:
                    print("Four-arm cases", i, flush=True)
        if not replay:
            print("Finished", allowance(), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("check", "run", "replay"))
    main(parser.parse_args().action)
