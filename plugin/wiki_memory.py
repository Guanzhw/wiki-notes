"""A host-independent interface to frozen local wiki-notes engines."""
import argparse
import base64
import builtins
import contextlib
from functools import lru_cache
import hashlib
import importlib.util
import json
import os
import re
from pathlib import Path, PurePosixPath, PureWindowsPath
import shutil
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
from urllib.parse import quote, unquote
from uuid import uuid4

ENGINES_DIR = Path(__file__).resolve().parent / "engines"
PROJECT_INDEX = "10-Projects/evaluation/INDEX.md"
GARDENER_REF = "wiki-notes://guides/gardener"
DEFAULT_ENGINE = "r07"
ENGINES = ("r01", "r02", "r03", "r04", "r05", "r06", "r07")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def _save_bytes(path, data):
    if path.is_file() and path.read_bytes() == data:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    staged = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with staged:
            staged.write(data)
        # Windows requires the temporary handle to be closed before replacement.
        os.replace(staged.name, path)
    finally:
        Path(staged.name).unlink(missing_ok=True)


def _archive_directory(directory):
    # Digest-based filenames can exceed MAX_PATH even in a short user profile.
    # Extended paths apply only to native filesystem I/O; references stay logical.
    if isinstance(directory, PureWindowsPath):
        name = str(directory)
        if name.startswith(("\\\\?\\", "\\\\.\\")):
            return directory
        if name.startswith("\\\\"):
            return type(directory)("\\\\?\\UNC\\" + name[2:])
        return type(directory)("\\\\?\\" + name)
    return directory


def load_engine(relative, **dependencies):
    # Resolve the candidate's top-level imports privately, without changing host modules.
    path = ENGINES_DIR / relative
    source = path.read_bytes()
    name = "_wiki_notes_" + path.stem
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    if dependencies:
        def resolve(target, globals=None, locals=None, fromlist=(), level=0):
            if level == 0 and target in dependencies:
                return dependencies[target]
            return builtins.__import__(target, globals, locals, fromlist, level)
        module.__dict__["__builtins__"] = {**vars(builtins), "__import__": resolve}
    sys.modules[name] = module  # dataclasses resolves annotations through the defining module
    exec(compile(source, str(path), "exec"), module.__dict__)
    return module


_archive = load_engine("source_wiki.py")
# Keep the frozen archive format and plug in the host's atomic file writer.
_archive.save = _save_bytes
_evidence = load_engine("evidence.py", source_wiki=_archive)


@lru_cache(maxsize=1)
def compact_engine():
    return load_engine("compact.py", source_wiki=_archive, evidence=_evidence)


@lru_cache(maxsize=1)
def adaptive_engine():
    return load_engine("adaptive.py", compact=compact_engine(),
                       source_wiki=_archive, evidence=_evidence)


@lru_cache(maxsize=1)
def record_engine():
    # The frozen script prepends its sibling imports to sys.path. Keep that list local
    # to the script; load_frozen already supplies the exact two dependencies.
    return load_engine("records.py", source_wiki=_archive,
                       evidence=_evidence, sys=SimpleNamespace(path=[]))


@lru_cache(maxsize=1)
def ref_engine():
    return load_engine("refs.py", source_wiki=_archive,
                       evidence=_evidence, sys=SimpleNamespace(path=[]))


@lru_cache(maxsize=1)
def first_engine():
    return load_engine("first.py", source_wiki=_archive,
                       evidence=_evidence, sys=SimpleNamespace(path=[]))


def logical(name):
    path = PureWindowsPath(name)
    if path.anchor or "\x00" in name:
        raise ValueError("Expected a project-relative logical file name")
    parts = []
    for part in path.parts:
        if part == "..":
            if not parts:
                raise ValueError("Reference leaves the project")
            parts.pop()
        elif PureWindowsPath(part).drive:
            raise ValueError("Expected a project-relative logical file name")
        else:
            parts.append(part)
    if not parts:
        raise ValueError("Expected a file reference")
    return PurePosixPath(*parts)


