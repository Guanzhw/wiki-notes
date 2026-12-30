"""Optional browser smoke test for the downloadable report. Runs with network access disabled."""

import argparse
import csv
from decimal import Decimal, ROUND_HALF_UP
import io
from pathlib import Path
import re
import shutil

from playwright.sync_api import sync_playwright

from .dashboard import cases, STUDIES
from .verify import ROOT

VIEWS = {"qa": 4, "navigation": 4, "sql": 6}
INVALID = re.compile(r"\b(?:NaN|undefined|Infinity|null)\b")
OVERFLOW = """() => [...document.querySelectorAll('body *')].filter(e =>
  e.clientWidth > 0 && e.scrollWidth > e.clientWidth + 1 &&
  !e.classList.contains('ticks')).map(e => [e.tagName, e.id, e.className, e.scrollWidth, e.clientWidth])"""


def layout(tab, mode):
    assert not INVALID.search(tab.locator("body").inner_text()), mode
    for width in (320, 375, 690, 691, 815, 816, 1010, 1011, 1280):
        tab.set_viewport_size({"width": width, "height": 840})
        tab.emulate_media(color_scheme="dark" if width <= 690 else "light")
        issues = tab.evaluate(OVERFLOW)
        assert not issues, (mode, width, issues[:5])


def expected_results(table, mode, index, key):
    arms = ("BC", "DC", "AC", "BD")[index] if mode == "navigation" else "AB"
    pairs = {}
    for cells in table["rows"]:
        row = dict(zip(table["columns"], cells, strict=True))
        if mode == "qa" and row["track"] != ("held", "transfer", "engineering", "long")[index]:
            continue
        if mode == "sql" and index and int(row["repetition"]) != index:
            continue
        if mode != "sql" and key != "correct":
            if not int(row["missing" if key == "abstained_correct" else "required"]):
                continue
        if row["arm"] in arms:
            pairs.setdefault((row.get("repetition"), row["id"]), {})[row["arm"]] = row
    totals = [sum(int(pair[arm][key]) for pair in pairs.values()) for arm in arms]
    failures = sum(any(r["failure"] for r in pair.values()) for pair in pairs.values())
    changes = [int(pair[arms[1]][key]) - int(pair[arms[0]][key]) for pair in pairs.values()]
    if key in ("regret", "queries"):
        changes = [-v for v in changes]
        labels = [f"{total:,}" for total in totals]
    else:
        labels = [f"{total}/{len(changes)}" for total in totals]
    counts = [sum(v > 0 for v in changes), changes.count(0), sum(v < 0 for v in changes)]
    return labels, counts, failures


def check_times(tab, table, op):
    """Recompute every numeric cell of the browser table from the round's CSV."""
    order = "raw cookbook mem0 r07 old notes old_index index"
    if op == "eight":
        order = "single old_batch batch each pool"
    if op == "open":
        order += " focus"
    rows = [dict(zip(table["columns"], cells, strict=True)) for cells in table["rows"]]
    by_method = {row["method"]: row for row in rows if row["operation"] == op}
    data = tab.locator("#timing-table tbody tr").evaluate_all(
        "rows => rows.map(r => Array.from(r.querySelectorAll('td'), td => td.textContent))"
    )
    for name, values in zip(order.split(), data, strict=True):
        row = by_method[name]
        fields = [f for f in ("ms", "p95", "cpu_ms", "chars", "text") if row[f]]
        for text, key in zip(values, fields, strict=True):
            expected = Decimal(row[key]).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            assert Decimal(text.replace(",", "")) == expected, (op, name, key, text, expected)


def download(tab, mode, table):
    with tab.expect_download() as pending:
        tab.locator("#export").click()
    saved = pending.value
    assert saved.suggested_filename == f"wiki-notes-0.6.0-{mode}.csv"
    data = saved.path().read_text(encoding="utf-8-sig")
    assert list(csv.reader(io.StringIO(data))) == [table["columns"], *table["rows"]]


