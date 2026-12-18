"""Run the same project memory engine from a local agent host or an MCP client."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from plugin.wiki_notes import route_request


def setting_source(name):
    key = "WIKI_NOTES_" + name
    if key not in os.environ:
        key = "WIKI_MEMORY_" + name
    return key if os.environ.get(key) else None


def setting(name):
    key = setting_source(name)
    return os.environ[key] if key else None


def store_path():
    override = setting("STORE")
    if override:
        return Path(override).expanduser().resolve()
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    legacy = base / "wiki-memory"
    current = base / "wiki-notes"
    return legacy if legacy.is_dir() and not current.exists() else current


def project_key(project_dir):
    explicit = setting("PROJECT")
    if explicit:
        return explicit
    directory = Path(project_dir).expanduser().resolve(strict=True)
    if not directory.is_dir():
        raise ValueError("The host project must be a directory")
    # Git worktrees refer back to a shared repository. Two unrelated clones stay separate.
    for root in (directory, *directory.parents):
        marker = root / ".git"
        if marker.is_dir():
            return os.path.normcase(str(marker.resolve()))
        if marker.is_file():
            pointer = os.fsdecode(marker.read_bytes()).strip()
            if pointer.startswith("gitdir: "):
                gitdir = (root / pointer[len("gitdir: "):]).resolve()
                common = gitdir / "commondir"
                if common.is_file():
                    gitdir = (gitdir / os.fsdecode(common.read_bytes()).strip()).resolve()
                return os.path.normcase(str(gitdir))
    return os.path.normcase(str(directory))


def bound_project(directory):
    return setting("PROJECT") or "repo-" + hashlib.sha256(project_key(directory).encode()).hexdigest()


def project_config(directory):
    directory = Path(directory).resolve()
    for root in (directory, *directory.parents):
        for name in (".wiki-notes.json", ".wiki-memory.json"):
            if (root / name).is_file():
                return root / name
        if (root / ".git").exists():
            break
    return None


def shared_entries(config):
    if config is None or not config.is_file():
        return {}
    data = json.loads(config.read_text(encoding="utf-8"))
    links = data.get("shared_projects", {}) if isinstance(data, dict) else None
    if not isinstance(links, dict):
        raise ValueError("Expected a shared_projects object")
    for name, entry in links.items():
        if not name or not (isinstance(entry, str) or
                            isinstance(entry, dict) and isinstance(entry.get("description"), str)
                            and entry.get("mode", "link") in ("link", "index")):
            raise ValueError("Expected a project description or {description, mode: link|index}")
    return links


def shared_projects(directory, store=None):
    root = store_path() if store is None else Path(store)
    return shared_entries(root / "config.json") | shared_entries(project_config(directory))


def run_request(project_dir, request):
    if not isinstance(request, dict):
        raise ValueError("Expected a JSON object")
    op = request.get("op")
    if op == "read" and "refs" not in request and not isinstance(request.get("ref"), str):
        raise ValueError("Supply ref (one string) or refs (an array of strings)")
    for field in ("text", "title", "description", "kind", "query", "media_type", "attachment_path", "before", "after", "field"):
        if field in request and not isinstance(request[field], str):
            raise ValueError(f"Expected text for {field}")
    if request.get("attachment_path") is not None and op == "create":
        import base64
        import mimetypes
        if "attachment" in request:
            raise ValueError("Supply one attachment")
        source = Path(project_dir) / request["attachment_path"]
        filename = request.get("attachment_filename") or source.name
        request = {**request, "attachment": {"filename": filename,
                   "media_type": request.get("media_type") or mimetypes.guess_type(filename)[0] or mimetypes.guess_type(source.name)[0],
                   "base64": base64.b64encode(source.read_bytes()).decode()}}
    current = bound_project(project_dir)
    store = store_path()
    peers = shared_projects(project_dir, store) if op == "prepare" else {}
    return route_request(store, current, request, peers=peers)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("transport", nargs="?", choices=("jsonl", "mcp"), default="jsonl")
    parser.add_argument("--project-dir", type=Path, default=Path.cwd())
    parser.add_argument("--image-only-media", action="store_true", help="Deliver text and images, describe other media")
    args = parser.parse_args()
    if args.transport == "mcp":
        from integrations.mcp_server import serve
        serve(args.project_dir, image_only=args.image_only_media)
        return
    for line in sys.stdin.buffer:
        try:
            result = run_request(args.project_dir, json.loads(line.decode("utf-8")))
            response = {"ok": True, "result": result}
        except OSError as exc:
            response = {"ok": False, "error": exc.strerror or type(exc).__name__}
        except (KeyError, ValueError, TypeError, sqlite3.Error) as exc:
            response = {"ok": False, "error": str(exc)}
        sys.stdout.buffer.write((json.dumps(response, ensure_ascii=False) + "\n").encode("utf-8"))
        sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
