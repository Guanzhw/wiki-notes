"""Post-hoc format diagnostics only. No original model request, answer or score is changed."""

import re
from decimal import Decimal

NUMBERS = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty".split()
BASES = {
    "day": ("day", 1),
    "week": ("day", 7),
    "month": ("month", 1),
    "year": ("month", 12),
    "hour": ("hour", 1),
    "mile": ("mile", 1),
    "inch": ("inch", 1),
    "dollar": ("dollar", 1),
}
UNITS = {k: v for k, v in BASES.items()}
UNITS.update({k + ("es" if k == "inch" else "s"): v for k, v in BASES.items()})
UNITS.update({"usd": BASES["dollar"], "$": BASES["dollar"]})
FORM = re.compile(
    r"(?P<currency>\$?)\s*(?P<value>[+-]?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?|"
    + "|".join(NUMBERS)
    + r")(?:(?:\s*-\s*|\s+)(?P<unit>[a-z]+))?"
)
APPROX = re.compile(r"^(?:about|approximately|roughly)\s+")


def clean(s):
    return " ".join(str(s).strip(' \t\n."*').casefold().split())


def parse(s):
    m = FORM.fullmatch(clean(s))
    if not m:
        return None
    raw = m["value"]
    n = Decimal(NUMBERS.index(raw)) if raw in NUMBERS else Decimal(raw.replace(",", ""))
    if m["currency"] and m["unit"]:
        return None
    label = m["unit"] or m["currency"]
    if label and label not in UNITS:
        return None
    return n, UNITS.get(label)


def equivalent(x, y):
    a, u = x
    b, v = y
    if not u or not v:
        return not u and not v and a == b
    return u[0] == v[0] and a * u[1] == b * v[1]


def classify(question, gold, answer):
    """Only applied to previously wrong, submitted, answerable questions."""
    text = clean(answer)
    approx = bool(APPROX.match(text))
    target, actual = parse(gold), parse(APPROX.sub("", text))
    if not target or not actual:
        return "other"
    prompted = re.search(r"\bhow many\s+([a-z]+)\b", clean(question))
    label = UNITS.get(prompted[1]) if prompted else None
    expected, supplied = target, actual
    if label:
        expected = target[0], target[1] or label
        supplied = actual[0], actual[1] or label
    if equivalent(expected, supplied):
        if approx:
            return "approximate"
        return "question_unit" if target[1] != actual[1] and None in (target[1], actual[1]) else "equivalent"
    if not supplied[1] and target[1] and target[0] == actual[0]:
        return "approximate" if approx else "implicit"
    return "other"
