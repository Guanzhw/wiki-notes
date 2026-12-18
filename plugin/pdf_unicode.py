"""Recover PDF text from local character maps without modifying the PDF."""
import re
import unicodedata
from collections import Counter


def font_key(name):
    # A PDF subset prefix and the PostScript spelling can differ from the family name.
    return re.sub(r"[\s-]", "", name.split("+")[-1]).casefold()


def glyph_map(font):
    """Invert only unambiguous entries. Some CJK radicals share a glyph with a Han character."""
    chars = {}
    for cp in font.valid_codepoints():
        gid = font.has_glyph(cp)
        if gid:
            chars.setdefault(gid, []).append(chr(cp))
    result = {}
    for gid, options in chars.items():
        if len(options) == 1:
            result[gid] = options[0]
        else:
            equivalents = {unicodedata.normalize("NFKC", c) for c in options}
            if len(equivalents) == 1:
                result[gid] = equivalents.pop()
    return result


def restore_glyphs(pdf, page, cache):
    """MuPDF marks unmapped characters as U+FFFD when CID substitution is off."""
    unknown = {(span["font"], origin): gid for span in page.get_texttrace()
               for code, gid, origin, _ in span["chars"] if code == 0xfffd}
    fonts = {}
    for xref, ext, _, name, *_ in page.get_fonts():
        if ext != "n/a" and xref:
            fonts.setdefault(font_key(name), set()).add(xref)
    lines = []
    recovered = 0
    for block in page.get_text("rawdict", flags=0)["blocks"]:
        for line in block.get("lines", []):
            text = []
            for span in line["spans"]:
                ids = fonts.get(font_key(span["font"]), set())
                for char in span["chars"]:
                    c = char["c"]
                    if c == "\ufffd" and len(ids) == 1:
                        xref, = ids
                        if xref not in cache:
                            data = page.parent.extract_font(xref)[3]
                            cache[xref] = glyph_map(pdf.Font(fontbuffer=data)) if data else {}
                        gid = unknown.get((span["font"], char["origin"]))
                        c = cache[xref].get(gid, c)
                        recovered += c != "\ufffd"
                    text.append(c)
            lines.append("".join(text))
    return "\n".join(lines), recovered


def recover(path, number, original):
    """Use MuPDF's built-in CMaps first, then the embedded font for unresolved glyphs."""
    import pymupdf

    try:
        with pymupdf.open(str(path), filetype="pdf") as doc:
            return _decode(pymupdf, doc, number, original)
    except pymupdf.mupdf.FzErrorBase as exc:
        raise ValueError("Cannot decode PDF font") from exc


def _decode(pdf, doc, number, original):
    if number and number > len(doc):
        return original, None
    selected = [number - 1] if number else range(len(doc))
    cache = {}
    parts = original.split("\f")
    # Xpdf can emit an unmapped CID 12 as a form feed inside a page. In that
    # case only the PDF's physical page boundaries are trustworthy.
    misaligned = len(parts) > len(selected)
    changed = set()
    pages = []
    for i, index in enumerate(selected):
        page = doc[index]
        text = page.get_text("text", flags=0).rstrip("\r\n")
        before = parts[i] if i < len(parts) else ""
        if misaligned:
            before = text
        if "\ufffd" in text:
            text, count = restore_glyphs(pdf, page, cache)
            if count:
                changed.add("embedded font")
            else:
                text = before
        elif misaligned:
            changed.add("physical page boundaries")
        else:
            old = Counter("".join(before.split()).replace("\ufffd", ""))
            new = Counter("".join(text.split()))
            if old <= new and any(ord(c) > 127 and c.isalpha() for c in new - old):
                changed.add("CMap")
            else:
                text = before
        pages.append(text)
    if not changed:
        return original, None
    return "\f".join(pages), " + ".join(sorted(changed))
