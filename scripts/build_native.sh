#!/usr/bin/env bash
# Build the same NVIDIA native stack used in the RC1 runtime snapshot.
set -euo pipefail
: "${INFINILM_SOURCE:?Set the path to the pinned InfiniLM source tree}"
: "${INFINI_ROOT:?Set the native installation prefix}"
: "${NCCL_PREFIX:?Set the extracted NCCL package prefix (containing include and lib)}"
: "${CUTLASS_SOURCE:?Set the path to verified base CUTLASS}"
: "${FLASH_ATTENTION_SOURCE:?Set the path to verified FlashAttention source}"
: "${FLASH_CUTLASS_SOURCE:?Set the path to verified FlashAttention CUTLASS}"
: "${BUILD_DIR:?Set a separate build directory}"
export INFINI_ROOT
export CUDA_HOME="${CUDA_HOME:-/usr/local/cuda}"
export CMAKE_PREFIX_PATH="$INFINI_ROOT"
export LD_LIBRARY_PATH="$INFINI_ROOT/lib:$NCCL_PREFIX/lib:$CUDA_HOME/lib64${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export CXXFLAGS="${CXXFLAGS:--D_GLIBCXX_USE_CXX11_ABI=1}"
PYTHON="${MODEL_PYTHON:-python3}"
sdk="$INFINILM_SOURCE/third_party/InfiniCore/submodules"
jobs="${BUILD_JOBS:-12}"
arch="${CUDA_ARCHITECTURES:-80}"
build_component() {
  local name="$1"
  shift
  cmake -S "$sdk/$name" -B "$BUILD_DIR/$name" -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_INSTALL_PREFIX="$INFINI_ROOT" -DCMAKE_INSTALL_LIBDIR=lib \
    -DCUDAToolkit_ROOT="$CUDA_HOME" -DCMAKE_CUDA_ARCHITECTURES="$arch" "$@"
  cmake --build "$BUILD_DIR/$name" -j "$jobs"
  cmake --install "$BUILD_DIR/$name"
}
mkdir -p "$BUILD_DIR"
build_component InfiniRT -DWITH_CPU=ON -DWITH_NVIDIA=ON
build_component InfiniCCL -DWITH_NVIDIA=ON -DWITH_NCCL=ON -DAUTO_DETECT_DEVICES=OFF -DBUILD_EXAMPLES=OFF \
  -DCMAKE_INCLUDE_PATH="$NCCL_PREFIX/include" -DCMAKE_LIBRARY_PATH="$NCCL_PREFIX/lib"
selection="$BUILD_DIR/ops-nvidia-flash.json"
"$PYTHON" - "$sdk/InfiniOps/scripts/configs/infiniops_ops_nvidia_infinilm.json" "$selection" <<'PY'
import json
import sys
from pathlib import Path

selection = json.loads(Path(sys.argv[1]).read_text())
for name in ('flash_attn_varlen_func', 'flash_attn_with_kvcache'):
    selection[name] = {'implementations': 'all'}
Path(sys.argv[2]).write_text(json.dumps(selection, indent=2) + '\n')
PY
build_component InfiniOps -DINFINI_RT_ROOT="$INFINI_ROOT" -DWITH_CPU=ON -DWITH_NVIDIA=ON \
    -DBUILD_NVIDIA_FLASH_INFERENCE=ON -DINFINI_OPS_OPS="$selection" \
    -DFETCHCONTENT_SOURCE_DIR_CUTLASS="$CUTLASS_SOURCE" \
    -DFETCHCONTENT_SOURCE_DIR_FLASH_ATTENTION="$FLASH_ATTENTION_SOURCE" \
    -DFETCHCONTENT_SOURCE_DIR_FLASH_ATTENTION_CUTLASS="$FLASH_CUTLASS_SOURCE" \
    -DPython_EXECUTABLE="$(command -v "$PYTHON")"
export PYBIND11_INCLUDE="$("$PYTHON" -c 'import pybind11; print(pybind11.get_include())')"
export PYTHON_INCLUDE_DIR="$("$PYTHON" -c 'import sysconfig; print(sysconfig.get_path("include"))')"
cd "$INFINILM_SOURCE"
"${XMAKE:-xmake}" f -y -m release --cxx11-abi=1
"${XMAKE:-xmake}" build -j "$jobs" _infinilm
"${XMAKE:-xmake}" install _infinilm

