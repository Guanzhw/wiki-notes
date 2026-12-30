"""Describe this installation and its project binding without opening a notes database."""

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from integrations.bridge import bound_project, project_config, setting_source, settings, store_path
from plugin.migration import legacy_dirs
from plugin.store import project_digest


def checkout_commit():
    # A package installed inside another repository must not report that repository's HEAD.
    if not (ROOT / ".git").exists():
        return None
    try:
        return subprocess.check_output(
            ["git", "-C", str(ROOT), "rev-parse", "--verify", "HEAD"], stderr=subprocess.DEVNULL, text=True
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def modes(path):
    # Report routing information only. Do not dump config values or note contents.
    try:
        entries, budgets = settings(path)
    except ValueError as error:
        raise ValueError(f"{path}: {error}") from error
    return {name: entry.get("mode", "link") if isinstance(entry, dict) else "link"
            for name, entry in entries.items()}, budgets


def status(directory):
    store = store_path().resolve()
    key = bound_project(directory)
    digest = project_digest(key)
    current = store / "notes" / digest
    active = (current / "notes.sqlite3").is_file()
    legacy = {name: str((parent / digest).resolve()) for name, parent in legacy_dirs(store)
              if (parent / digest / "sessions.sqlite3").is_file()}
    user_file, local_file = store / "config.json", project_config(directory)
    (user, defaults), (local, overrides) = modes(user_file), modes(local_file)
    budgets = {"focus_chars": 0, "max_title_chars": 0} | defaults | overrides
    return {
        "runtime": {
            "scope": "doctor", "root": str(ROOT),
            "version": json.loads((ROOT / "package.json").read_text(encoding="utf-8"))["version"],
            "checkout_commit": checkout_commit(), "running_host": "not_inspected",
        },
        "store": {"path": str(store), "source": setting_source("STORE") or "default"},
        "project": {
            "key": key, "source": setting_source("PROJECT") or "auto",
            "directory": str(current.resolve()),
            **budgets,
            "state": "current" if active else "legacy_only" if legacy else "empty",
            "legacy": legacy,
        },
        "shared_projects": {
            "user_config": str(user_file) if user_file.is_file() else None,
            "project_config": str(local_file) if local_file else None,
            "user": user, "project": local,
            "effective": {name: {"source": "project" if name in local else "user", "mode": mode}
                          for name, mode in (user | local).items() if name != key},
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, default=Path.cwd(), help="Project directory (default: cwd)")
    args = parser.parse_args()
    try:
        report = status(args.project)
    except (OSError, ValueError) as error:
        parser.exit(1, f"wiki-notes doctor: {error}\n")
    sys.stdout.buffer.write((json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode())


if __name__ == "__main__":
    main()
