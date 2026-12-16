"""On-demand, source-grounded project INDEX. Current public work is used only as a search query."""

from collections import Counter, defaultdict
from dataclasses import dataclass
import csv
import io
import json
import math
import re
import unicodedata

from source_wiki import CATALOG, CATALOG_LINK, source_files

# These are view settings. All sources remain in the original, searchable catalog.
VIEW_CHARACTERS = 3000
VIEW_ROWS = 9
WORD = re.compile(r"[^\W_]+(?:[-_./][^\W_]+)*", re.UNICODE)
CJK = re.compile(r"[\u3400-\u9fff]+")
STOP = set("a an and are as at be by for from has have if in into is it of on or that the their this to was were which will with".split())


def terms(text):
    text=unicodedata.normalize("NFKC", text).casefold()
    result=set()
    for match in WORD.finditer(text):
        word=match[0].strip("-_./")
        if word and word not in STOP:
            result.add(word)
        for part in re.split(r"[-_./]",word):
            if len(part)>1 and part not in STOP:
                result.add(part)
                if len(part)>4 and part.endswith("s"):
                    result.add(part[:-1])
    for group in CJK.findall(text):
        result.update(group[i:i+2] for i in range(len(group)-1))
    return result


def compact(text):
    return " ".join(text.split())


def js(value):
    return json.dumps(value,ensure_ascii=False,separators=(",",":"),allow_nan=False)


def pointer(part):
    return str(part).replace("~","~0").replace("/","~1")


def decode(text):
    clean=text.lstrip()
    if clean.startswith(("{","[")):
        try:
            return json.loads(text)
        except ValueError:
            pass
    return None


def csv_rows(text):
    lines=text.splitlines()
    if len(lines)<2 or "," not in lines[0]:
        return None
    try:
        rows=list(csv.reader(io.StringIO(text),strict=True))
    except csv.Error:
        return None
    heads=rows[0]
    if len(heads)<2 or len(set(heads))!=len(heads) or not all(h.strip() for h in heads):
        return None
    if any(len(r)!=len(heads) for r in rows[1:]):
        return None
    return [list(zip(heads,r)) for r in rows[1:]]


def units(text):
    """Natural display units for a paragraph or unusually long record; no source truncation."""
    if len(text)<550:
        return [text]
    sentences=re.split(r"(?<=[.!?;。！？；])\s+|(?<=[。！？；])",text)
    lines=[]
    for sentence in sentences:
        if len(sentence)<=550:
            if sentence:
                lines.append(sentence)
        else:
            words=sentence.split()
            lines.extend(" ".join(words[i:i+44]) for i in range(0,len(words),44))
    return lines


def fragments(text):
    """Yield (source locator, display text), retaining record fields and local context."""
    def string(content,path,context=""):
        inner=decode(content)
        if isinstance(inner,(dict,list)):
            yield from node(inner,path+"#json",context)
            return
        rows=csv_rows(content)
        if rows is not None:
            for n,pairs in enumerate(rows,2):
                row=" | ".join(f"{k}={v}" for k,v in pairs)
                for part in units(row):
                    yield f"{path}:row{n}", compact((context+" "+part).strip())
            return
        # Markdown headings follow the text they introduce; consecutive prose lines
        # remain together, while individual bullets and table lines are addressable.
        heading=""
        group=[]
        start=None
        lines=content.splitlines()
        def flush():
            if group:
                for part in units(compact(" ".join(group))):
                    yield f"{path}:L{start}", compact(" ".join([context,heading,part]))
        for n,line in enumerate(lines,1):
            clean=line.strip()
            heading_line=re.match(r"^#{1,6}\s+(.+)",clean)
            bullet=bool(re.match(r"^(?:[-*+]\s|\d+[.)]\s|\|)",clean))
            if not clean or heading_line or bullet:
                yield from flush()
                group=[]; start=None
            if heading_line:
                heading=heading_line[1]
            elif clean:
                if start is None:
                    start=n
                group.append(clean)
                if bullet:
                    yield from flush()
                    group=[]; start=None
        yield from flush()
        if heading and not any(not l.lstrip().startswith("#") and l.strip() for l in lines):
            yield f"{path}:L1",compact(f"{context} {heading}")

    def node(obj,path,context):
        if isinstance(obj,dict):
            fields=[]; nested=[]
            for k,v in obj.items():
                if isinstance(v,(dict,list)) or (isinstance(v,str) and
                    (len(v)>160 or "\n" in v or isinstance(decode(v),(dict,list)))):
                    nested.append((k,v))
                else:
                    fields.append(f"{k}={js(v)}")
            if fields:
                for part in units(" | ".join(fields)):
                    yield path,compact(f"{context} {part}")
            # Carry the closest short identifiers across nesting without copying whole documents.
            local="; ".join(fields) if nested and len("; ".join(fields))<=120 else ""
            next_context=compact(f"{context} {local}") if local else context
            for k,v in nested:
                yield from node(v,path+"/"+pointer(k),next_context)
        elif isinstance(obj,list):
            for i,v in enumerate(obj):
                yield from node(v,path+"/"+str(i),context)
        elif isinstance(obj,str):
            yield from string(obj,path,context)
        else:
            yield path,compact(f"{context} {js(obj)}")
    yield from string(text,"")


