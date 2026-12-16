"""Choose a compact historical view only when a large attachment is actually reused."""

from collections import defaultdict
import hashlib
import json

import evidence as prior
from compact import Book, link
from source_wiki import save


def sha(data):
    return hashlib.sha256(data).hexdigest()


def reused(book,work):
    """Match exact bytes across distinct prior sources or public working inputs, without naming them."""
    history=defaultdict(set)
    lengths={}
    for doc in book.docs.values():
        if len(doc["raw"])>prior.VIEW_CHARACTERS:
            digest=doc["sha256"]
            history[digest].update(n for n,_ in doc["origins"])
            lengths[digest]=len(doc["raw"])
    for m in book.materials:
        if m.roles[0][0]=="Observation" and len(m.original)>prior.VIEW_CHARACTERS:
            history[m.digest].add(m.number)
            lengths[m.digest]=len(m.original)
    if not history:
        return {}
    current={sha(f.read_bytes()) for f in work.rglob("*") if f.is_file() and f.stat().st_size > prior.VIEW_CHARACTERS}
    return {key:{"characters":lengths[key],"distinct_sources":sorted(numbers),"also_current":key in current}
            for key,numbers in history.items() if len(numbers)>1 or key in current}


def exact(value):
    if isinstance(value,str):
        return value
    return json.dumps(value,ensure_ascii=False,separators=(",",":"),allow_nan=False)


def artifact(value):
    return json.dumps(value,ensure_ascii=False,separators=(",",":"),allow_nan=False)


def bind(book,memory,index_paths,hits):
    """Keep each source's actual inputs, filed result and any external response together."""
    docs_by_hash={d["sha256"]:code for code,d in book.docs.items()}
    next_code=len(book.docs)+1
    for m in book.materials:
        if m.roles[0][0]=="Observation" and m.digest in hits:
            code=docs_by_hash.get(m.digest)
            if code is None:
                code=f"D{next_code}"
                next_code+=1
                docs_by_hash[m.digest]=code
                book.docs[code]={"raw":m.original,"sha256":m.digest,"origins":[]}
            book.docs[code]["origins"].append((m.number,"observation"))
            m.docs=[("observation",code)]
        else:
            m.docs=[(n,c) for n,c in m.docs if book.docs[c]["sha256"] in hits]
        if m.roles[0][0]=="Submitted":
            obj=json.loads(m.original)
            m.roles=[("Submitted",artifact(obj["own_submission"]))]
            if "observed_feedback" in obj:
                m.roles.append(("Returned feedback",exact(obj["observed_feedback"])))
    book.docs={code:doc for code,doc in book.docs.items() if doc["sha256"] in hits}
    book.write_pages(memory,index_paths)
    for m in book.materials:
        original=f"[[{m.source.removesuffix('.md')}|Verbatim source]]"
        src=f"S{m.number}"
        refs=dict(m.docs)
        if m.roles[0][0]=="Observation":
            if m.digest not in hits:
                continue
            page=[f"# {src} · {m.title}","","Earlier standalone material: "+link(refs["observation"]),"",original]
        else:
            env=json.loads(m.original)
            page=[f"# {src} · {m.title}","","## Earlier request",env["past_task"],"","## Inputs for this action"]
            for name,v in env["past_inputs"].items():
                page.extend(["",name,link(refs[name]) if name in refs else exact(v)])
            page.extend(["","## Submitted artifact",artifact(env["own_submission"]),"","## External feedback"])
            page.append(exact(env["observed_feedback"]) if "observed_feedback" in env
                        else "No external feedback was recorded for this submission.")
            page.extend(["",original])
        save(memory/f"briefs/{src}.md",("\n".join(page)+"\n").encode())


def render(book,memory,prompt,work):
    text,anchors,coverage=book.render(memory,prompt,work)
    title,body=text.split("\n",1)
    return (title+"\n\nEach S page binds its earlier inputs, filed result and available external feedback. "
            "A filed result alone is not confirmation. D links stand for repeated large material.\n"+body,anchors,coverage)
