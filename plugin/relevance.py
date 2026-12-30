"""Opt-in, query-local BM25 over the selected lines, without a stored index."""

from collections import Counter
from math import log
import re


# In ASCII the exact word rule is letters and digits. Map every other
# code point to a boundary in the same pass that folds upper case.
_ASCII = "".join(c.lower() if c.isalnum() else " " for c in map(chr, range(128)))
_WORDS = re.compile(r"[^\W_]+")
_CJK = re.compile(r"([\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff\U00020000-\U000323af]+)")


def words(text):
    """Case-folded words, plus characters and adjacent pairs in unspaced runs."""
    for i, segment in enumerate(_CJK.split(text.casefold())):
        if i % 2:
            yield from segment
            for j in range(len(segment) - 1):
                yield segment[j : j + 2]
        else:
            yield from _WORDS.findall(segment)


def anchor_starts(lower, term, whole):
    """A substring inside another word is not an anchor. CJK grams may overlap."""
    if whole and not _CJK.fullmatch(term):
        spaced = _CJK.sub(lambda match: " " * len(match[0]), lower)
        for match in _WORDS.finditer(spaced):
            if match[0] == term:
                yield match.start()
    else:
        start = lower.find(term)
        while start >= 0:
            yield start
            start = lower.find(term, start + 1)


class Relevance:
    def __init__(self, queries):
        self.terms = {q: tuple(dict.fromkeys(words(q))) for q in queries}
        if not all(self.terms.values()):
            raise ValueError("No search words. Use literal matching for punctuation.")
        self.vocabulary = {word for terms in self.terms.values() for word in terms}
        self.pair_starts = {t[0] for t in self.vocabulary if len(t) == 2 and _CJK.fullmatch(t)}
        self.frequency = Counter()
        self.count = self.total = 0
        self.prefixes = {}

    def frequencies(self, text):
        wanted = self.vocabulary
        if text.isascii():
            tokens = text.translate(_ASCII).split()
            return len(tokens), Counter(t for t in tokens if t in wanted)
        size, counts = 0, Counter()
        for i, segment in enumerate(_CJK.split(text.casefold())):
            if not segment:
                continue
            if i % 2 == 0:
                tokens = _WORDS.findall(segment)
                size += len(tokens)
                for token in tokens:
                    if token in wanted:
                        counts[token] += 1
                continue
            # One token per character and per adjacent pair. Only construct
            # a pair after a possible first character, including overlaps.
            size += 2 * len(segment) - 1
            for j, char in enumerate(segment):
                if char in wanted:
                    counts[char] += 1
                if char in self.pair_starts and j + 1 < len(segment):
                    pair = segment[j:j+2]
                    if pair in wanted:
                        counts[pair] += 1
        return size, counts

    def observe(self, text):
        """Collect the same corpus statistics regardless of other queries in the batch."""
        if not text:
            return (), {}
        size, counts = self.frequencies(text)
        if not size:
            return (), {}
        self.count += 1
        self.total += size
        if not counts:
            return (), {}
        self.frequency.update(counts.keys())
        names = [q for q, terms in self.terms.items() if any(word in counts for word in terms)]
        return names, {"_terms": counts, "_length": size}

    def retain(self, location, prefix):
        """Keep a prefix of each run of identical scoring inputs, after observing the line."""
        size, counts = location["_length"], location["_terms"]
        # Index only the last pattern for each length, not every possible
        # combination of words. Forgetting an older tie can only retain extra rows.
        previous, kept = self.prefixes.get(size, (None, 0))
        # All counts are strictly positive. Exact map equality is sufficient
        # and avoids Counter's Python loop over absent and zero counts.
        if previous is None or not dict.__eq__(counts, previous):
            kept = 0
        if kept >= prefix:
            return False
        self.prefixes[size] = counts, kept + 1
        return True

    def order(self, entries, query):
        if not entries:
            return
        weights = {word: log((self.count + 1) / (self.frequency[word] + 0.5)) for word in self.terms[query]}
        average = self.total / self.count

        def score(hit):
            counts = hit["_terms"]
            k = 1.2 * (0.25 + 0.75 * hit["_length"] / average)
            return sum(w * counts[t] * 2.2 / (counts[t] + k) for t, w in weights.items() if t in counts)

        # Stable ties retain archive and line order.
        entries.sort(key=score, reverse=True)

    def select(self, entry, query):
        hit = entry.copy()
        counts = hit.pop("_terms")
        hit.pop("_length")
        matched = [word for word in self.terms[query] if word in counts]
        hit["matched_terms"] = matched
        hit["anchor"] = min(matched, key=self.frequency.get)
        return hit
