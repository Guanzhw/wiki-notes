"""Small artificial counters test the decision rules, not model performance."""

from copy import deepcopy
import unittest

from .navigation_report import METHODS, MODEL, ORDERS, summarize


def fixture():
    values = dict(model=MODEL, billing="go", cost=0, input=50, output=50, allowance=0.25)
    maintenance = [dict(valid=i != 8, id=f"shared-{i}", **values) for i in range(12)]
    rows = []
    for n in range(48):
        order = ORDERS[(n // 12 + n % 4) % 4]
        evidence = n % 12 < 10
        required = ["S01"] if evidence else []
        for method in METHODS:
            passed = evidence and n % 12 < dict(A=2, B=4, C=5, D=4)[method]
            size = 400 if method == "B" else 800
            selected = ["S01"] if method in "CD" else []
            memory = [
                dict(
                    action="OPEN",
                    argument=str(n),
                    result="same" if selected else method,
                    chars=size,
                    ms=0.5,
                )
            ]
            receipts = [dict(id=f"{method}-{n}", cached=0, reasoning=0, api_ms=20, retries=0, **values)]
            rows.append(
                dict(
                    sequence=n,
                    id=str(n),
                    cap=2000,
                    arm=method,
                    position=order.index(method),
                    kind="lookup" if evidence else "abstention",
                    required=required,
                    required_lines=int(evidence),
                    memory=memory,
                    memory_chars=size,
                    opening=dict(
                        chars=size, selected=selected, nav_hash="x", count=int(passed), complete=passed
                    ),
                    failure=None,
                    receipts=receipts,
                    shown=required if passed else [],
                    cited=required,
                    covered=passed,
                    grounded=passed,
                    correct=True,
                )
            )
    return rows, maintenance


class TestValidation(unittest.TestCase):
    def test_boundary_and_no_pseudoreplicates(self):
        rows, shared = fixture()
        summary = summarize(rows, shared)
        self.assertTrue(summary["prefer_links_to_search"])
        self.assertEqual(summary["comparisons"]["BC"]["cited_grounded"]["wins"], 4)
        self.assertEqual(summary["comparisons"]["BC"]["grounded"]["ties"], 36)
        self.assertEqual(summary["comparisons"]["DC"]["identical_entry"]["n"], 48)
        self.assertEqual(summary["common_sources"], [0, 48, 0, 0])
        row = next(r for r in rows if r["arm"] == "C")
        row["receipts"][0]["input"] += 480
        self.assertTrue(summarize(rows, shared)["prefer_links"])
        row["receipts"][0]["input"] += 1
        self.assertFalse(summarize(rows, shared)["prefer_links"])
        row["receipts"][0]["input"] = 50
        row["cited"] = []
        self.assertFalse(summarize(rows, shared)["prefer_links"])

    def test_mismatched_case_focus_balance_billing_or_receipt(self):
        rows, shared = fixture()
        for key, bad in (("id", "other"), ("sequence", 2), ("position", 0), ("cap", 2200)):
            broken = deepcopy(rows)
            broken[2][key] = bad
            with self.assertRaises(AssertionError, msg=key):
                summarize(broken, shared)
        for field in ("nav_hash", "chars"):
            broken = deepcopy(rows)
            broken[2]["opening"][field] = "other"
            with self.assertRaises(AssertionError):
                summarize(broken, shared)
        for field, bad in (("cost", 0.01), ("id", shared[0]["id"])):
            broken = deepcopy(rows)
            broken[0]["receipts"][0][field] = bad
            with self.assertRaises(AssertionError):
                summarize(broken, shared)
