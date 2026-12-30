"""Evidence and accounting invariants without access to the live key."""

from pathlib import Path
import random
import tempfile
import unittest
from unittest.mock import patch

from . import metrics
from . import meter
from .replay import Playback


def call(inbound, outbound, *, cached=0, reasoning=0):
    return dict(
        input=inbound,
        output=outbound,
        cached=cached,
        reasoning=reasoning,
        list_cost=1.0,
        cost=0.0,
        allowance=0.6,
        finish="stop",
        retries=[],
    )


def write(n):
    return dict(type="write", events=[dict(receipts=[call(n, 0)])])


def answer(n, correct=True):
    return dict(type="answer", receipts=[call(n, 0)], correct=correct, grounded=correct, required=["S01"])


class Tests(unittest.TestCase):
    def test_subfields_never_increase_total(self):
        # A real length-limited response reported four more reasoning than completion tokens.
        rng = random.Random(77)
        for extra in range(10):
            expected = 0
            batch = []
            for _ in range(10):
                n = rng.randrange(1, 5000)
                out = rng.randrange(1, 1201)
                expected += n + out
                batch.append(dict(type="answer", receipts=[call(n, out, cached=n, reasoning=out + extra)]))
            self.assertEqual(metrics.tokens(batch), expected)
            self.assertEqual(metrics.usage(batch)["token_detail_anomalies"], 10 if extra else 0)

    def test_prefix_includes_maintenance_and_wrong(self):
        s = [write(7000), answer(4000, False), answer(1), write(9000), answer(1)]
        first, second, third = list(metrics.budgets(s))[:3]
        self.assertEqual((0, 0, 7000), (first["done"], first["correct"], first["spent"]))
        self.assertEqual((2, 1, 11001), (second["done"], second["correct"], second["spent"]))
        self.assertEqual((3, 2, 20002), (third["done"], third["correct"], third["spent"]))
        t = list(metrics.targets(s))
        self.assertEqual(20002, t[0]["spent"])
        self.assertEqual("", t[1]["spent"])

    def test_budget_monotone(self):
        rng = random.Random(24)
        for n in (3, 7, 18, 52):
            stages = [write(rng.randrange(50000))] + [
                answer(rng.randrange(100000), rng.choice([False, True])) for _ in range(n)
            ]
            before = 0
            for r in metrics.budgets(stages):
                self.assertGreaterEqual(r["correct"], before)
                self.assertLessEqual(r["spent"], r["budget"])
                before = r["correct"]

    def test_plan_budget_exact_decimal_boundary_and_no_borrowing_across_runs(self):
        for digits in range(4, 9):
            part = round(10**-digits, digits)
            for shift in (-1, 0, 1):
                first = write(8)
                first["events"][0]["receipts"][0]["allowance"] = part
                last = answer(6)
                last["receipts"][0]["allowance"] = round(0.001 - part + shift * 1e-8, 8)
                cheap = answer(7)
                cheap["receipts"][0]["allowance"] = 0
                curve = dict(metrics.allowance_curve([first, last, cheap]))
                self.assertEqual(curve[1][1:], (21, 2, 2, 2) if shift <= 0 else (8, 0, 0, 0))
                self.assertEqual(curve[2][1:], (21, 2, 2, 2))
        runs = []
        for price in (0.0001, 0.0019):
            row = dict(answer(1), project="sql", id="q01", block=1, arm="none", cap=12000)
            row["receipts"][0]["allowance"] = price
            runs.append([row])
        for point in metrics.allowance_budgets(runs):
            if point["track"] == "sql-pooled":
                self.assertEqual(point["runs"], 2)
                self.assertEqual(point["done"], 1 if point["cap_milliusd"] == 1 else 2)

    def test_sql_omissions_always_remove_the_same_run_question_from_every_arm(self):
        from .offline import sql_robustness

        for a in metrics.ARMS:
            for q in (6, 7):
                data = [
                    dict(
                        project="sql",
                        key=f"{arm}-{i}",
                        arm=arm,
                        id=i,
                        type="answer",
                        block=1 if i < 6 else 2,
                        queries=i,
                        regret=i,
                        correct=True,
                    )
                    for arm in metrics.ARMS
                    for i in (1, 6, 7)
                ]
                missing = {f"{a}-{q}"}
                changed = [dict(key=f"{a}-{i}") for i in (1, 6, 7, 7)]
                manifest = dict(
                    repeat_sets=["second"], runs=dict(main=dict(variation=changed), second=dict(variation=[]))
                )
                rows = sql_robustness(
                    manifest, {"main": data, "second": data[::-1]}, {"main": missing, "second": set()}
                )
                self.assertEqual(len(rows), 2 * len(metrics.ARMS))
                for r in rows:
                    expected = (1, 3, 26 - q) if r["exclude"] == "unresolved" else (2, 2, 13)
                    self.assertEqual((r["dropped"], r["n"], r["queries"]), expected)

    def test_cold_and_shared_scenarios(self):
        rows = []
        for arm in metrics.ARMS:
            for block in (1, 2):
                if block > 1 or arm == "none":
                    rows.append(
                        dict(answer(1), project="sql", arm=arm, id=str(block), block=block, cap=12000)
                    )
                for cap in (12000, 2000):
                    if arm == "none" and cap == 2000:
                        continue
                    rows.append(dict(answer(1), project="h1", arm=arm, id=str(block), block=block, cap=cap))
        for arm in metrics.ARMS:
            self.assertEqual(["none", arm], [r["arm"] for r in metrics.scenario(rows, "sql", arm)])
            self.assertTrue(
                all(
                    r["cap"] == (12000 if arm == "none" else 2000)
                    for r in metrics.scenario(rows, "tight", arm)
                )
            )

    def test_replay_missing_never_posts(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(meter, "RUN", Path(tmp)),
            patch.object(meter.CLIENT, "post", side_effect=AssertionError("network disabled")),
        ):
            with self.assertRaises(FileNotFoundError):
                Playback("absent", {"solve_prompts": 0}, "solve").call([])

    def test_dated_replay_accepts_only_the_original_request(self):
        import os
        from datetime import datetime, timezone
        from mem0.configs.prompts import generate_additive_extraction_prompt
        from . import postcheck, replay

        def prompt(day, content):
            body = generate_additive_extraction_prompt(current_date=day, new_messages=content)
            return [dict(role="user", content=body)]

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(meter, "RUN", Path(tmp)),
            patch.object(replay, "RUN", Path(tmp)),
            patch.object(meter.CLIENT, "post", side_effect=AssertionError("network disabled")),
        ):
            key = "sql-mem0-b2-S01"
            saved = Path(tmp) / "private" / (key + "-000.json")
            packet = dict(
                model=meter.MODEL,
                messages=prompt("2026-12-31", "source"),
                max_tokens=1200,
                reasoning_effort="low",
                temperature=0,
                response_format={"type": "json_object"},
            )
            receipt = dict(request=meter.digest(meter.packet(packet)), finish="stop")
            meter.save(saved, dict(receipt=receipt, content="original"))
            midnight = datetime(2027, 1, 1, tzinfo=timezone.utc).timestamp()
            for seconds in (-86400, -1, 0, 1, 86400):
                os.utime(saved, (midnight + seconds, midnight + seconds))
                day = postcheck.replay_day(saved)
                for content in ("source", "source ", "different"):
                    stats = dict(write_prompts=0, write_mismatch=[])
                    reader = Playback(key, stats, "write")
                    self.assertEqual(reader.call(prompt(day, content)), "original")
                    self.assertEqual(stats["write_prompts"], 1)
                    self.assertEqual(not stats["write_mismatch"], seconds < 0 and content == "source")

    def test_sql_recheck_never_erases_or_overattributes_a_mismatch(self):
        from . import offline, postcheck

        for old in (False, True):
            for new in (False, True):
                event = dict(live_timeout=old, replay_timeout=new)
                for q, kind in (
                    ("SELECT 1 ORDER BY RANDOM()", "random_order"),
                    ("ORDER  BY\nrandom ( ) LIMIT 2", "random_order"),
                    ("select random()", "other"),
                    ("select 'border by random()'", "other"),
                ):
                    self.assertEqual(postcheck.variation_kind(event, q), "timeout" if old != new else kind)
        variation = [dict(key=k, query=1, live_timeout=False, replay_timeout=k == "b") for k in ("a", "b")]
        physical = {
            "main": [
                dict(project="sql", type="answer", key=k, observations=[0], receipts=[0] * 3)
                for k in ("a", "b")
            ]
        }
        write_key = "sql-mem0-b2-S01-000"
        row = dict(
            write_mismatch=[write_key],
            write_prompts=1,
            solve_prompts=6,
            solve_mismatch=["a-000", "a-001", "a-002", "b-002"],
            changed_grade=[],
            tool_returns=2,
            different_tools=[],
        )
        manifest = dict(runs=dict(main=dict(variation=variation, observations=2, request_replay=[row])))
        retry = dict(key="b", initial=["b-002"], solve_prompts=3, original_inputs=dict(reexecuted=1))
        for call_index in (0, 1, 2):
            for changed in ([], [1]):
                for mismatches in ([], ["b-002"]):
                    proof = dict(
                        date_verified=[dict(day="2026-12-30", key=write_key)],
                        differences=[
                            dict(key="a", query=1, call_index=call_index, kind="random_order"),
                            dict(key="b", query=1, call_index=1, kind="timeout"),
                        ],
                        retry=[dict(retry, still_different=changed, solve_mismatch=mismatches)],
                    )
                    (summary,) = offline.sql_verification(manifest, physical, {"main": proof})
                    self.assertEqual(summary["first_solve_mismatch"], 4)
                    self.assertEqual(summary["remaining_after_random"], 2 - call_index)
                    self.assertEqual(summary["remaining_other"], 1 + call_index + bool(changed or mismatches))
                    self.assertEqual(summary["later_verified"], int(not changed and not mismatches))
                    self.assertEqual(summary["remaining_write_mismatch"], 0)
                    proof["date_verified"][0]["key"] += "-not-a-receipt"
                    with self.assertRaises(AssertionError):
                        offline.sql_verification(manifest, physical, {"main": proof})

    def test_discovery_counts_last_needed_line_once(self):
        from .cases import Question
        from .replay import ObservedView
        from .stores import Store

        q = Question("x", "combine", "question", "7", (("S01", "red"), ("S02", "blue")))
        with tempfile.TemporaryDirectory() as tmp:
            s = Store("none", Path(tmp))
            for size in (2, 12, 80, 12000):
                v = ObservedView(s, size)
                with (
                    patch.object(s, "open", return_value="S01 red"),
                    patch.object(s, "search", return_value="S02"),
                    patch.object(s, "read", return_value="blue"),
                ):
                    v.invoke("OPEN")
                    v.invoke("READ", "S02")
                    self.assertFalse(v.path(q)["requested_from_search"])
                    v.invoke("SEARCH", "tag")
                    self.assertIsNone(v.path(q)["originals_complete"])
                    v.invoke("READ", "S02#L1")
                    p = v.path(q)
                    self.assertEqual(bool(p["originals_complete"]), q.grade("7", [], v.texts)["covered"])
                    if size > 60:
                        self.assertEqual(p["ids_complete"], "SEARCH")
                        self.assertEqual(p["originals_complete"], "READ")
                        self.assertTrue(p["requested_from_search"])
                        self.assertFalse(p["requested_from_open"])
                    else:
                        self.assertIsNone(p["originals_complete"])

    def test_compare_wins_lower_regret(self):
        left, right = [], []
        for i in range(1, 7):
            row = dict(type="answer", id=i, project="sql", block=i, correct=True)
            left.append(dict(row, regret=i))
            right.append(dict(row, regret=i + 1))
        rec = metrics.paired("sql", left, right, "regret")
        self.assertEqual((5, 5, 1), (rec["pairs"], rec["notes_win"], rec["mean_gain"]))

    def test_link_isolation_requires_first_visibility_and_new_original(self):
        from .links import trace

        evidence = [("S01", "red"), ("S02", "blue")]
        opening = "[[S01|S01 first]] [[S02]] [[S03]]"
        seen = trace(evidence, [opening, "red", "blue"], [[], ["S01"], ["S02"]])
        self.assertEqual(seen, dict(linked=2, requested=2, only_in_links=2, new_evidence=2))
        for context in ("S01", "something S01 here", "[[S01]]"):
            prior_hit = trace(evidence, [opening, context, "red"], [[], [], ["S01"]])
            self.assertEqual(prior_hit, dict(linked=2, requested=1, only_in_links=0, new_evidence=0))
        text = "S01 and [[S01|first]] [[S02]]"
        plain = trace(evidence, [text, "red"], [[], ["S01"]])
        self.assertEqual(plain["only_in_links"], 0)
        for text in ("[[S01", "S01", "[[S01|title]"):
            self.assertEqual(trace(evidence, [text, "red"], [[], ["S01"]])["linked"], 0)
        for prior, actual in (("red", "red"), ("", "truncated")):
            result = trace(evidence, [opening, prior, actual], [[], [], ["S01"]])
            self.assertEqual((result["only_in_links"], result["new_evidence"]), (1, 0))

    def test_same_sql_block_omitted_across_repeats_and_cold_cost_reused(self):
        trials = []
        for k in range(3):
            rows = []
            for arm in metrics.ARMS:
                for i in range(1 if arm == "none" else 6, 31):
                    right = i <= 5 or (i == 6 and arm == "notes" and k > 0)
                    rows.append(
                        dict(
                            answer(1000, right),
                            arm=arm,
                            project="sql",
                            block=(i - 1) // 5 + 1,
                            cap=12000,
                            id=f"q{i:02d}",
                            regret=3 if right else 15,
                        )
                    )
            trials.append(rows)
        counts, regret = [
            r for r in metrics.sql_stability(trials) if r["arm"] == "notes" and r["reference"] == "none"
        ]
        self.assertEqual(
            (75, 25, 24, 1),
            tuple(counts[k] for k in ("pairs", "distinct_questions", "never_correct", "mixed")),
        )
        self.assertEqual(
            (2, 0, 2, 1), tuple(counts[k] for k in ("wins", "losses", "runs_better", "runs_equal"))
        )
        self.assertEqual(
            (24, 0, 0.4), tuple(regret[k] for k in ("net_gain", "omit_block_min", "omit_block_max"))
        )
        points = [r for r in metrics.sql_budgets(trials) if r["budget"] == 10000 and r["arm"] == "notes"]
        self.assertEqual([10, 10, 10], [r["done"] for r in points])
        self.assertEqual([5, 6, 6], [r["correct"] for r in points])
        for k, trial in enumerate(trials):
            for row in trial:
                row.update(kind="sql", required=[], failure=None, memory=[], queries=1, reward=0.0)
                row["receipts"][0]["ms"] = 10 if k == 2 or int(row["id"][1:]) <= 17 else 1
        cold, warm = [r for r in metrics.sql_totals(trials) if r["arm"] == "notes"]
        self.assertEqual((90, 75, 25, 2), (cold["n"], warm["n"], warm["distinct_questions"], warm["correct"]))
        # Two rounds have median 1, but the pooled median is 10.
        self.assertEqual((75000, 10), (warm["tokens"], warm["answer_p50_ms"]))

    def test_original_post_and_index_label_are_separate(self):
        from .trajectory import Native, Observation
        from .test_protocol import Fake

        with tempfile.TemporaryDirectory() as tmp:
            s = Native("index", Path(tmp))
            for i in range(1, 5):
                d = Observation(f"S{i:02d}", f'{{"public_event":{i}}}')
                s.archive([d])
                writer = Fake({"index": "Decision [[" + d.key + "]]"})
                self.assertTrue(s.organize([d], writer)["valid"])
                self.assertIn(d.key, writer.inputs[0])
                self.assertEqual(s.read(d.key), d.text)
                self.assertIn(d.key, s.open("new session", f"view-{i}"))

    def test_failed_update_retains_the_latest_success_but_never_leaks_across_repeats(self):
        from itertools import product

        trials, expected = [], []
        for pattern in product((False, True), repeat=5):
            last, rows = None, []
            for block, ok in enumerate(pattern, 2):
                if ok:
                    last = block
                state = "updated" if ok else "retained" if last else "default"
                expected.append((state, last or "", 0 if last else 5))
                for arm in ("notes", "index", "none"):
                    details = dict(arm=arm, block=block, project="sql")
                    event = dict(receipts=[call(20, 1)], label="organize", result=dict(valid=ok))
                    rows.append(
                        dict(**details, type="write", inputs=[], events=[event] if arm == "index" else [])
                    )
                    for j in range(5):
                        view = "summary" if arm == "index" and last else "preview"
                        response = dict(call(2, 1), request=view)
                        rows.append(
                            dict(
                                **details,
                                type="answer",
                                id=str(j),
                                cap=12000,
                                correct=True,
                                queries=j,
                                regret=j,
                                memory=[dict(result=view)],
                                receipts=[response],
                            )
                        )
            trials.append(rows)
        results = metrics.sql_index(trials[::-1] + trials)
        measured = [(r["state"], r["last_accepted"], r["same_prompt"]) for r in results]
        self.assertEqual(measured[len(expected) :], expected)
        self.assertTrue(all(r["index_tokens"] == 36 and r["notes_tokens"] == 15 for r in results))

    def test_ceiling_check_cannot_change_the_index_inputs(self):
        from .index_cap import normalized_request
        from .meter import digest, packet

        prior = {"messages": [{"role": "user", "content": "input"}], "max_tokens": 3400, "temperature": 0}
        fingerprint = digest(packet(prior))
        raised = dict(prior, max_tokens=8192)
        self.assertEqual(normalized_request(raised), fingerprint)
        for field in ("messages", "temperature"):
            self.assertNotEqual(normalized_request(dict(raised, **{field: 1})), fingerprint)
        with self.assertRaises(ValueError):
            normalized_request(prior)
        for n in (0, 9, 10, 20):
            rows = [
                dict(
                    type="write",
                    project=f"l{i + 1:02d}",
                    arm="index",
                    block=1,
                    events=[dict(receipts=[dict(finish="length" if i < n else "stop")])],
                )
                for i in range(20)
            ]
            self.assertEqual(metrics.index_limit_count(rows[::-1]), n)
            with self.assertRaises(AssertionError):
                metrics.index_limit_count(rows[:-1])

    def test_only_live_participant_gets_go_transport(self):
        import os
        from .trajectory import adapter_environment

        keys = ("OPENCODE_API_KEY", "HTTPS_PROXY", "https_proxy", "SSL_CERT_FILE", "NO_PROXY")
        for key in keys:
            with patch.dict(os.environ, {key: "sample", "SIX_ROOT": ".", "UNRELATED": "private"}, clear=True):
                self.assertEqual(adapter_environment(True), ["SIX_ROOT"])
                self.assertEqual(set(adapter_environment(False)), {key, "SIX_ROOT"})

    def test_unsealed_delivery_never_counts_as_a_complete_score(self):
        grades = []
        for name, n in (("continuous", 4), ("feedback", 4), ("travel", 5)):
            for i in range(n):
                event = "before" if name == "feedback" and not i else str(i)
                grades.append(dict(project=name, pos=i, status="pass", event_id=event, verified_family=True))
        seals = {g["project"]: "digest" for g in grades}
        all_valid = metrics.delivery_score(grades, seals)
        self.assertEqual((12, 13), (all_valid["primary"], all_valid["all_13"]))
        for i, g in enumerate(grades):
            family = g["project"]
            for status in ("missing", "malformed"):
                invalid = [dict(t, verified_family=t["project"] != family) for t in grades]
                invalid[i]["status"] = status
                result = metrics.delivery_score(invalid, {**seals, family: None})
                self.assertEqual(result["primary"], "")
                self.assertEqual(result[family], "")
                self.assertEqual(result["delivered"], 12)
                self.assertFalse(result["complete"])
                with self.assertRaises(AssertionError):
                    metrics.delivery_score(invalid, seals)

    def test_delivery_ceiling_only_changes_solve_calls_in_diagnostic(self):
        from . import trajectory
        from .stores import Store
        from .test_protocol import Fake

        for folder, cap in (("trajectory", 4096), ("trajectory-high", 16384), ("trajectory-dry", 4096)):
            for count in range(5):
                with tempfile.TemporaryDirectory() as tmp, patch.object(trajectory, "RUN", Path(folder)):
                    state = Store("raw", Path(tmp) / "store")
                    work = Path(tmp) / "work"
                    work.mkdir()
                    reply = Fake(
                        *([{"action": "SEARCH", "content": "a"}] * count),
                        {"action": "ANSWER", "answer": []},
                    )
                    try:
                        with patch.object(reply, "call", wraps=reply.call) as calls:
                            trajectory.submit(state, reply, {"prompt": "test"}, work, "sample", {})
                        self.assertEqual([c.args[1] for c in calls.call_args_list], [cap] * (count + 1))
                    finally:
                        state.close()

    def test_unsealed_exit_status_must_agree_with_the_checked_ledger(self):
        from . import trajectory

        for present in (True, False):
            for code in (-1, 0, 1, 2):
                with (
                    patch(
                        "research.compare.deliveries.inspect",
                        return_value=dict(ledger="sha" if present else None, seals={}, stages=[]),
                    ),
                    patch.object(trajectory, "save") as saved,
                    patch("builtins.print"),
                ):
                    if code == int(not present):
                        trajectory.verify("notes", code)
                        saved.assert_called_once()
                    else:
                        with self.assertRaises(AssertionError):
                            trajectory.verify("notes", code)
                        saved.assert_not_called()

    def test_four_tools_then_structured_delivery(self):
        from .trajectory import submit
        from .stores import Store
        from .test_protocol import Fake

        solve = Fake(
            *([{"action": "SEARCH", "content": "marker"}] * 4),
            {"action": "ANSWER", "answer": {"choice": "b"}},
        )
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "work"
            work.mkdir()
            state = Store("raw", Path(tmp) / "store")
            record = {}
            try:
                submit(state, solve, {"prompt": "choose"}, work, "trial", record)
                self.assertEqual((work / "answer.json").read_text(), '{"choice":"b"}')
                self.assertEqual(len(record["memory"]), 5)
                self.assertIn("Memory closed", solve.inputs[-1])
            finally:
                state.close()

    def test_exact_units_never_change_values_or_guess_unknown_units(self):
        from .units import NUMBERS, classify

        for n, word in enumerate(NUMBERS):
            self.assertEqual("equivalent", classify("duration", f"{word} weeks", f"{7 * n} days"))
            self.assertEqual("equivalent", classify("size", f"{word}-inch", f"{n} inches"))
            self.assertEqual("question_unit", classify("How many days?", f"{word} days", str(n)))
            self.assertEqual("implicit", classify("distance", f"{word} miles", str(n)))
            self.assertEqual("approximate", classify("age", f"{word} months", f"about {n} months"))
            self.assertEqual("other", classify("age", f"{word} months", f"about {n + 1} months"))
            self.assertEqual("other", classify("age", f"{word} months", f"{n} days"))
            self.assertEqual("other", classify("size", f"{word} inches", f"{n} meters"))
            self.assertEqual("other", classify("size", f"{word} inches", "unknown"))
        self.assertEqual("implicit", classify("price", "$1,200", "1200"))
        self.assertEqual("other", classify("price", "$1,200", "1,20,0"))
        self.assertEqual("other", classify("price", "$1,200", "€1200"))

    def test_reuse_threshold_is_the_first_not_above_default(self):
        rng = random.Random(2026)
        for _ in range(2000):
            w = rng.randint(0, 200)
            a = rng.randint(1, 150)
            ref = rng.randint(1, 150)
            row = metrics.reuse_cost(w, a, ref, 20)
            k = row["first_not_above_default"]
            if k == "":
                self.assertTrue(a > ref or (a == ref and w > 0))
            else:
                self.assertLessEqual(w + k * a, k * ref)
                self.assertTrue(k == 1 or w + (k - 1) * a > (k - 1) * ref)
            self.assertGreaterEqual(row["observed_per_question"], row["projected_per_question_10"])
            self.assertGreaterEqual(row["projected_per_question_10"], row["projected_per_question_100"])

    def test_trace_rounding_is_independent_of_input_order(self):
        from itertools import permutations

        # At this half-microsecond boundary a running float sum rounds differently on Python 3.11.
        for durations in permutations((17762, 20072, 3214.5)):
            batch = [
                dict(project="sql", arm="index", queries=[], index_bytes=32, build={"wall_us": n})
                for n in durations
            ]
            (row,) = metrics.trace_table(batch)
            self.assertEqual(41.048, row["build_ms"])
            self.assertEqual(-41.048, row["net_saved_ms"])

    def test_candidate_grams_are_not_evidence(self):
        from .literal import Membership, Snapshot, originals, probe, terms
        from .cases import Doc
        from .stores import Store

        for cls in (Membership, Snapshot):
            with tempfile.TemporaryDirectory() as tmp:
                store = Store("notes", Path(tmp))
                docs = originals(8) + [Doc("S0099", "gram collision", "abc bcd cde def")]
                store.archive(docs)
                snap = cls(Path(tmp))
                try:
                    snap.build()
                    for q in [*terms(6).values(), "abcdef", "BCd", "笔", "ße0006", "does not occur"]:
                        self.assertEqual(probe(store, snap, q, False), probe(store, snap, q, True))
                    store.archive([Doc("S0100", "fresh", "user: revised telemetry")])
                    snap.candidates = None
                    again = probe(store, snap, "revised", True)
                    self.assertTrue(again["groups"][0]["hits"])
                    self.assertIsNone(snap.candidates)
                finally:
                    snap.close()
                    store.close()
