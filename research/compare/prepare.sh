#!/usr/bin/env bash
# Run with bash from the root of the git checkout. This script does not call a language model.
set -euo pipefail
source research/compare/env.sh
mkdir -p "$SIX_ROOT"
base="$SIX_ROOT"
python="$base/venv/bin/python"
cl=5f8c50eb1e84b2eda2ef4faff757dfc812a0ea26
cook=6456e20168a6041444f863c702f8b742497b27a1
db_revision=a0cc57eeb9a54f01c0490a1b46cb705b4e05aa19
if ! test -x "$python"; then
    uv venv --python 3.12 "$base/venv"
fi
uv pip install --python "$python" --requirement research/compare/requirements.txt
if ! test -d "$base/r07"; then
    mkdir "$base/r07"
    git archive 55275188f6ef9de1f5f17ba8cf7505151f5b1599 plugin candidates | tar -x -C "$base/r07"
fi
if ! test -d "$base/clbench"; then
    git init -q "$base/clbench"
    git -C "$base/clbench" remote add origin https://github.com/pgasawa/continual-learning-bench.git
    git -C "$base/clbench" fetch --quiet --depth=1 origin "$cl"
    git -C "$base/clbench" checkout -q --detach "$cl"
fi
test "$(git -C "$base/clbench" rev-parse HEAD)" = "$cl"

fetch_compare_input() {
    if ! test -s "$2"; then
        curl --fail --location --silent --show-error --retry 3 -o "$2.partial" "$1"
        mv "$2.partial" "$2"
    fi
}
mkdir -p "$base/cookbook"
for f in analyzer_system.md organizer_system.md; do
    fetch_compare_input "https://raw.githubusercontent.com/anthropics/claude-cookbooks/$cook/managed_agents/example_data/memory_distill/prompts/$f" "$base/cookbook/$f"
done
fetch_compare_input "https://huggingface.co/datasets/continual-learning-bench/database-exploration/resolve/$db_revision/products.db" "$base/clbench/data/database_exploration/products.db"
HF_HUB_OFFLINE=0 "$python" - <<'PY'
import os
from pathlib import Path
import subprocess
from huggingface_hub import snapshot_download
from research.compare.cases import BASE, DB, LME, PIN, verify, SHA256
from research.compare.learned import TEMPLATES
from research.go.longmem import SOURCE
for file, pin in PIN.items():
    verify(DB/file, pin)
for key, pin in TEMPLATES.items():
    verify(BASE/"cookbook"/(key+"_system.md"),pin)
if not LME.exists():
    tmp = LME.with_suffix(".partial")
    subprocess.run(["curl","--fail","--location","--silent","--show-error","--retry","3","-o",str(tmp),SOURCE],check=True)
    verify(tmp, SHA256)
    tmp.rename(LME)
verify(LME,SHA256)
for name,rev in (("Qdrant/bge-small-en-v1.5-onnx-Q","aa8f8b060edb00e03bfdd08813a2949946c8ba55"),
                 ("Qdrant/bm25","22b8d2af71a76161e18dd432d2cee0eefa66e412")):
    cache = Path(os.environ["FASTEMBED_CACHE_PATH"])
    root = cache/("models--"+name.replace("/","--"))
    snap = root/"snapshots"/rev
    if not snap.exists():
        snapshot_download(repo_id=name,revision=rev,cache_dir=str(cache))
    (root/"refs").mkdir(exist_ok=True,parents=True)
    (root/"refs"/"main").write_text(rev)
    if "bge-small" in name:
        verify(snap/"model_optimized.onnx","51f1bd0addd6e859e42c2c8021a5e5461385bb676a649f4b269aa445449f2431")
PY
"$python" -m research.compare.environment
"$python" -m unittest research.compare.test_protocol research.compare.test_metrics