def exercise(tab, mode, table):
    if mode == "local":
        tab.locator("#local summary").click()
    else:
        tab.locator("#protocol summary").click()
        assert tab.locator("#method-body").is_visible()
    download(tab, mode, table)
    if mode == "local":
        for study, version in (("current", "0.5.20"), ("prior", "0.5.18")):
            tab.select_option("#run", study)
            if study == "prior":
                table = cases(ROOT / "v0.5.18", ("local",))["local"]
                download(tab, "local-0.5.18", table)
            for op, n in (("open", 9), ("search", 8), ("read", 8), ("eight", 5)):
                tab.select_option("#stage", op)
                assert tab.locator("#timing-table tbody tr").count() == n
                assert version in tab.locator("#timing-table .main-row").inner_text()
                assert tab.locator("#project-pairs .method-pair").count() == (3 if op == "eight" else 2)
                check_times(tab, table, op)
                layout(tab, mode)
        return 8
    choices = tab.locator("#measure option").evaluate_all("opts => opts.map(opt => opt.value)")
    assert len(choices) == (3 if mode == "sql" else 6)
    assert tab.locator(".chart-row").count() == VIEWS[mode]
    for choice in choices:
        tab.select_option("#measure", choice)
        for i in range(VIEWS[mode]):
            tab.locator(".chart-row").nth(i).evaluate("node => node.click()")
            assert tab.locator('.chart-row[aria-pressed="true"]').count() == 1
            assert not INVALID.search(tab.locator("body").inner_text()), (mode, choice, i)
            counts = [int(t) for t in tab.locator(".transition b").all_inner_texts()]
            labels, expected_counts, failures = expected_results(table, mode, i, choice)
            row = tab.locator(".chart-row").nth(i)
            actual = row.evaluate("r => [r.children[2], r.children[3]].map(n => n.lastChild.textContent)")
            assert actual == labels and counts == expected_counts, (mode, i, choice, actual, labels)
            total = sum(counts)
            assert total > 0
            assert tab.locator("#range").inner_text().endswith(f"/ {total} 对")
            for filter_value, expected in zip(
                ("win", "tie", "loss", "fail"), [*counts, failures], strict=True
            ):
                tab.locator("#filter").evaluate(
                    "(node, value) => {node.value = value; node.dispatchEvent(new Event('change'))}",
                    filter_value,
                )
                assert tab.locator("#range").inner_text().endswith(f"/ {expected} 对")
                assert tab.locator(".case-row:not(.heading)").count() == min(expected, 8)
        if choice == "correct":
            tab.locator(".chart-row").first.click()
            tab.locator("#next").click()
            assert tab.locator("#range").inner_text().startswith("9–")
            tab.locator("#prev").click()
            assert tab.locator("#range").inner_text().startswith("1–")
    tab.select_option("#measure", choices[0])
    layout(tab, mode)
    return len(choices) * VIEWS[mode]


def check(file, studies=(*STUDIES, "local")):
    tables, errors = cases(ROOT, studies), []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
        tab = browser.new_page(offline=True, accept_downloads=True)
        tab.set_default_timeout(5000)
        tab.on("pageerror", lambda error: errors.append(error.stack))
        tab.on("request", lambda req: errors.append(req.url) if req.url.startswith("http") else None)
        tab.set_content(file.read_text(encoding="utf8"))
        checks = 0
        for mode, expected in tables.items():
            tab.locator(f'nav [data-mode="{mode}"]').click()
            checks += exercise(tab, mode, expected)
            assert not errors, errors
        tab.locator('nav [data-mode="features"]').click()
        assert tab.locator("#features summary").count() == 20 and tab.locator("#model").is_hidden()
        tab.locator("#features summary").evaluate_all("nodes => nodes.forEach(node => node.click())")
        assert tab.locator("#features details[open]").count() == 20
        layout(tab, "features")
        assert not errors, errors
        browser.close()
    print(
        f"{checks} comparisons, {len(tables) + 1} CSV downloads, 20 features, 9 widths, light and dark OK"
    )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Verification requires assertions")
    parser = argparse.ArgumentParser()
    parser.add_argument("file", type=Path, nargs="?", default=ROOT / "report.html")
    check(parser.parse_args().file)
