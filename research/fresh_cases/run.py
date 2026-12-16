"""Post-freeze paired acceptance and voluntary visual lookup with isolated Codex sessions.

Use --check for an offline oracle/wiring check. Real runs use Codex ChatGPT login.
"""
import argparse
import json
import os
from pathlib import Path
import random
import secrets
import subprocess
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from integrations.bridge import run_request

BASE = ROOT / "frozen-base/wiki-memory/wiki.py"


def examples(rng):
    keys = rng.sample(range(10000, 99999), 9)
    old, default, local, wrong, current, other, *ports = keys
    return [
        ("routing", [f"Default route is {old}.", f"Amendment: default route is {default}.",
                     f"Kiosk exception: route {local}."],
         "Which route should the kiosk use?", str(local)),
        ("release", [f"Candidate build {wrong} has been retired.", f"Approved build: {current}.",
                     f"Canary build {other} is still being qualified."],
         "Which build has final approval?", str(current)),
        ("handoff", [f"North cabinet port {ports[0]}.", f"South cabinet port {ports[1]}.",
                     f"Spare assembly port {ports[2]}."], "Which port is assigned to the south cabinet?", str(ports[1]))
    ]


def stage(project, arm, case, rng):
    name, notes, question, expected = case
    def call(op, **args):
        return run_request(project, dict(op=op, **args))
    store = project.parent / "store"
    env = dict(WIKI_NOTES_STORE=str(store), WIKI_NOTES_PROJECT=name)
    with patch.dict(os.environ, env):
        if arm == "original":
            cmd = [sys.executable, str(BASE), "--vault", str(project)]
            for i, note in enumerate(notes):
                subprocess.run(cmd+["note", name, str(i)], input=note, text=True, check=True, capture_output=True)
            index = subprocess.check_output(cmd+["project",name], text=True)
        else:
            for i, note in enumerate(notes):
                call("create", kind="source", text=note)
            if arm in ("image", "description"):
                from PIL import Image, ImageDraw, ImageFont
                letters = list("ABCDEFGH")
                rng.shuffle(letters)
                slot = rng.randrange(8)
                expected = letters[slot]
                path = project / "diagram.png"
                im = Image.new("RGB", (400, 110), "white")
                draw = ImageDraw.Draw(im)
                font = ImageFont.truetype("DejaVuSans.ttf", 24)
                for j, letter in enumerate(letters):
                    draw.ellipse((j*50+15,15,j*50+35,35),fill="red" if j==slot else "lightgray")
                    draw.text((j*50+14,55),letter,font=font,fill="black")
                im.save(path)
                desc = "Panel acceptance record. One red indicator marks the failed port."
                fields = {"attachment_path":str(path)} if arm=="image" else {"text":desc,"kind":"source"}
                ref = call("create",title="Panel record",description=desc,**fields)["ref"]
                path.unlink()
                call("edit", ref="objects/index",before="",after=f"Panel acceptance record [[{ref}]]")
                question = "Which port failed panel acceptance? Give the port letter."
            index = call("prepare",session="fresh",prompt=question)["index"]
    return env, index+"\n\n"+question+" Reply only with the value, or UNKNOWN if undetermined.", expected


def run_case(project, arm, env, prompt):
    cmd = ["codex","--no-daemon","exec","--ephemeral","--skip-git-repo-check","--ignore-user-config",
           "-s","read-only","-C",str(project),"--json","-o",str(project.parent/"answer")]
    if arm != "original":
        cmd += ["-c",'mcp_servers.wiki_memory.command='+json.dumps(sys.executable),
                "-c","mcp_servers.wiki_memory.args="+json.dumps([str(ROOT/"integrations/bridge.py"),"mcp","--project-dir",str(project)]),
                "-c",'mcp_servers.wiki_memory.env_vars=["WIKI_NOTES_STORE","WIKI_NOTES_PROJECT"]']
    child_env = {**os.environ, **env}
    for key in ("OPENAI_API_KEY","OPENCODE_API_KEY"):
        child_env.pop(key,None)
    proc = subprocess.run(cmd+["-"],input=prompt,text=True,capture_output=True,cwd=project,env=child_env,timeout=180)
    if proc.returncode:
        if "refresh" in proc.stderr.lower():
            raise RuntimeError("Codex login refresh failed before a completed answer")
        raise RuntimeError(f"Codex exited {proc.returncode} before completion")
    events=[json.loads(line) for line in proc.stdout.splitlines() if line.startswith("{")]
    usage=next(e["usage"] for e in events if e["type"]=="turn.completed")
    calls=[e["item"] for e in events if e["type"]=="item.completed" and e["item"].get("type")=="mcp_tool_call"]
    reads=[c for c in calls if c.get("tool")=="wiki_read" and c.get("status")=="completed"]
    images=sum(any(p.get("type")=="image" for p in (c.get("result") or {}).get("content",[])) for c in reads)
    return dict(answer=(project.parent/"answer").read_text().strip(),usage=usage,reads=len(reads),image_reads=images)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check",action="store_true")
    parser.add_argument("--seed",type=int)
    parser.add_argument("--out",type=Path,required=True)
    parser.add_argument("--suite", choices=("all","text","media"), default="all")
    args=parser.parse_args()
    seed=args.seed if args.seed is not None else secrets.randbits(64)
    rng=random.Random(seed)
    cases=examples(rng)

    with args.out.open("x") as out:
        print(json.dumps(dict(seed=seed,check=args.check,revision=subprocess.check_output(
            ["git","-C",str(ROOT),"rev-parse","HEAD"],text=True).strip())),file=out,flush=True)
        for i in range(6):
            visual=i>=3
            if args.suite == "text" and visual or args.suite == "media" and not visual:
                continue
            case=("panel",[],"","") if visual else cases[i]
            arms=["description","image"] if visual else ["original","product"]
            if i%2: arms.reverse()
            draw=rng.getrandbits(64)
            for arm in arms:
                with tempfile.TemporaryDirectory() as tmp:
                    project=Path(tmp)/"project"; project.mkdir()
                    env,prompt,expected=stage(project,arm,case,random.Random(draw))
                    if args.check:
                        if arm=="original":
                            assert any(expected in p.read_text() for p in project.rglob("*.md"))
                        else:
                            with patch.dict(os.environ,env):
                                hits=run_request(project,dict(op="search",query="" if visual else expected))
                                assert hits
                                if visual:
                                    sources = run_request(project,dict(op="search",kind="source"))
                                    ref, = [s["ref"] for s in sources if s["title"]=="Panel record"]
                                    body = run_request(project,dict(op="read",ref=ref))
                                    if arm == "image":
                                        assert body["representation"] == "original"
                                    else:
                                        assert body == "Panel acceptance record. One red indicator marks the failed port."
                                else:
                                    assert any(expected in str(hit) for hit in hits)
                        result={"fixture_ready":True}
                    else:
                        try: result=run_case(project,arm,env,prompt)
                        except (RuntimeError,subprocess.TimeoutExpired) as exc:
                            print(json.dumps(dict(case=i,arm=arm,incomplete=type(exc).__name__,reason=str(exc)[:120])),file=out,flush=True)
                            raise
                        result["correct"]=result["answer"]==expected
                    print(json.dumps(dict(case=i,arm=arm,**result)),file=out,flush=True)


if __name__=="__main__":
    main()
