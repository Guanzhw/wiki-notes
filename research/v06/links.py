"""Four original statements compete for one link budget."""

import json
from tempfile import TemporaryDirectory
from plugin import WikiNotes


def run(capped=True):
    facts = [f"第{i}条。核对口令 {i}x{i}。" for i in range(4)]
    with TemporaryDirectory() as root:
        wiki = WikiNotes(root, "lab")
        bodies = [s.ljust(1000, "甲") for s in facts]
        refs = [wiki.request("create", kind="source", text=body)["ref"] for body in bodies]
        page = wiki.request("create", text="guide " + " ".join(f"[[{ref}]] [[{ref}]]" for ref in refs))["ref"]
        out = {}
        for cap in [None, 100] if capped else [None]:
            options = {"linked_chars": 400}
            if cap:
                options["max_link_chars"] = cap
            read = wiki.read(page, **options)
            hits = wiki.search("guide", format="passages", snippet_chars=1000, **options)["groups"][0]["hits"]
            for name, row in [("read", read), ("passages", hits[0])]:
                linked = row["linked"]
                text = "".join(child["text"] for child in linked)
                out[f"{name}-{cap or 'default'}"] = {
                    "facts": sum(fact in text for fact in facts),
                    "link_text": len(text),
                    "linked_json_chars": len(json.dumps(linked, ensure_ascii=False, separators=(",", ":"))),
                }
                assert len(text) == 400
                assert text == ("".join(s[:100] for s in bodies) if cap else bodies[0][:400])
                if cap:
                    requests = [dict(ref=child["ref"], cursor=child["next_cursor"]) for child in linked]
                    rest = wiki.read(refs=requests, max_chars=1000)
                    assert [a["text"] + b["text"] for a, b in zip(linked, rest, strict=True)] == bodies
        return out


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
