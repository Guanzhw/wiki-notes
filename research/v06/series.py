"""Trace each accepted feature to its predeclared test, implementation and result."""

import argparse
import csv
import io
import json
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[2]
STUDY = "research/v06/README.md"
RESULTS = "results/v06"
# One primary decision per patch. Additional controls, costs and rejected
# candidates are checked together by research.v06.verify.
DECISIONS = (
    "budget",
    "links",
    "cursors",
    "sections",
    "scan-b",
    "evidence-b",
    "open-a dev",
    "jump",
    "impact",
    "titles",
    "changes",
    "rank-c",
    "linked-search",
    "scope",
    "retained-b",
    "focus-window",
    "columns-a",
    "prefix-b",
    "guarded-evidence guard-cost",
    "transcript-e",
)
MANIFESTS = ("package.json", "integrations/pi/package.json")


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT).decode("utf-8").rstrip("\n")


def tagged(tag, previous):
    assert git("cat-file", "-t", tag) == "tag", tag
    assert not git("merge-base", "--is-ancestor", previous, tag)
    commit = git("rev-parse", tag + "^{commit}")
    for name in MANIFESTS:
        assert json.loads(git("show", f"{tag}:{name}"))["version"] == tag[1:], tag
    assert f"wiki-notes-{tag[1:]}.tgz" in git("show", f"{tag}:README.md")
    # The tag commit should only record the version, documentation and measurements.
    changes = set(git("diff", "--name-only", tag + "^", tag).splitlines())
    assert set(MANIFESTS) <= changes
    assert all(path.startswith(RESULTS + "/") or path in (*MANIFESTS, "README.md") for path in changes), tag
    return commit


def ledger():
    output = io.StringIO()
    write = csv.writer(output, lineterminator="\n").writerow
    write(["version", "feature", "protocol", "first_engine", "last_engine", "acceptance", "evidence"])
    previous = "v0.5.0"
    assert len(DECISIONS) == 20
    for number, names in enumerate(DECISIONS, 1):
        tag = f"v0.5.{number}"
        commit = tagged(tag, previous)
        pattern = f"^## {number:02d} "
        protocol = git("log", "--reverse", "--format=%H", "-G", pattern, "v0.5.0.." + tag, "--", STUDY)
        first = protocol.splitlines()[0]
        feature = re.search(pattern + "(.+)$", git("show", f"{first}:{STUDY}"), re.MULTILINE)[1]
        engine = git(
            "log",
            "--reverse",
            "--format=%H",
            f"{previous}..{tag}",
            "--",
            "plugin/*.py",
            ":(exclude)plugin/test*",
        ).splitlines()
        assert first != engine[0] and not git("merge-base", "--is-ancestor", first, engine[0]), tag
        assert engine[-1] != commit, tag
        paths = [f"{RESULTS}/{stem}.json" for stem in names.split()]
        for path in paths:
            assert git("rev-parse", f"{tag}:{path}") == git("hash-object", path), (tag, path)
        write([tag, feature, first, engine[0], engine[-1], commit, " ".join(paths)])
        previous = tag
    return output.getvalue()


def check_release():
    previous, tag = "v0.5.20", "v0.6.0"
    tagged(tag, previous)
    changed = git("diff", "--name-only", previous, tag, "--", "plugin", "bin", "integrations", *MANIFESTS)
    assert set(changed.splitlines()) == set(MANIFESTS), changed
    for path in MANIFESTS:
        old, new = (json.loads(git("show", f"{ref}:{path}")) for ref in (previous, tag))
        assert dict(old, version=tag[1:]) == new
    print(tag, "same runtime as", previous)


def main():
    if not __debug__:
        raise SystemExit("Verification requires assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="regenerate the accepted feature table")
    parser.add_argument("--release", action="store_true", help="also require the aggregate v0.6.0 tag")
    args = parser.parse_args()
    out = ROOT / RESULTS / "versions.csv"
    contents = ledger()
    if args.write:
        out.write_text(contents, encoding="utf8", newline="")
    assert out.read_text(encoding="utf8") == contents
    print("20 tagged feature decisions, protocol before code, evidence and package versions OK")
    if args.release:
        check_release()


if __name__ == "__main__":
    main()
