"""Preview or import the current contents of legacy wiki-notes projects."""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from integrations.bridge import store_path
from plugin.migration import candidates, initialize, legacy_dirs, native, select


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", type=Path, default=store_path(), help="Original store")
    parser.add_argument(
        "--destination", type=Path, help="Defaults to a new notes/ directory in the original store"
    )
    parser.add_argument("--from-engine", help="Select a specific old library, e.g. r01")
    parser.add_argument("--check", action="store_true", help="Inspect only, without creating files")
    args = parser.parse_args()
    store = args.store.resolve()
    target = native((args.destination or store).resolve())
    print("Source", store, "->", target / "notes")
    digests = {
        db.parent.name
        for name, folder in legacy_dirs(store)
        if args.from_engine in (None, name)
        for db in folder.glob("*/sessions.sqlite3")
    }
    if not digests:
        print("No legacy projects found in", store)
    for digest in sorted(digests):
        root = target / "notes" / digest
        if (root / "notes.sqlite3").is_file():
            print(digest, "existing project unchanged")
            continue
        name, rows = select(store, digest, args.from_engine)
        extra = set(candidates(store, digest)) - {name}
        if extra:
            print(digest, "other legacy stores left intact:", ", ".join(sorted(extra)))
        size = sum(row[-1].stat().st_size for row in rows if row[-1])
        state = "pending" if args.check else "imported" if initialize(root, rows) else "unchanged"
        print(digest, name or "empty", len(rows), "entries,", size, "bytes,", state)


if __name__ == "__main__":
    main()
