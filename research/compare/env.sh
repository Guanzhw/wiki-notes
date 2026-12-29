# Source from the repository root. No key is read until a live model call.
export SIX_ROOT="${SIX_ROOT:-$(dirname "$PWD")/wiki-compare-data}"
export MEM0_TELEMETRY=false MEM0_DIR="$SIX_ROOT/m0"
export HF_HOME="$SIX_ROOT/hf" FASTEMBED_CACHE_PATH="$SIX_ROOT/fastmodels"
export HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false LITELLM_LOCAL_MODEL_COST_MAP=True
export UV_CACHE_DIR="$SIX_ROOT/uvcache" TIKTOKEN_CACHE_DIR="$SIX_ROOT/tiktoken"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
export PYTHONPATH="$PWD"
