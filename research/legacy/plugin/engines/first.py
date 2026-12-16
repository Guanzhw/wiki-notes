"""A complete, source-linked opening INDEX when every prior observation fits."""

from dataclasses import dataclass
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "source_wiki"), str(ROOT / "evidence_wiki")]
from evidence import VIEW_CHARACTERS
from source_wiki import CATALOG_LINK, source_files, source_info


@dataclass(frozen=True)
class Opening:
    text: str
    sources: tuple

    def missing_from(self, incumbent):
        return any(original not in incumbent for _, original in self.sources)

    def anchors(self):
        return [{"source_path":path, "locator":"$",
                 "projection":"complete verbatim independent source"} for path, _ in self.sources]


def opening(memory, work):
    """Return an all-or-nothing cold-start offer based only on completed public material."""
    index = "# Project INDEX\n\n- " + CATALOG_LINK + "\n"
    sources = []
    for number, path in source_files(memory):
        raw = path.read_bytes()
        text = raw.decode()
        kind, _ = source_info(raw, number)
        if kind != "external_material":
            return None
        relative = path.relative_to(memory).as_posix()
        header = f"\n[[{relative.removesuffix('.md')}|Source {number} · complete]]\n"
        index += header + text + "\n"
        if len(index) > VIEW_CHARACTERS:
            return None
        sources.append((relative, text))
    if not sources:
        return None
    bodies = {text.encode() for _, text in sources}
    sizes = {len(body) for body in bodies}
    if any(p.stat().st_size in sizes and p.read_bytes() in bodies for p in work.rglob("*") if p.is_file()):
        return None
    return Opening(index, tuple(sources))


def project(memory, work, incumbent):
    """Public pure facade: return (new INDEX, source anchors) or None for exact R03."""
    offer = opening(memory, work)
    if offer is None or not offer.missing_from(incumbent):
        return None
    return offer.text, offer.anchors()
