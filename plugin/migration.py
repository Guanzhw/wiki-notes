"""Import only published content. Old directories remain usable by the old checkout."""

import shutil
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path, PureWindowsPath
from uuid import uuid4

INDEX = "objects/index"
ORIGINALS = "source-archive/originals"
CATALOG = "source-archive/catalog.md"


def native(path):
    if not isinstance(path, PureWindowsPath) or str(path).startswith(("\\\\?\\", "\\\\.\\")):
        return path
    name = str(path)
    return type(path)("\\\\?\\UNC\\" + name[2:] if name.startswith("\\\\") else "\\\\?\\" + name)


def store_file(root, data, binary):
    sub = "attachments" if binary else "pages"
    name = sub + "/" + uuid4().hex + (".bin" if binary else ".md")
    try:
        if isinstance(data, Path):
            # Keep an independent copy even if the caller later edits its file.
            shutil.copyfile(data, root / name)
        else:
            (root / name).write_bytes(data)
    except OSError:
        (root / name).unlink(missing_ok=True)
        raise
    return name


def legacy_dirs(store):
    yield "r07", store / "engines/r07/projects"
    yield "r01", store / "projects"
    for n in range(6, 1, -1):
        yield f"r0{n}", store / f"engines/r0{n}/projects"


def candidates(store, digest):
    return {
        engine: parent / digest
        for engine, parent in legacy_dirs(store)
        if (parent / digest / "sessions.sqlite3").is_file()
    }


def legacy_rows(directory):
    """Read one old head, never a session view or a deleted source label."""
    uri = (directory / "sessions.sqlite3").as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.execute("BEGIN")
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        head = db.execute("SELECT head FROM project WHERE id=1").fetchone()
        if not head:
            raise ValueError(f"Missing published head in {directory}")
        current = native(directory) / "generations" / head[0]
        if not current.is_dir():
            raise FileNotFoundError(f"Missing published directory: {current}")
        rows = []
        has_index = False
        if "objects" in tables:
            for key, kind, title, desc, rev, filename, mime, file in db.execute(
                "SELECT id,kind,title,description,revision,filename,media_type,file FROM objects ORDER BY rowid"
            ):
                if key == INDEX and not file and rev == 1:
                    continue
                has_index |= key == INDEX
                path = native(directory) / "objects" / file if file else None
                rows.append((key, kind, title, desc, rev, filename, mime, path))
        # The generated archive index is redundant. Keep hand-edited Markdown even
        # when a separate editable INDEX also exists in the objects table.
        raw = current / "INDEX.md"
        if raw.is_file():
            generated = {
                "# Project INDEX",
                "- [[source-archive/catalog|Source materials]]",
                "- [[briefs/history|Compact project history]]",
                "",
            }
            if any(line.strip() not in generated for line in raw.read_text(encoding="utf-8").splitlines()):
                if has_index:
                    rows.append(("objects/legacy-index", "page", "Legacy INDEX", "", 1, "", "", raw))
                else:
                    rows.append((INDEX, "index", "INDEX", "", 1, "", "", raw))
        labels = {}
        if "source_labels" in tables:
            labels = {
                key: (title, desc)
                for key, title, desc in db.execute("SELECT path,title,description FROM source_labels")
            }
        originals = current / ORIGINALS
        if originals.is_dir():
            for file in sorted(originals.iterdir()):
                if file.suffix.lower() == ".md" and file.is_file():
                    key = file.relative_to(current).as_posix()
                    title, desc = labels.get(key, (None, None))
                    rows.append((key, "source", title, desc or "", 1, file.name, "", file))
        # A published empty archive can be a deliberate deletion of the final source.
        # Only the initial, untouched "empty" head should defer to another library.
        return rows if rows or head[0] != "empty" else None


def select(store, digest, engine=None):
    options = candidates(store, digest)
    if engine is not None:
        if engine not in options:
            raise ValueError(f"No {engine} library for {digest}")
        return engine, legacy_rows(options[engine]) or []
    # Opening an otherwise empty R07 database must not mask a populated R01 library.
    for name, path in options.items():
        rows = legacy_rows(path)
        if rows is not None:
            return name, rows
    return None, []


def source_title(data, fallback):
    return next((s.strip().lstrip("# ") for s in data.decode().splitlines() if s.strip()), fallback)


def initialize(root, rows):
    """Build beside the destination, verify the copy, then publish in a single rename."""
    root.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root.parent) as tmp:
        stage = Path(tmp) / "new"
        (stage / "pages").mkdir(parents=True)
        (stage / "attachments").mkdir()
        with closing(sqlite3.connect(stage / "notes.sqlite3")) as db, db:
            db.executescript("""
                CREATE TABLE objects(id TEXT PRIMARY KEY, kind TEXT, title TEXT, description TEXT,
                    revision INTEGER, filename TEXT, media_type TEXT, file TEXT, auto_title INTEGER);
                CREATE TABLE observations(session TEXT, id TEXT, seen INTEGER, notified INTEGER,
                    title TEXT, PRIMARY KEY(session,id));
                CREATE TABLE state(version INTEGER);
            """)
            for key, kind, title, desc, rev, filename, mime, path in rows:
                data = path.read_bytes() if path else b""
                auto_title = title is None
                if auto_title:
                    title = source_title(data, filename)
                file = store_file(stage, data, bool(mime)) if path else ""
                if file and (stage / file).read_bytes() != data:
                    raise OSError(f"Copy differs for {key}")
                db.execute(
                    "INSERT INTO objects VALUES(?,?,?,?,?,?,?,?,?)",
                    (key, kind, title, desc, rev, filename, mime, file, auto_title),
                )
            db.execute("INSERT OR IGNORE INTO objects VALUES(?, 'index','INDEX','',1,'','','',0)", (INDEX,))
            db.execute("INSERT INTO state VALUES(?)", (int(bool(rows)),))
        try:
            stage.rename(root)
        except OSError:
            # Concurrent first opens can build the same library. Only one is published.
            if not (root / "notes.sqlite3").is_file():
                raise
            return False
    return True
