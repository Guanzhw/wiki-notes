"""Freeze fresh question IDs without saving transcript text or answers."""
import json

from research.compare.cases import LME, SHA256, digest, draw, group, verify
from research.go.longmem import GROUPS


def holdout():
    verify(LME, SHA256)
    pool = sorted(json.loads(LME.read_bytes()), key=lambda r: digest("wiki-notes:" + r["question_id"]))
    reserved = set()
    for _ in range(5):
        draw(pool, reserved)
    assert len(reserved) == 100
    rows = []
    # Keep remaining unanswerable variants apart from the answerable base questions.
    for name in reversed(GROUPS):
        target = 6 if name == "abstention" else 10
        for row in pool:
            base = row["question_id"].removesuffix("_abs")
            if base not in reserved and group(row) == name:
                reserved.add(base)
                rows.append(row)
                target -= 1
                if not target:
                    break
        assert not target, name
    assert len(reserved) == 146
    return sorted(rows, key=lambda r: digest("06:" + r["question_id"]))


if __name__ == "__main__":
    print(digest("\n".join(r["question_id"] for r in holdout())))
