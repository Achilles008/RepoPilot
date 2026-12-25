#!/usr/bin/env bash
set -euo pipefail
: "${MODEL_PATH:?Set MODEL_PATH to the model weights directory}"
[[ -r "$MODEL_PATH/config.json" ]] || { echo 'MODEL_PATH needs a readable config.json'; exit 2; }

if [[ -n "${INFINILM_RUNTIME:-}" ]]; then
  INFINILM_SOURCE="${INFINILM_SOURCE:-$INFINILM_RUNTIME/src}"
  MODEL_PYTHON="${MODEL_PYTHON:-$INFINILM_RUNTIME/conda/bin/python}"
  export LD_LIBRARY_PATH="$INFINILM_RUNTIME/lib:${CUDA_HOME:-/usr/local/cuda}/lib64${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
fi
: "${INFINILM_SOURCE:?Set INFINILM_SOURCE or INFINILM_RUNTIME}"
export PYTHONPATH="$INFINILM_SOURCE/python${PYTHONPATH:+:$PYTHONPATH}"
export HF_HUB_OFFLINE="${HF_HUB_OFFLINE:-1}" TRANSFORMERS_OFFLINE="${TRANSFORMERS_OFFLINE:-1}"
server="$INFINILM_SOURCE/python/infinilm/server/inference_server.py"
[[ -r "$server" ]] || { echo 'InfiniLM server entry not found'; exit 2; }

args=(--device "${DEVICE:-nvidia}" --model "$MODEL_PATH" --tp "${TP_SIZE:-1}"
      --host "${MODEL_HOST:-127.0.0.1}" --port "${MODEL_PORT:-8000}"
      --max-batch-size "${MODEL_MAX_BATCH_SIZE:-1}"
      --max-cache-len "${MODEL_MAX_CACHE_LEN:-16384}"
      --max-new-tokens "${MODEL_MAX_NEW_TOKENS:-4096}")
if [[ "${MODEL_PAGED_ATTENTION:-1}" == 1 ]]; then
  args+=(--enable-paged-attn --block-size "${MODEL_BLOCK_SIZE:-256}"
        --num-blocks "${MODEL_NUM_BLOCKS:-64}")
fi
if [[ "${MODEL_PREFIX_CACHING:-0}" == 0 ]]; then args+=(--disable-prefix-caching); fi
args+=(--tool-call-parser "${TOOL_CALL_PARSER:-qwen3_coder}")
exec "${MODEL_PYTHON:-python3}" "$server" "${args[@]}" "$@"
