#!/usr/bin/env bash
# Serve Qwen3.5-9B with vLLM (OpenAI-compatible API, tool calling + reasoning parser, vision enabled).
#   serve/start_vllm.sh [gpu=0] [port=8111] [max_model_len=262144]
# One RTX 6000 Ada (48 GB) holds the model. Worker and reviewer share this server by default;
# start a second one on another GPU/port and set OLA_REVIEW_API_BASE to split them.
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$HERE/../env.sh"
GPU=${1:-0}; PORT=${2:-8111}; MAXLEN=${3:-262144}
export CUDA_VISIBLE_DEVICES=$GPU
# the conda env ships a newer libstdc++ than the system one (CXXABI_1.3.15 needed by libicu/sqlite3)
export LD_LIBRARY_PATH=/home/USER/miniforge3/envs/vllm_serve/lib:${LD_LIBRARY_PATH:-}
# flashinfer JIT-compiles its sampling kernels with ninja, which lives in the env bin directory
export PATH=/home/USER/miniforge3/envs/vllm_serve/bin:$PATH
exec /home/USER/miniforge3/envs/vllm_serve/bin/vllm serve "$OLA_MODEL_PATH" \
  --served-model-name "$OLA_MODEL_NAME" --host 127.0.0.1 --port "$PORT" \
  --tensor-parallel-size 1 --max-model-len "$MAXLEN" --gpu-memory-utilization 0.92 \
  --reasoning-parser qwen3 --enable-auto-tool-choice --tool-call-parser qwen3_coder \
  --limit-mm-per-prompt '{"image": 8}' --seed 0
