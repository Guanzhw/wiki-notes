"""Explicit live entry point for the two revised candidates. Keep both frozen scripts intact."""
import argparse
import os
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from research.v04.recovery import measure
from research.v04.sequence import run


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("arm", choices=("F", "G"))
    parser.add_argument("commit")
    parser.add_argument("output", type=Path)
    parser.add_argument("--recovery", action="store_true", help="run the six independent recovery tasks")
    parser.add_argument("--live", action="store_true", required=True)
    args = parser.parse_args()
    if args.recovery:
        binary = os.environ.get("PI_BIN", "pi")
        assert subprocess.check_output([binary, "--version"], text=True).strip() == "1.7.0"
        measure(args.arm, args.commit, args.output.resolve(), binary)
    else:
        run(args.commit, args.output.resolve(), args.arm)
