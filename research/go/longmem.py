"""Deterministic selection and scoring for the wiki-notes LongMemEval-S pilot."""
import hashlib
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[2]
SOURCE = "https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned/resolve/98d7416c24c778c2fee6e6f3006e7a073259d48f/longmemeval_s_cleaned.json"
SHA256 = "d6f21ea9d60a0d56f34a05b609c79c88a451d2ae03597821ea3d5a9678c3a442"
GROUPS = ("knowledge-update", "multi-session", "temporal-reasoning", "single-session-user", "abstention")
MODEL = "deepseek-v4.1-flash"


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def group(row):
    if row["question_type"] not in GROUPS[:-1]:
        return None
    if row["question_id"].endswith("_abs"):
        return "abstention"
    gold = str(row["answer"]).strip()
    if len(gold.split()) > 4 or not re.fullmatch(r"[\w '.,$-]+", gold):
        return None
    for sid, turns in zip(row["haystack_session_ids"], row["haystack_sessions"], strict=True):
        if sid in row["answer_session_ids"] and not any(t.get("has_answer") and t["role"] == "user" for t in turns):
            return None
    return row["question_type"]


def select(path, split="pilot"):
    with path.open("rb") as src:
        if hashlib.file_digest(src, "sha256").hexdigest() != SHA256:
            raise ValueError("Expected the pinned LongMemEval-S cleaned file")
    pool = sorted(json.loads(path.read_bytes()), key=lambda r: digest("wiki-notes:"+r["question_id"]))
    reserved = set()
    for part in ("pilot", "holdout"):
        selected = draw(pool, reserved)
        if part == split:
            return selected
    raise ValueError(split)


def draw(pool, reserved):
    selected = []
    for name in GROUPS:
        count = 0
        for row in pool:
            base = row["question_id"].removesuffix("_abs")
            if group(row) == name and base not in reserved:
                reserved.add(base)
                selected.append(row)
                count += 1
                if count == 4:
                    break
        if count != 4:
            raise ValueError(name)
    return selected


def materials(row):
    """Serialize all turns, strip labels and dataset IDs. Never pass annotations to the model."""
    sources, users, required = [], [], {}
    for i, (date, turns) in enumerate(zip(row["haystack_dates"], row["haystack_sessions"], strict=True), 1):
        label = f"S{i:02d}"
        title = f"{label} {date}"
        lines = [title]
        users.append(title)
        for j, turn in enumerate(turns, 1):
            body = " ".join(turn["content"].split())
            line = f"{label}/T{j:02d} {turn['role']}: {body}"
            lines.append(line)
            if turn["role"] == "user":
                users.append(line)
                if turn.get("has_answer") and group(row) != "abstention":
                    required[label] = line
        sources.append(dict(op="create", kind="source", title=title, text="\n".join(lines)))
    if group(row) != "abstention":
        assert len(required) == len(row["answer_session_ids"]) and required
    return sources, "\n".join(users), required


# Fixed before the first model run. Match the entire answer, never a substring.
VARIANTS = {
    "10 pounds": ("10", "10 lbs", "10 lb", "ten pounds"),
    "we've met up twice": ("twice", "2", "two", "2 times", "two times"),
    "every week": ("weekly", "once a week", "once per week"),
    "five": ("5", "5 tops", "five tops"),
    "3 days": ("3", "three days", "three"),
    "$0.75": ("0.75", "75 cents", "75¢"),
    "10 minutes": ("10", "ten minutes", "10 min"),
    "train": ("a train", "the train"),
    "bike": ("the bike", "bicycle", "the bicycle"),
    "4": ("four", "4 events", "four events", "4 charity events", "four charity events"),
    "the episcopal church": ("episcopal church", "an episcopal church"),
    "18": ("18 years old", "18 years", "eighteen"),
    "my sister": ("sister", "your sister"),
}


def correct(row, answer):
    def clean(text):
        return " ".join(str(text).strip(" \t\n.\"*").casefold().split())
    gold = "unknown" if group(row) == "abstention" else clean(row["answer"])
    return clean(answer) in (gold, *VARIANTS.get(gold, ()))
