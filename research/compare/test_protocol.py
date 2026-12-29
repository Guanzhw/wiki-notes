import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from .answer import solve
from .cases import Database, Doc, Question, handover, long_case, select_lme, upstream
from .learned import Cook
from .meter import MODEL, packet, receipt
from .stores import Store, View


class Fake:
    def __init__(self, *messages, time=2):
        self.queue = iter(messages)
        self.receipts = []
        self.time = time
        self.inputs = []

    def call(self, messages, limit=1200):
        self.inputs.append(packet(messages))
        self.receipts.append({"ms": self.time})
        return packet(next(self.queue))


class Properties(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)

    def test_roundtrip_and_bounds(self):
        for arm in ("r07", "raw", "notes", "index", "cookbook"):
            s = Store(arm, self.base / arm)
            self.addCleanup(s.close)
            docs = [
                Doc(f"S{i:02d}", f"Title {i}", f"user: quartz café {i}\nline three\n") for i in range(1, 6)
            ]
            s.archive(docs)
            for budget in (1, 2, 15, 500, 12000):
                v = View(s, budget)
                v.invoke("OPEN", "quartz", str(budget))
                v.invoke("SEARCH", "quartz")
                v.invoke("READ", "S01,S02,S03")
                self.assertLessEqual(sum(map(len, v.texts)), budget)
                self.assertEqual(budget - v.left, sum(call["chars"] for call in v.calls))
            for doc in docs:
                self.assertEqual(s.read(doc.key), doc.text)
                self.assertIsInstance(s.read(doc.key), str)
            view = View(s, 12000)
            self.assertNotIn("quartz", view.invoke("READ", "S01"))
            view.exposed.add("S02")
            self.assertEqual(view.invoke("READ", "S02#L2"), "user: quartz café 2")

    def test_notes_batch_and_updates(self):
        store = Store("index", self.base)
        for b, (docs, _) in enumerate(handover(0)):
            store.archive(docs)
            with patch("research.compare.stores.pair", side_effect=lambda a, b: [a, b]):
                fake = Fake({"index": "fresh [[" + docs[-1].key + "]]"})
                self.assertTrue(store.organize(docs, fake)["valid"])
            self.assertIn(docs[-1].key, store.open("test", f"session-{b}"))
        self.assertFalse(store.organize([], Fake({"index": "[[S99]]"}))["valid"])

    def test_no_implicit_marks(self):
        q = Question("x", "y", "question", "yes", (("S01", "one"), ("S01", "two")))
        self.assertFalse(q.grade("yes", ["S01"], ["one"])["grounded"])
        self.assertFalse(q.grade("yes extra", ["S01"], ["one", "two"])["correct"])
        self.assertFalse(q.grade("yes", ["S01", "S02"], ["one", "two"])["exact_cites"])
        self.assertTrue(q.grade("yes", [], ["one", "two"])["grounded"])

    def test_protocol_shape(self):
        seen = set()
        for i in range(4):
            docs = {}
            for part, questions in handover(i):
                self.assertEqual(len(part), 5)
                self.assertEqual(len(questions), 4)
                docs.update({d.key: d.text for d in part})
                for q in questions:
                    seen.add(q.key)
                    self.assertEqual(q.gold == "UNKNOWN", not q.evidence)
                    for key, text in q.evidence:
                        self.assertIn(text, docs[key])
        self.assertEqual(len(seen), 48)

    def test_public_long_material(self):
        rows = select_lme()
        self.assertEqual(len(rows), 20)
        for i, row in enumerate(rows):
            docs, (question,) = long_case(row)
            self.assertEqual(len(docs), len(row["haystack_sessions"]))
            self.assertEqual(question.kind == "abstention", i % 5 == 4)
            for d in docs:
                self.assertNotIn('"has_answer":', d.text)
            for k, line in question.evidence:
                self.assertIn(line, docs[int(k[1:]) - 1].text)

    def test_json_port(self):
        c = Cook(self.base)
        for p in ["../bad.md", "dir/../bad.md", "/bad.md", "abc.txt", "./file", None]:
            self.assertFalse(c.apply({"file": p, "body": "hey"}, True))
        self.assertTrue(c.apply({"file": "facts.md", "body": "one one"}, False))
        self.assertFalse(c.apply({"file": "facts.md", "old": "one", "new": "two"}, False))
        self.assertEqual(c.read("facts"), "one one")

    def test_mem0_rejects_non_object_facts_once_without_repair(self):
        from .learned import Mem

        mem = object.__new__(Mem)
        doc = Doc("S01", "example", "source text")
        for items in (["a"], [{"text": "ok"}, "bad"], ["s"] * 8):
            fake = Fake({"memory": items})

            class Adapter:
                def add(self, *args, **kwargs):
                    raw = mem.generate_response([], {"type": "json_object"})
                    self.raw = raw
                    return [x.get("text") for x in items]

            mem.db = Adapter()
            out = mem.add(doc, fake)
            self.assertEqual(out, {"valid": False, "stored": 0, "reason": "string_memory_item"})
            self.assertEqual(mem.db.raw, packet({"memory": items}))
            self.assertEqual(len(fake.receipts), 1)
        with (
            patch.object(mem.db, "add", side_effect=AttributeError("unexpected")),
            self.assertRaises(AttributeError),
        ):
            mem.add(doc, Fake())

    def test_metering(self):
        d = dict(
            id="sample",
            model=MODEL,
            choices=[dict(finish_reason="stop")],
            usage=dict(
                prompt_tokens=9,
                completion_tokens=4,
                total_tokens=13,
                cost=0,
                completion_tokens_details={"reasoning_tokens": 3},
                prompt_tokens_details={"cached_tokens": 4},
                opencode=dict(billing_source="go", list_cost=0.2, allowance=0.1),
            ),
        )
        r = receipt(d)
        self.assertEqual(r["input"] + r["output"], 13)
        for field, bad in (("cost", 0.1), ("total_tokens", 20)):
            with patch.dict(d["usage"], {field: bad}), self.assertRaises(RuntimeError):
                receipt(d)
        d["usage"]["opencode"]["billing_source"] = "other"
        with self.assertRaises(RuntimeError):
            receipt(d)

    def test_malformed_not_unknown(self):
        item = Question("x", "abstention", "test", "UNKNOWN", ())
        row, _ = solve(Store("none", self.base), "x", 12000, item=item, meter=Fake({}))
        self.assertFalse(row["correct"])

    def test_control_chain_preserves_exact_observations_and_feedback(self):
        from dataclasses import asdict
        from .audit import donor_returns, timeout_text
        from .meter import save

        db = Database(upstream())
        self.addCleanup(db.close)
        db.task.instances[0].update(answer="99", answer_type="integer")
        query = db.task.build_current_query()
        m = Fake({"action": "QUERY", "content": "SELECT 1"}, {"action": "ANSWER", "content": "98"})
        with patch.object(db.task, "_execute_sql", return_value="ERROR: query exceeded 10s timeout"):
            row, d = solve(Store("none", self.base), "x", 12000, database=db, meter=m)
        row["type"] = "answer"
        feedback = d.body.split("FEEDBACK:\n")[-1]
        for i, raw in enumerate(
            ({"action": "QUERY", "content": "SELECT 1"}, {"action": "ANSWER", "content": "98"})
        ):
            row["receipts"][i]["key"] = str(i)
            save(self.base / "private" / f"{i}.json", {"content": packet(raw)})
        f = self.base / "donors/1.json"
        save(f, asdict(d))
        self.assertEqual(donor_returns(row, self.base, query.prompt, feedback), [timeout_text(1)])
        for needle in ("SELECT 1", "exceeded", "queries used", "98", "Correct answer"):
            self.assertIn(needle, d.body)
            save(f, dict(asdict(d), body=d.body.replace(needle, "corrupt")))
            with self.assertRaises(AssertionError):
                donor_returns(row, self.base, query.prompt, feedback)

    def test_sql_semantics(self):
        types = upstream()
        for n in (0, 1, 14, 15):
            db = Database(types)
            self.addCleanup(db.close)
            db.task.instances[0].update(answer="99", answer_type="integer", sql="HIDDEN GOLD SQL")
            m = Fake(
                *([{"action": "QUERY", "content": "SELECT 1"}] * n), {"action": "ANSWER", "content": "99"}
            )
            rec, doc = solve(Store("none", self.base), "x", 12000, database=db, meter=m)
            self.assertEqual((n, n, True), (rec["queries"], rec["regret"], rec["correct"]))
            self.assertNotIn("HIDDEN GOLD SQL", doc.text + "".join(m.inputs))
        db = Database(types)
        self.addCleanup(db.close)
        db.task.instances[0].update(answer="99", answer_type="integer", sql="HIDDEN GOLD SQL")
        m = Fake(
            {"action": "QUERY", "content": "PRAGMA table_list"},
            {
                "action": "QUERY",
                "content": "SELECT 1 FROM (WITH RECURSIVE c(x) AS (VALUES(0) UNION ALL SELECT x+1 FROM c WHERE x<65) SELECT * FROM c)",
            },
            {"action": "ANSWER", "content": "98"},
        )
        rec, doc = solve(Store("none", self.base), "x", 12000, database=db, meter=m)
        self.assertEqual((2, 15, False), (rec["queries"], rec["regret"], rec["correct"]))
        self.assertIn("showing first 50 rows", doc.text)
        self.assertIn("Correct answer: 99", doc.text)
        self.assertNotIn("HIDDEN GOLD SQL", doc.text + "".join(m.inputs))
        self.assertNotIn("Correct answer", "".join(m.inputs))
        self.assertIn("sqlite_schema", doc.text)
        m = Fake({"action": "ANSWER", "content": "99"}, time=60001)
        rec, _ = solve(Store("none", self.base), "x", 12000, database=db, meter=m)
        self.assertEqual("timeout", rec["failure"])
        self.assertEqual(15, rec["regret"])

    def test_separated_starts_and_cooldown(self):
        from . import meter

        clock = [0.0]

        def wait(seconds):
            clock[0] += seconds

        with patch.object(meter, "T0", lambda: clock[0]), patch.object(meter.time, "sleep", wait):
            pace = meter.Pace(gap=2.1)
            for _ in range(7):
                before = clock[0]
                pace.wait()
                self.assertGreaterEqual(clock[0] - before, 2.099 if before else 0)
            before = clock[0]
            pace.defer(19)
            pace.wait()
            self.assertGreaterEqual(clock[0] - before, 18.99)