def clone_file(src, dest):
    # The archive publishes changed files with os.replace, so old snapshots stay immutable.
    try:
        return os.link(src, dest)
    except OSError:
        return shutil.copyfile(src, dest)


class WikiNotes:
    """A host binds one local root and a logical project. Sessions pin immutable views."""

    def __init__(self, store, project, *, engine=None, project_digest=None):
        if not isinstance(project, str) or not project:
            raise ValueError("A project key is required")
        root = Path(store).resolve()
        digest = sha(project.encode("utf-8")) if project_digest is None else project_digest
        if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            raise ValueError("Invalid project address")
        project_dir = Path("projects") / digest
        if engine is None:
            legacy_db = root / project_dir / "sessions.sqlite3"
            default_db = root / "engines" / DEFAULT_ENGINE / project_dir / "sessions.sqlite3"
            engine = "r01" if legacy_db.is_file() and not default_db.is_file() else DEFAULT_ENGINE
        if engine not in ENGINES:
            raise ValueError("Unknown wiki-notes engine")
        self._engine = engine
        self._compact = compact_engine() if engine == "r02" else None
        self._adaptive = adaptive_engine() if engine in ("r03","r04","r07") else None
        self._records = record_engine() if engine == "r05" else None
        self._refs = ref_engine() if engine == "r06" else None
        self._first = first_engine() if engine == "r07" else None
        if engine != "r01":
            root = root / "engines" / engine
        project_directory = root / project_dir
        self.db = project_directory / "sessions.sqlite3"
        self.root = _archive_directory(project_directory)
        self.generations = self.root / "generations"
        self.generations.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS project (id INTEGER PRIMARY KEY, head TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS views (session TEXT PRIMARY KEY, generation TEXT NOT NULL, view TEXT NOT NULL)")
            if not db.execute("SELECT head FROM project WHERE id=1").fetchone():
                empty = self.generations / "empty"
                empty.mkdir(exist_ok=True)
                _archive.save(empty / "INDEX.md", b"# Project INDEX\n")
                db.execute("INSERT INTO project VALUES(1,'empty')")

    @contextlib.contextmanager
    def connection(self):
        with contextlib.closing(sqlite3.connect(self.db, timeout=30)) as db, db:
            yield db

    def _snapshot(self, session=None):
        with self.connection() as db:
            if session is None:
                name, = db.execute("SELECT head FROM project WHERE id=1").fetchone()
                return self.generations / name, None
            state = db.execute("SELECT generation,view FROM views WHERE session=?", (session,)).fetchone()
            if state is None:
                raise ValueError("Prepare this project session first")
            return self.generations / state[0], state[1]

    def ingest(self, source, *, title=None, description=None):
        """Archive one completed UTF-8 observation, preserving its exact input bytes."""
        if not isinstance(source, bytes):
            raise TypeError("ingest expects original UTF-8 bytes")
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            head, = db.execute("SELECT head FROM project WHERE id=1").fetchone()
            with tempfile.TemporaryDirectory(prefix=".ingest-", dir=self.root) as tmp:
                pending = Path(tmp) / "memory"
                shutil.copytree(self.generations / head, pending, copy_function=clone_file)
                archived = _archive.Archive(pending, source, ("INDEX.md", PROJECT_INDEX))
                if self._compact is not None:
                    self._compact.Book(pending).write_pages(pending, ("INDEX.md", PROJECT_INDEX))
                receipt = archived.receipt()
                if archived.created:
                    new_head = uuid4().hex
                    pending.rename(self.generations / new_head)
                    db.execute("UPDATE project SET head=? WHERE id=1", (new_head,))
                if title is not None or description is not None:
                    db.execute("""CREATE TABLE IF NOT EXISTS source_labels
                        (path TEXT PRIMARY KEY, title TEXT, description TEXT)""")
                    db.execute("""INSERT INTO source_labels VALUES (?,?,?) ON CONFLICT(path) DO UPDATE SET
                        title=coalesce(excluded.title,title),description=coalesce(excluded.description,description)""",
                               (receipt["source_path"], title, description))
                return receipt

    def source_labels(self):
        with self.connection() as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='source_labels'").fetchone():
                return {}
            return {path: (title, description) for path, title, description in
                    db.execute("SELECT path,title,description FROM source_labels")}

    def _session_tree(self, memory, files):
        with tempfile.TemporaryDirectory(prefix=".reading-", dir=self.root) as directory:
            shadow = Path(directory) / "memory"
            shutil.copytree(memory, shadow, copy_function=clone_file)
            for name, body in files.items():
                _archive.save(shadow / name, body)
            generation = "view-" + uuid4().hex
            shadow.rename(self.generations / generation)
        return generation

    def _reading_view(self, memory, prompt, work):
        if self._refs is not None:
            files, records = self._refs.project(memory, work)
            # R01 ranks the persistent originals before the reader sees substitutions.
            view, anchors = _evidence.render(memory, prompt, work)
            if not files:
                return memory.name, view, anchors, {"branch":"r01", "records":records}
            for name, body in files.items():
                path = memory / name
                if name not in records and path.exists() and path.read_bytes() != body:
                    raise ValueError("a derived reference path collides with existing data")
            # Only the root index is injected on the frozen R01 path.
            files["INDEX.md"] = view.encode("utf-8")
            generation = self._session_tree(memory, files)
            return generation, view, anchors, {"branch":"refs", "records":records}
        if self._records is not None:
            view, pages, anchors, coverage = self._records.render(memory, prompt, work)
            for name in ("INDEX.md", PROJECT_INDEX):
                pages[name] = view.encode("utf-8")
            generation = self._session_tree(memory, pages)
            return generation, view, anchors, {"coverage":coverage}
        if self._adaptive is not None:
            book = self._adaptive.Book(memory)
            matched = self._adaptive.reused(book, work)
            if matched:
                # Only this session sees the temporary catalog, reading pages, attachments
                # and both INDEX files. Never publish the reading tree as the project's head.
                with tempfile.TemporaryDirectory(prefix=".reading-",dir=self.root) as directory:
                    shadow = Path(directory) / "memory"
                    shutil.copytree(memory, shadow, copy_function=clone_file)
                    if self._engine == "r04":
                        # Match the selective adapter's R02 staging and fresh-book read.
                        book.write_pages(shadow, ("INDEX.md", PROJECT_INDEX))
                        view, anchors, coverage = self._adaptive.Book(shadow).render(shadow, prompt, work)
                        branch = "r02"
                    else:
                        self._adaptive.bind(book, shadow, ("INDEX.md", PROJECT_INDEX), matched)
                        view, anchors, coverage = self._adaptive.render(book, shadow, prompt, work)
                        branch = "shared_large_attachment"
                    for key in ("INDEX.md", PROJECT_INDEX):
                        _archive.save(shadow / key, view.encode("utf-8"))
                    generation = "view-" + uuid4().hex
                    shadow.rename(self.generations / generation)
                return generation, view, anchors, {"branch":branch, "matched":matched, "coverage":coverage}
            view, anchors = _evidence.render(memory,prompt,work)
            extra = {"branch":"r01","matched":matched}
            if self._first is not None:
                opening = self._first.project(memory, work, view)
                if opening is not None:
                    view, anchors = opening
                    extra["first_wiki"] = {"sources":len(anchors)}
            return memory.name, view, anchors, extra
        if self._compact is not None:
            view, anchors, coverage = self._compact.Book(memory).render(memory,prompt,work)
            return memory.name, view, anchors, {"coverage":coverage}
        view, anchors = _evidence.render(memory,prompt,work)
        return memory.name, view, anchors, {}

    def _render(self, memory, prompt, public_inputs=None):
        with tempfile.TemporaryDirectory(prefix="wiki-public-") as tmp:
            work = Path(tmp)
            for name, value in (public_inputs or {}).items():
                rel = logical(name)
                if (work / rel).exists():
                    raise ValueError("Duplicate public input path")
                path = work / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(value.encode("utf-8") if isinstance(value, str) else value)
            generation, view, anchors, extra = self._reading_view(memory, prompt, work)
        # The frozen host first wrote the rendered bytes, then read them with universal
        # newlines for both prompt injection and file tools. R02 can inline raw CRLF.
        visible = view.replace("\r\n", "\n").replace("\r", "\n")
        return generation, visible, anchors, extra

    def prepare(self, session, prompt, public_inputs=None, navigation=""):
        """Pin a project snapshot and return the exact index and anchors for a fresh task."""
        if not isinstance(session, str) or not session or not isinstance(prompt, str):
            raise ValueError("A session key and task prompt are required")
        memory, _ = self._snapshot()
        generation, visible, anchors, extra = self._render(memory, prompt, public_inputs)
        visible += navigation
        with self.connection() as db:
            db.execute("INSERT INTO views VALUES(?,?,?) ON CONFLICT(session) DO UPDATE SET "
                       "generation=excluded.generation,view=excluded.view", (session,generation,visible))
        return {"index":visible, "anchors":anchors, **extra}

    def shared_index(self, prompt):
        memory, _ = self._snapshot()
        # Some engines generate prompt-specific pages as well as the INDEX. Reuse
        # the whole tree for identical inputs, even when a page is not in the INDEX.
        derived_key = f"shared-{memory.name}-task-{sha(prompt.encode())}"
        with self.connection() as db:
            cached = db.execute("SELECT view FROM views WHERE session=?", (derived_key,)).fetchone()
            if cached:
                return derived_key, cached[0]
        generation, visible, _, _ = self._render(memory, prompt)
        derived = generation != memory.name
        # Plain views can also be identical across different tasks. Bind their
        # links to the actual rendered text and immutable source generation.
        snapshot = derived_key if derived else f"shared-{generation}-index-{sha(visible.encode())}"
        with self.connection() as db:
            inserted = db.execute("INSERT OR IGNORE INTO views VALUES(?,?,?)", (snapshot, generation, visible))
        if derived and not inserted.rowcount:
            # A concurrent preparer published its equivalent tree first.
            shutil.rmtree(self.generations / generation)
        return snapshot, visible

    def _visible_body(self, memory, path, view):
        rel = path.relative_to(memory).as_posix()
        if view is not None and (rel == "INDEX.md" or self._compact is not None and rel == PROJECT_INDEX):
            return view
        return path.read_text(encoding="utf-8")

    @staticmethod
    def _reference(ref):
        is_link = ref.startswith("[[") and ref.endswith("]]")
        if is_link:
            ref = ref[2:-2].split("|",1)[0].split("#",1)[0]
        rel = logical(ref)
        if rel.parts[0] == "memory":
            rel = logical("/".join(rel.parts[1:]))
        return rel, is_link

    def delete(self, ref):
        rel, is_link = self._reference(ref)
        if is_link and rel.suffix != ".md":
            rel = rel.with_name(rel.name + ".md")
        if rel.parent.as_posix() != _archive.RECORDS or rel.suffix != ".md":
            raise ValueError("Expected an original source reference")
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            head, = db.execute("SELECT head FROM project WHERE id=1").fetchone()
            current = self.generations / head
            if not (current / rel).is_file():
                return {"deleted": False, "source_path": rel.as_posix()}
            with tempfile.TemporaryDirectory(dir=self.root) as tmp:
                pending = Path(tmp) / "memory"
                records = pending / _archive.RECORDS
                records.mkdir(parents=True)
                for item in (current / _archive.RECORDS).glob("*.md"):
                    if item.name != rel.name:
                        clone_file(item, records / item.name)
                remaining = next(records.glob("*.md"), None)
                if remaining:
                    _archive.Archive(pending, remaining.read_bytes(), ("INDEX.md", PROJECT_INDEX))
                else:
                    _archive.save(pending / "INDEX.md", b"# Project INDEX\n")
                if self._compact is not None:
                    self._compact.Book(pending).write_pages(pending, ("INDEX.md", PROJECT_INDEX))
                generation = uuid4().hex
                pending.rename(self.generations / generation)
                db.execute("UPDATE project SET head=? WHERE id=1", (generation,))
        return {"deleted": True, "source_path": rel.as_posix()}

    def read(self, ref, session=None):
        memory, view = self._snapshot(session)
        rel, is_link = self._reference(ref)
        path = memory / rel
        if path.suffix != ".md" and not path.is_file():
            path = Path(str(path) + ".md")
        if not path.is_file():
            raise ValueError("Unknown file reference")
        return self._visible_body(memory,path,view)

    def list_files(self, session=None):
        memory, _ = self._snapshot(session)
        return [p.relative_to(memory).as_posix() for p in sorted(memory.rglob("*")) if p.is_file()]

    def documents(self, session=None):
        memory, view = self._snapshot(session)
        for path in sorted(memory.rglob("*")):
            if path.is_file():
                rel = path.relative_to(memory).as_posix()
                yield rel, self._visible_body(memory, path, view)

    def search(self, query, session=None):
        folded = query.casefold()
        hits = []
        for rel, body in self.documents(session):
            hits.extend([rel, n, line] for n, line in enumerate(body.splitlines(), 1) if folded in line.casefold())
        return hits


def public_value(value):
    if isinstance(value, str):
        return value.encode("utf-8")
    if isinstance(value, dict) and set(value) == {"base64"}:
        return base64.b64decode(value["base64"], validate=True)
    raise ValueError("A public input must be UTF-8 text or an object containing base64")


def dispatch(project, req):
    op = req["op"]
    if op == "ingest":
        return project.ingest(public_value(req["source"]))
    if op == "prepare":
        files = {k:public_value(v) for k,v in req.get("public_inputs",{}).items()}
        return project.prepare(req["session"], req["prompt"], files)
    if op == "delete":
        return project.delete(req["ref"])
    if op == "read":
        return project.read(req["ref"], req.get("session"))
    if op == "search":
        return project.search(req["query"], req.get("session"))
    if op == "list":
        return project.list_files(req.get("session"))
    raise ValueError("Unknown operation")


def qualified(project, path):
    return "wiki://" + quote(project, safe="") + "/" + quote(path, safe="/")


def resolve_reference(ref):
    linked = ref.startswith("[[") and ref.endswith("]]")
    target = ref[2:-2].split("|", 1)[0].split("#", 1)[0] if linked else ref
    if not target.startswith("wiki://"):
        return None, ref, None
    name, separator, path = target[7:].partition("/")
    if not name or not separator or not path:
        raise ValueError("Expected wiki://project/path")
    path, _, snapshot = path.partition("?view=")
    path = unquote(path)
    return unquote(name), ("[[" + path + "]]" if linked else path), unquote(snapshot) or None


def open_project_memory(store, target, engine):
    # Auto-addressed repositories retain their original on-disk identity.
    digest = target.removeprefix("repo-")
    addressed = target.startswith("repo-") and len(digest) == 64 and all(c in "0123456789abcdef" for c in digest)
    return WikiNotes(store, target, engine=engine, project_digest=digest if addressed else None)


@lru_cache(maxsize=1)
def object_engine():
    return load_engine("objects.py").Objects


def project_navigation(objects, session):
    context = objects.context(session)
    heading = f"\nProject navigation: {context['index_ref']} (edit text only)."
    count, titles = objects.overview()
    if count:
        heading += f"\nDirectory preview ({count} editable pages and attachments): {', '.join(titles)}"
    heading += "\nUse wiki_list for the full directory including archived sources.\n"
    context["navigation"] = heading + context["text"] + "\n"
    return context


def directory_rows(memory, objects, paths, project):
    labels = memory.source_labels()
    for path in paths:
        if path in ("INDEX.md", PROJECT_INDEX):
            continue
        title, description = labels.get(path, (None, None))
        if path == _archive.CATALOG:
            title = "Source materials"
        yield {"ref": qualified(project, path) if project else path,
               "title": title or path, "description": description or "",
               "kind": "source" if path.startswith(_archive.RECORDS + "/") else "page"}
    yield from objects.catalog()


def scoped_links(text, project, snapshot=None):
    def link(match):
        path, suffix = match.groups()
        if path.startswith(("wiki://", "wiki-notes://")):
            return match[0]
        view = f"?view={snapshot}" if snapshot else ""
        return f"[[{qualified(project, path)}{view}{suffix}]]"

    return re.sub(r"\[\[([^#|\]\n]+)([^\]\n]*)\]\]", link, text)


def line_range(text, fragment):
    if not fragment or not re.fullmatch(r"L[1-9][0-9]*(?:-L?[1-9][0-9]*)?", fragment):
        return text
    bounds = [int(n) for n in re.findall(r"[0-9]+", fragment)]
    return "\n".join(text.splitlines()[bounds[0]-1:bounds[-1]])


def read_index(memory, objects, session, project):
    # The editable text must round-trip verbatim, even when it contains relative links.
    index = objects.read("objects/index", session)
    archive = memory.read("INDEX.md", session)
    rows = directory_rows(memory, objects, memory.list_files(session), project)
    if project:
        archive = scoped_links(archive, project, session)
    if archive.strip() != "# Project INDEX":
        index["archive_index"] = archive
    return {**index, "directory": list(rows)}


def batch_values(request, single, plural):
    values = request[plural]
    if not isinstance(values, list) or not values or not all(isinstance(v, str) for v in values):
        raise ValueError(f"Supply {plural} as a nonempty array of strings")
    if single in request:
        if not isinstance(request[single], str):
            raise ValueError(f"Expected text for {single}")
        return [request[single], *values]
    return values


def read_many(store, current, request, engine):
    refs = batch_values(request, "ref", "refs")
    args = {key: value for key, value in request.items() if key != "refs"}
    results = []
    for ref in refs:
        try:
            reply = route_request(store, current, {**args, "ref": ref}, engine=engine)
        except (ValueError, FileNotFoundError) as exc:
            results.append({"ref": ref, "error": str(exc)})
            continue
        results.append({"ref": ref, "text": reply} if isinstance(reply, str) else reply)
    return results


def search_rank(hit):
    # A repeated spelling or a case variant must not outweigh a different term.
    terms = {q.casefold() for q in hit["matched_queries"]}
    names = (hit["title"].casefold(), hit.get("filename", "").casefold())
    description = hit["description"].casefold()
    return (len(terms), any(name in terms for name in names if name),
            sum(any(term in name for name in names) for term in terms),
            sum(term in description for term in terms))


def format_search(hits, request):
    if "limit" in request:
        limit = request["limit"]
        if type(limit) is not int or limit < 1:
            raise ValueError("Expected a positive integer for limit")
        hits = hits[:limit]
    output = request.get("format", "compact")
    if output == "refs":
        return [hit["ref"] for hit in hits]
    if output == "compact":
        return [{"ref": hit["ref"], "title": hit["title"],
                 "matched_queries": hit.get("matched_queries", [])} for hit in hits]
    if output == "details":
        return hits
    raise ValueError("Expected compact, details or refs for search format")


def search_many(memory, objects, request, target):
    # Match each document once, including title and body of the same source.
    queries = batch_values(request, "query", "queries") if "queries" in request else [request["query"]]
    terms = {query: query.casefold() for query in queries}
    hits = objects.search(request, terms)
    if request.get("media_type") or request.get("kind") not in (None, "source"):
        return hits
    labels = memory.source_labels()
    for path, body in memory.documents(request.get("session")):
        source = path.startswith(_archive.RECORDS + "/")
        if path == PROJECT_INDEX or (request.get("kind") == "source" and not source):
            continue
        title, description = labels.get(path, (None, None))
        fields = [title or "", description or "", *body.splitlines()]
        match = objects.match(fields, terms)
        if not match:
            continue
        ref = qualified(target, path)
        kind = "source" if source else "page"
        if path == "INDEX.md":
            kind = "index"
            index = next((row for row in hits if row["ref"] == ref), None)
            if index:
                matched = set(index["matched_queries"]) | set(match["matched_queries"])
                index["matched_queries"] = [q for q in terms if q in matched]
                continue
        hits.append({"ref": ref, "project": target, "kind": kind, "title": title or path,
                     "description": description or "", **match})
    return hits


def shared_navigation(store, target, peers, prompt, engine):
    sections = ["\n## Shared projects"]
    for name, entry in peers.items():
        if name == target:
            continue
        purpose = entry if isinstance(entry, str) else entry["description"]
        sections.append(f"- {name} — {purpose} (project={json.dumps(name, ensure_ascii=False)})")
        if isinstance(entry, str) or entry.get("mode") != "index":
            continue
        # Prepare only this project's own view. The receiver never traverses the peer graph.
        peer = open_project_memory(store, name, engine)
        snapshot, view = peer.shared_index(prompt)
        peer_objects = object_engine()(peer, name, qualified)
        curated = project_navigation(peer_objects, snapshot)
        body = scoped_links(view + curated["navigation"], name, snapshot)
        sections.extend([f"### Shared INDEX — {name}", body])
    return "\n".join(sections) + "\n"


def route_request(store, current, request, *, peers=None, engine=None, pin_index=False):
    op = request["op"]
    if op == "read" and "refs" in request:
        return read_many(store, current, request, engine)
    if op == "read" and request.get("ref") == GARDENER_REF:
        return Path(__file__).with_name("gardener.md").read_text(encoding="utf-8")
    selected = request.get("project")
    if selected is not None and (not isinstance(selected, str) or not selected):
        raise ValueError("Expected a project name")
    request = dict(request)
    fragment = None
    if op in ("read", "edit", "delete"):
        ref = request["ref"]
        inner = ref[2:-2].split("|", 1)[0] if ref.startswith("[[") and ref.endswith("]]") else ref
        if "#" in inner:
            path, fragment = inner.split("#", 1)
            request["ref"] = "[[" + path + "]]" if ref.startswith("[[") else path
        referenced, request["ref"], snapshot = resolve_reference(request["ref"])
        if snapshot and op == "read":
            request["session"] = snapshot
        if referenced and selected and referenced != selected:
            raise ValueError("Project and source reference name different projects")
        selected = referenced or selected
    target = selected or current
    memory = open_project_memory(store, target, engine)
    if target == current and "session" not in request and request.get("default_session"):
        request["session"] = request["default_session"]
    objects = object_engine()(memory, target, qualified)
    session = request.get("session")
    if op == "create":
        if request.get("kind") == "source" and "text" in request and "attachment" not in request:
            receipt = memory.ingest(request["text"].encode("utf-8"), title=request.get("title"),
                                    description=request.get("description"))
            ref = qualified(target, receipt["source_path"])
            return {**receipt, "kind": "source", "project": target, "ref": ref, "source_ref": ref}
        return objects.create(request)
    if op == "context":
        if request.get("include_navigation"):
            return project_navigation(objects, session)
        return objects.context(session)
    if op == "delivered":
        if request["ref"] == qualified(target, "INDEX.md"):
            objects.delivered(session, "objects/index", request["revision"], "INDEX")
        elif request["ref"].startswith(qualified(target, "objects/")):
            objects.delivered(session, "objects/" + request["ref"].rsplit("/", 1)[-1],
                              request["revision"], request["title"])
        return True
    if op == "ack":
        objects.acknowledge(session, request["changes"])
        return True
    if op in ("read", "edit", "delete"):
        key = memory._reference(request["ref"])[0].as_posix()
        if key in ("INDEX", "INDEX.md", PROJECT_INDEX):
            if op == "read":
                if (pin_index and session) or fragment:
                    return line_range(memory.read("INDEX.md", session), fragment)
                return read_index(memory, objects, session, selected)
            key = "objects/index"
        if key.startswith("objects/"):
            if op == "edit":
                return objects.edit(key, request)
            if op == "delete":
                return objects.delete(key)
            return objects.read(key, session, request.get("part") or fragment, request.get("delivery"))
        if op == "edit":
            raise ValueError("Edit a wiki_create object or the editable INDEX")
    if op == "search":
        # Keep the original line-based single-query interface for existing scripts.
        formatted = "format" in request or "limit" in request
        if "queries" in request or (formatted and "query" in request):
            hits = search_many(memory, objects, request, target)
            hits.sort(key=search_rank, reverse=True)
            return format_search(hits, request)
        hits = objects.search(request)
        labels = memory.source_labels()
        if request.get("kind") or request.get("media_type") or "query" not in request:
            if request.get("kind") in (None, "source") and not request.get("media_type"):
                query = request.get("query", "").casefold()
                for path in memory.list_files(session):
                    if path.startswith(_archive.RECORDS + "/"):
                        text = memory.read(path, session)
                        title, description = labels.get(path, (None, None))
                        line = next((line for line in [title or path, description or "", path, *text.splitlines()] if query in line.casefold()), None)
                        if line is not None:
                            hits.append({"ref": qualified(target, path), "project": target, "kind": "source",
                                         "title": title or path.rsplit("/", 1)[-1], "description":description or "", "snippet": line})
            return format_search(hits, request) if formatted else hits
        if labels:
            visible = set(memory.list_files(session))
            query = request["query"].casefold()
            for path, (title, description) in labels.items():
                match = next((v for v in (title, description) if v and query in v.casefold()), None)
                if match and path in visible:
                    hits.append({"ref":qualified(target,path), "project":target, "kind":"source",
                                 "title":title or path, "description":description or "", "snippet":match})
    if op == "read" and fragment:
        return line_range(memory.read(request["ref"], session), fragment)
    if op == "prepare":
        peers = (peers or {}) if target == current else {}
        files = {k: public_value(v) for k, v in request.get("public_inputs", {}).items()}
        context = project_navigation(objects, session)
        navigation = context["navigation"]
        if peers:
            navigation += shared_navigation(store, target, peers, request["prompt"], engine)
        navigation += "\nKeep knowledge useful to future work. Skip session recaps and action logs. When a fact changes, edit the existing entry to state the current fact. Skip change notes. Delete obsolete entries. If nothing reusable changed, write nothing.\n"
        navigation += f"For a requested review or a cross-page issue encountered at work, wiki_read {GARDENER_REF}.\n"
        # The standalone JSONL CLI promises the exact opening on pinned INDEX reads.
        # Host sessions search the archive separately from their live navigation.
        result = memory.prepare(request["session"], request["prompt"], files, navigation if pin_index else "")
        if not pin_index:
            result["index"] += navigation
        for anchor in result["anchors"]:
            if "source_path" in anchor:
                anchor["source_ref"] = qualified(target, anchor["source_path"])
        return {**result, "project": target, "session": request["session"], "editable_index": context}
    result = dispatch(memory, request)
    if op in ("ingest", "delete"):
        return {**result, "source_ref": qualified(target, result["source_path"])}
    if op == "list":
        if request.get("format") == "details":
            index = {"ref": qualified(target, "INDEX.md") if selected else "INDEX.md",
                     "kind": "index", "title": "Project INDEX", "description": "Navigation and directory"}
            return [index, *directory_rows(memory, objects, result, selected)]
        legacy = [qualified(target, path) for path in result] if selected else result
        return legacy + [row["ref"] for row in objects.catalog()]
    if op == "search":
        legacy = [[qualified(target, path), line, body] for path, line, body in result] if selected else result
        return legacy + hits
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store",type=Path,required=True)
    parser.add_argument("--project",required=True)
    parser.add_argument("--engine",choices=ENGINES,
                        help="Defaults to r07 for new projects and preserves existing r01-only projects")
    opts = parser.parse_args()
    for line in sys.stdin:
        try:
            result = {"ok": True, "result": route_request(opts.store, opts.project, json.loads(line), engine=opts.engine, pin_index=True)}
        except OSError as exc:
            result = {"ok": False, "error": exc.strerror or type(exc).__name__}
        except (KeyError,ValueError,TypeError,sqlite3.Error) as exc:
            result = {"ok": False, "error": str(exc)}
        print(json.dumps(result,ensure_ascii=False),flush=True)


WikiMemory = WikiNotes  # Original public class name.

if __name__=="__main__":
    main()