@dataclass
class Fragment:
    source: str
    ordinal: int
    locator: str
    text: str
    words: set
    value_words: set


def original_fragments(memory):
    result=[]
    for number, file in source_files(memory):
        raw=file.read_bytes()
        name=file.relative_to(memory).as_posix()
        for loc,body in fragments(raw.decode("utf-8")):
            words=terms(body)
            if words:
                result.append(Fragment(name,number,loc,body,words|terms(loc),words))
    return result


def select(memory,prompt,work):
    corpus=original_fragments(memory)
    if not corpus:
        return []
    prompt_words=terms(prompt)
    query_files=set()
    duplicated={body for _,body in fragments(prompt)}
    for path in sorted(work.rglob("*")):
        if path.is_file():
            try:
                text=path.read_bytes().decode("utf-8")
            except UnicodeDecodeError:
                continue
            query_files.update(terms(path.relative_to(work).as_posix()))
            query_files.update(terms(text))
            duplicated.update(body for _,body in fragments(text))
    endings=defaultdict(list)
    for material in duplicated:
        if material:
            endings[material.rsplit(None,1)[-1]].append(material)
    def repeats_current(row):
        # Added source headings/context should not reintroduce a current file's own row.
        options=endings.get(row.text.rsplit(None,1)[-1], ())
        return any(row.text==s or row.text.endswith(" "+s) for s in options)
    eligible=[r for r in corpus if not repeats_current(r)]
    freq=Counter(word for row in eligible for word in row.words)
    n=len(eligible)
    idf={w:math.log1p((n-f+.5)/(f+.5)) for w,f in freq.items()}
    weights={w:idf[w]*(3.5 if w in prompt_words else 1.0)
             for w in (query_files|prompt_words) if w in idf}
    scored=[]
    for row in eligible:
        overlap=weights.keys() & row.words
        if not overlap:
            continue
        base=sum(weights[w]*(1 if w in row.value_words else .45) for w in sorted(overlap))
        numeric_context=1.12 if re.search(r"\d",row.text) else 1.0
        score=numeric_context*base/(1+math.log1p(len(row.words))/5)
        scored.append((score,row))
    if scored:
        # Exclude matches overwhelmingly explained by terms common to nearly every row.
        strongest=max(score for score,_ in scored)
        scored=[item for item in scored if item[0]>=strongest*.14]
    chosen=[]
    selected_terms=set()
    seen=set()
    per_source=Counter()
    available=VIEW_CHARACTERS
    while len(chosen)<VIEW_ROWS:
        best=None
        for base,row in scored:
            if row.text in seen or len(row.text)>available:
                continue
            # Select new query concepts without dropping conflicting prior observations.
            fresh=(row.words & weights.keys())-selected_terms
            novelty=sum(weights[w] for w in sorted(fresh))/(1+sum(weights[w] for w in sorted(row.words & weights.keys())))
            score=base*(.70+.30*novelty)/(1+.16*per_source[row.source])
            candidate=(score,row.ordinal)
            if best is None or candidate>best[0]:
                best=(candidate,row)
        if best is None:
            break
        row=best[1]
        chosen.append(row)
        seen.add(row.text)
        selected_terms.update(row.words)
        available-=len(row.text)
        per_source[row.source]+=1
    return chosen


def render(memory,prompt,work):
    chosen=select(memory,prompt,work)
    groups=defaultdict(list)
    for row in chosen:
        groups[row.source].append(row)
    out=["# Project INDEX"]
    if (memory/CATALOG).is_file():
        out.extend(["","- "+CATALOG_LINK])
    anchors=[]
    for source,rows in groups.items():
        target=source.removesuffix(".md")
        out.extend(["",f"[[{target}|Source {rows[0].ordinal}]]"])
        for row in rows:
            loc=row.locator or "/"
            out.append(f"- {loc} — {row.text}")
            anchors.append({"source_path":source,"locator":loc})
    return "\n".join(out)+"\n",anchors
