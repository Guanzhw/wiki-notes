"""Lossless references and compact reading pages derived only from completed project sources."""

from collections import defaultdict
from dataclasses import dataclass
import hashlib
import json

from source_wiki import CATALOG, source_files, save, source_info
import evidence as prior


def h(data):
    return hashlib.sha256(data).hexdigest()


def json_text(obj):
    return json.dumps(obj,ensure_ascii=False,separators=(",",":"),allow_nan=False)


def value_text(value):
    if isinstance(value,str):
        inner=prior.decode(value)
        if isinstance(inner,(dict,list)):
            return value_text(inner)
        tab=prior.csv_rows(value)
        if tab is not None:
            names=[key for key,_ in tab[0]] if tab else []
            return "Columns "+json_text(names)+"\n"+"\n".join(json_text([v for _,v in row]) for row in tab)
        return value
    if isinstance(value,list) and value and all(isinstance(row,dict) for row in value):
        cols=list(value[0])
        if cols and all(set(row)==set(cols) for row in value):
            return "Columns "+json_text(cols)+"\n"+"\n".join(json_text([row[k] for k in cols]) for row in value)
    if isinstance(value,dict) and any(isinstance(v,(dict,list)) for v in value.values()):
        return "\n".join(k+": "+(value_text(v) if isinstance(v,(list,dict)) else json_text(v)) for k,v in value.items())
    return json_text(value)


def link(code,label=None):
    return f"[[briefs/{code}"+(f"|{label}" if label else "")+"]]"


@dataclass
class Material:
    number: int
    source: str
    digest: str
    title: str
    task: str
    roles: list
    docs: list
    original: str


