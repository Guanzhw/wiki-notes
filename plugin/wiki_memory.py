"""Compatibility import for clients using the old package name."""

if not __package__:
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from plugin.wiki_notes import WikiNotes, main, route_request

__all__ = ["WikiMemory", "WikiNotes", "route_request"]
WikiMemory = WikiNotes
if __name__ == "__main__":
    main()
