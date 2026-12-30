"""Questions may rank evidence. Literal retrieval remains a separate contract."""

import base64
from collections import Counter
import random
from itertools import product
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from integrations.mcp_server import call_tool
from plugin import WikiNotes
from plugin.relevance import Relevance, words


class Terms(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, WIKI_NOTES_STORE=str(self.root), WIKI_NOTES_PROJECT="lab"))
        self.w = WikiNotes(self.root, "lab")

    def create(self, text, **opts):
        return self.w.request("create", text=text, **opts)["ref"]

    def test_counts_and_lengths_agree_with_unicode_tokenization(self):
        rng = random.Random(10512)
        alphabet = "".join(map(chr, range(128)))
        examples = [f"Z9{c}ab_1{c}4" for c in alphabet]
        extras = "𠀋学门门门かなカタナßŋéKﬀİ가1２🕯️"
        for letters in (alphabet, extras, alphabet + extras):
            examples.extend("".join(rng.choices(letters, k=rng.randrange(512))) for _ in range(80))
        examples.extend(["中", "中中", "中中中中", "一𠀋ABC言", "言A言", "ß_İ9", "🍀", "", "  "])
        queries = ["ab 1 z9", "中中中 言", "𠀋学门", "ff İ 4", "Ab4 一"]
        engine = Relevance(queries)
        lengths, frequency = [], Counter()
        for text in examples:
            terms = list(words(text))
            if terms:
                lengths.append(len(terms))
            expected = Counter(t for t in terms if t in engine.vocabulary)
            frequency.update(expected.keys())
            names, extra = engine.observe(text)
            self.assertEqual(list(names), [q for q in queries if set(words(q)).intersection(expected)])
            self.assertEqual(extra.get("_terms", {}), expected)
            if expected:
                self.assertEqual(extra["_length"], len(terms))
            self.assertEqual((engine.total, engine.count), (sum(lengths), len(lengths)))
            self.assertEqual(engine.frequency, frequency)

    def test_literal_default_and_known_rare_evidence(self):
        for i in range(20):
            self.create(f"Build {i}. Only routine production work.")
        ref = self.create("The release uses gate Plum-3.\nProduction requires the Citrine gate.")
        query = "Which gate applies to production Citrine builds?"
        self.assertEqual(self.w.search(query), [])
        self.assertEqual(self.w.search("build"), self.w.search("build", match="literal"))
        row = self.w.search(query, match="terms")["groups"][0]["hits"][0]
        self.assertEqual(row["match_ref"], ref + "#L2")
        self.assertIn("citrine", row["matched_terms"])
        self.assertEqual(self.w.read(row["match_ref"])["text"], row["snippet"])
        with self.assertRaises(ValueError):
            self.w.search("⚠", match="terms")
        for opts in (
            dict(match="bad"),
            dict(match="terms", format="compact"),
            dict(match="terms", format="refs"),
        ):
            with self.assertRaises(ValueError):
                self.w.search(query, **opts)

    def test_terms_are_independent_across_duplicate_and_reordered_queries(self):
        for i in range(7):
            self.create(f"TRAVEL stop {i} 万年青\nnew travel {i} queue\nStop phase {i}\nremote {i}")
        queries = ["Travel to stop 2", "万年青", "remote phases", "Travel to stop 2"]
        for output, limit in product(("passages", "grouped"), (1, 3, 10)):
            args = dict(match="terms", format=output, limit=limit)
            repeated = self.w.search(queries=queries, **args)
            for q, group in zip(queries, repeated["groups"], strict=True):
                self.assertEqual(self.w.search(q, **args)["groups"][0], group)
                full = self.w.search(q, **{**args, "limit": 100})["groups"][0]["hits"]
                partial = []
                while True:
                    partial.extend(group["hits"])
                    if not group["has_more"]:
                        break
                    group = self.w.search(q, cursor=group["next_cursor"], **args)["groups"][0]
                self.assertEqual(full, partial)
            self.assertEqual(
                repeated["groups"][::-1], self.w.search(queries=queries[::-1], **args)["groups"]
            )

    def test_unicode_original_positions_not_substrings_inside_another_word(self):
        for token, spelling, prefix in [
            ("strasse", "Straße", "Xstraße"),
            ("ss", "ß", "GROSS"),
            ("port", "pOrt", "airport"),
            ("退税", "退税", "无"),
            ("β", "Β", "λβ"),
            ("2410", "2410", "x2410"),
        ]:
            start = prefix + " " + "." * 110 + " "
            text = start + spelling + " " + spelling
            ref = self.create(text)
            args = dict(match="terms", format="grouped", ref=ref)
            hit = self.w.search(token, **args)["groups"][0]["hits"][0]
            anchor = hit["anchor"]
            self.assertIn(anchor, words(spelling))
            self.assertEqual(hit["columns"][0], len(start) + spelling.casefold().index(anchor) + 1)
            short = self.w.search(token, snippet_chars=10, **args)["groups"][0]["hits"][0]
            self.assertGreater(short["snippet_offset"], 90)
            self.assertIn(spelling, short["snippet"])
            self.assertFalse(any(k.startswith("_") for k in short))

    def test_filtered_sources_transcripts_and_scope(self):
        text = "# 王府\n许可 2410.16682\n核准 2410.16682\n# 其他\n核准 2410.16682"
        raw = self.create(text, kind="source", title="论文", arxiv="2410.16682")
        self.create(text, title="干扰")
        for label, opts in [
            (
                "L3",
                dict(attachment=dict(filename="raw.txt", base64=base64.b64encode(text.encode()).decode())),
            ),
            ("search_text=L3", dict(attachment=dict(filename="scan.png", base64="AA=="), search_text=text)),
        ]:
            ref = self.w.request("create", **opts)["ref"]
            params = dict(
                query="论文 核准 2410.16682",
                match="terms",
                kind="source",
                section="王府",
                line_contains="核准",
                context_lines=1,
                ref=ref,
            )
            rows = self.w.search(**params)["groups"][0]["hits"]
            self.assertEqual([h["match_ref"] for h in rows], [ref + "#" + label])
            self.assertIn("许可", rows[0]["context"])
            self.assertEqual(
                self.w.read(rows[0]["match_ref"], delivery="text", structured=True)["text"],
                rows[0]["snippet"],
            )
        result = call_tool(
            self.root, "wiki_search", dict(query="核准", arxiv="2410.16682", match="terms", end_line=3)
        )
        self.assertEqual(result["structuredContent"]["groups"][0]["hits"][0]["match_ref"], raw + "#L3")

    def test_link_drift_and_stale_pages(self):
        src = self.create("price 43")
        rule = self.create(f"special cost [[{src}#L1]]\nother cost")
        args = dict(query="special cost", ref=rule, limit=1, match="terms", linked_chars=100)
        result = self.w.search(**args)
        self.assertEqual(result["groups"][0]["hits"][0]["linked"][0]["text"], "price 43")
        self.w.request("edit", ref=src, before="43", after="42")
        with self.assertRaisesRegex(ValueError, "Stale"):
            self.w.search(**args, cursor=result["next_cursor"])
        warning = self.w.search(**args)["groups"][0]["hits"][0]["linked"][0]
        self.assertEqual(warning["reason"], "changed_citation")
        self.assertNotIn("text", warning)