class Book:
    def __init__(self,memory):
        self.materials=[]
        self.docs={}
        self.doc_keys={}
        self.repeat_keys={}
        for number, path in source_files(memory):
            raw=path.read_bytes()
            text=raw.decode()
            kind,title=source_info(raw,number)
            digest=h(raw) if kind != "own_submission" and len(text) > prior.VIEW_CHARACTERS else None
            docs=[]
            task=""
            if kind=="own_submission":
                envelope=json.loads(text)
                task=envelope["past_task"]
                roles=[("Submitted",value_text(envelope["own_submission"]))]
                self.repeat_keys[(number,"Submitted")]=json_text(envelope["own_submission"])
                if "observed_feedback" in envelope:
                    roles.append(("Returned feedback",value_text(envelope["observed_feedback"])))
                    self.repeat_keys[(number,"Returned feedback")]=json_text(envelope["observed_feedback"])
                for name,value in envelope["past_inputs"].items():
                    body=value if isinstance(value,str) else json_text(value)
                    if body not in self.doc_keys:
                        code=f"D{len(self.docs)+1}"
                        self.doc_keys[body]=code
                        self.docs[code]={"raw":body,"sha256":h(body.encode()) if len(body) > prior.VIEW_CHARACTERS else None,"origins":[]}
                    code=self.doc_keys[body]
                    self.docs[code]["origins"].append((number,name))
                    docs.append((name,code))
            else:
                roles=[("Observation",value_text(text))]
                self.repeat_keys[(number,"Observation")]=text
            self.materials.append(Material(number,path.relative_to(memory).as_posix(),digest,title,
                                          task,roles,docs,text))

    def _blocks(self):
        seen={}
        blocks={}
        for m in self.materials:
            lines=[]
            for role,body in m.roles:
                key=(role,self.repeat_keys[(m.number,role)])
                if key in seen:
                    ref=link("S"+str(seen[key]))
                    lines.append((role,f"Same {role.lower()} as {ref}.",True))
                else:
                    seen[key]=m.number
                    lines.append((role,body,False))
            blocks[m.number]=lines
        return blocks

    def write_pages(self,memory,index_paths):
        blocks=self._blocks()
        history=["# Project evidence", "", "In source order. Submitted work and returned feedback are separate. Earlier input files are linked.", ""]
        contents=["# Source materials", "", link("history","Compact history"), "",
                  "Source | Reading page | Verbatim original", "--- | --- | ---"]
        for m in self.materials:
            src=f"S{m.number}"
            orig="[[%s|Verbatim %s]]"%(m.source.removesuffix(".md"),src)
            contents.append(f"{src} | {link(src,m.title)} | {orig}")
            page=["# "+src+" · "+m.title, ""]
            if m.task:
                page.extend(["Prior request: "+m.task,""])
            for role,body in m.roles:
                page.extend(["## "+role,body,""])
            if m.docs:
                page.extend(["## Earlier input files"])
                page.extend(f"- {name} → {link(code)}" for name,code in m.docs)
            page.extend(["",orig])
            save(memory/("briefs/"+src+".md"),("\n".join(page)+"\n").encode())
            history.append(link(src,src+" · "+m.title))
            for role,body,_ in blocks[m.number]:
                history.append(role+": "+body)
            if m.docs:
                history.append("Earlier inputs: "+", ".join(link(code) for _,code in m.docs))
            history.append("")
        for code,doc in self.docs.items():
            refs="; ".join(link("S"+str(n))+": "+name for n,name in doc["origins"])
            raw_target="briefs/data/"+(doc["sha256"] or h(doc["raw"].encode()))+".txt"
            save(memory/raw_target,doc["raw"].encode())
            text=(f"# {code} · Earlier input\n\nPrior sources: {refs}\n"
                  f"Exact earlier input: [[{raw_target}|verbatim]]\n\n"+value_text(doc["raw"])+"\n")
            save(memory/("briefs/"+code+".md"),text.encode())
        save(memory/"briefs/history.md",("\n".join(history)+"\n").encode())
        save(memory/CATALOG,("\n".join(contents)+"\n").encode())
        for index in index_paths:
            path=memory/index
            old=path.read_text() if path.is_file() else "# Project INDEX\n"
            entry=link("history","Compact project history")
            if entry not in old:
                save(path,(old.rstrip()+"\n\n- "+entry+"\n").encode())

    def render(self,memory,prompt,work):
        if not self.materials:
            return "# Project INDEX\n",[],{}
        current=set()
        for f in work.rglob("*"):
            if f.is_file():
                try:
                    val=f.read_bytes().decode()
                except UnicodeDecodeError:
                    continue
                current.add(prior.compact(val))
                current.update(b for _,b in prior.fragments(val))
        blocks=self._blocks()
        lines=["# Project INDEX","",
               "Earlier project evidence is open below. Each section shows its full observation, submitted artifact, or returned feedback "
               "unless marked as linked or excerpted. S links open compact source records. D links open previous input files. "
               "Use the originals on S pages when exact source wording or original formatting is needed. "
               "Independent file reads can run together.",""]
        inline_left=6000
        anchors=[]
        coverage={}
        selected=None
        def snippets():
            nonlocal selected
            if selected is None:
                selected=defaultdict(list)
                for row in prior.select(memory,prompt,work):
                    selected[row.source].append(row)
            return selected
        for m in self.materials:
            src=f"S{m.number}"
            lines.append(link(src)+(" · "+m.title if m.task else ""))
            detail=[]
            for role,body,is_repeat in blocks[m.number]:
                key=(m.number,role)
                canon=prior.compact(body)
                if canon in current:
                    detail.append(role+" (linked): "+link(src,"see historical record"))
                    coverage[str(key)]="linked"
                elif len(body)<=min(2048,inline_left) or is_repeat:
                    detail.append(role+": "+(body if body else "(empty)"))
                    inline_left-=len(body)
                    locator={"Observation":"$","Submitted":"$/own_submission","Returned feedback":"$/observed_feedback"}[role]
                    anchors.append({"source_path":m.source,"locator":locator,
                                    "projection":"repeated record reference" if is_repeat else "compact rendering"})
                    coverage[str(key)]="complete"
                else:
                    coverage[str(key)]="linked"
                    detail.append(role+" (linked): "+link(src,"full section"))
                    if role=="Observation":
                        for row in snippets().get(m.source,[])[:3]:
                            detail.append("- "+row.text)
                            anchors.append({"source_path":m.source,"locator":row.locator})
                        if len(detail)>1:
                            coverage[str(key)]="excerpts"
            lines.extend(detail)
            if m.docs:
                lines.append("Earlier inputs: "+", ".join(link(code) for _,code in m.docs))
            lines.append("")
        lines.append(link("history","All compact records in source order"))
        return "\n".join(lines)+"\n",anchors,coverage
