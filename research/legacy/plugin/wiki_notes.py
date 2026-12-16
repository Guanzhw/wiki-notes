"""Canonical wiki-notes API and JSONL entry point."""
if __package__:
    from .wiki_memory import GARDENER_REF, WikiNotes, main, open_project_memory, route_request
else:
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from wiki_memory import GARDENER_REF, WikiNotes, main, open_project_memory, route_request

if __name__ == "__main__":
    main()
