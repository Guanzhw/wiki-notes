"""No visible page may depend on retaining a later, unreturnable equal-score row."""

from itertools import product
from pathlib import Path
import random
import tempfile
import unittest
from unittest.mock import patch

from plugin import WikiNotes
from plugin.relevance import Relevance


def catalog(w):
    source = w.request("create", text="Evidence 55", title="support", kind="source")["ref"]
    data = []
    for num in range(6):
        text = "\n".join(
            ["alpha common" if num % 2 else "common alpha"] * 8
            + [f"alpha [[{source}#L1]]"] * 5
            + ["beta beta beta", "# Next", "ALPHA common", "ß 茶", "citrus impact 茶"]
            + ["beta alpha", "茶 茶", "common alpha"] * (2 + num)
        )
        data.append(w.request("create", title="alpha", description="beta", text=text)["ref"])
    data.append(w.request("create", text="alpha common", title="alpha")["ref"])
    data.append(w.request("create", text="other", title="beta beta")["ref"])
    return data


def requests(refs):
    queries = [
        ["alpha"],
        ["alpha common", "beta", "alpha common"],
        ["茶", "SS", "citrus alpha"],
        ["common beta", "common", "absent", "alpha"],
    ]
    scopes = [{}, {"refs": refs[::2]}, {"section": "Next"}, {"line_contains": "alpha"}]
    for q, scope, fmt, mode in product(queries, scopes, ["passages", "grouped"], ["terms", "literal"]):
        yield dict(
            queries=q,
            match=mode,
            format=fmt,
            context_lines=1,
            snippet_chars=17,
            linked_chars=75,
            max_link_chars=30,
            **scope,
        )


def paged(w, compare):
    rng = random.Random(5018)
    refs = catalog(w)
    count = 0
    for args in requests(refs):
        while True:
            args["limit"] = rng.choice([1, 2, 7, 15, 26])
            observed = w.search(**args)
            compare(observed, args)
            count += 1
            if not observed["has_more"]:
                break
            args["cursor"] = observed["next_cursor"]
    return count


class ScorePrefix(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.w = WikiNotes(self.root, "test")

    def test_full_and_pruned_jagged_pages_are_identical(self):
        def compare(actual, args):
            with patch.object(Relevance, "retain", return_value=True):
                self.assertEqual(actual, self.w.search(**args))

        self.assertGreater(paged(self.w, compare), 300)

    def test_suppress_title_even_if_no_body_hit_is_retained(self):
        first = self.w.request("create", title="rule", text="alpha common\n" * 10)["ref"]
        self.w.request("create", title="alpha", text="alpha common")
        response = self.w.search("alpha", limit=2, match="terms")
        group = response["groups"][0]
        self.assertTrue(group["has_more"])
        self.assertEqual([h["match_ref"] for h in group["hits"]], [first + "#L1", first + "#L2"])

    def test_forgetting_only_increases_retention_and_keeps_all_observations(self):
        for cap in range(1, 8):
            engine = Relevance(["alpha", "beta", "alpha beta"])
            history = []
            rows = ["alpha common", "common alpha", "alpha"] * 8
            for line in rows + ["beta common"] + rows:
                _, item = engine.observe(line)
                key = item["_length"], item["_terms"]
                if not engine.retain(item, cap):
                    self.assertGreaterEqual(history.count(key), cap)
                else:
                    history.append(key)
            self.assertEqual(engine.count, 49)
            self.assertEqual(engine.frequency, {"alpha": 48, "beta": 1})
            self.assertEqual(len(history), 3 * cap + 1)
