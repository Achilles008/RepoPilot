#!/usr/bin/env bash
set -euo pipefail
mode=${1:-}
if [[ -z "$mode" && -n "${INFINILM_ARCHIVE:-}" ]]; then
  mode=--infinilm
fi
case "$mode" in ''|--infinilm) ;; *) echo "Usage: $0 [--infinilm]" >&2; exit 2;; esac
packages=()
command -v python3 >/dev/null || packages+=(python3)
if [[ "${1:-}" != --infinilm ]]; then
  command -v bwrap >/dev/null || packages+=(bubblewrap)
fi
if [[ "$mode" == --infinilm ]]; then
  command -v tar >/dev/null || packages+=(tar)
  command -v zstd >/dev/null || packages+=(zstd)
  command -v sha256sum >/dev/null || packages+=(coreutils)
fi
if (( ${#packages[@]} )); then
  if ! command -v apt-get >/dev/null; then
    printf 'Required packages missing: %s\n' "${packages[*]}" >&2
    exit 1
  fi
  apt=(apt-get)
  if (( EUID != 0 )); then
    if ! command -v sudo >/dev/null || ! sudo -n true; then
      printf 'Required packages missing; install as root: %s\n' "${packages[*]}" >&2
      exit 1
    fi
    apt=(sudo -n apt-get)
  fi
  "${apt[@]}" update
  "${apt[@]}" install -y --no-install-recommends "${packages[@]}"
fi
python3 -c 'import sys; assert sys.version_info >= (3,10), "Python >=3.10 required"'
if [[ "$mode" == --infinilm ]]; then
  : "${INFINILM_ARCHIVE:?Set the absolute path to the runtime snapshot}"
  : "${INFINILM_ARCHIVE_SHA256:?Set the published SHA-256 for the runtime snapshot}"
  : "${INFINILM_RUNTIME:?Set a fresh directory for the restored runtime}"
  [[ "$INFINILM_ARCHIVE_SHA256" =~ ^[0-9a-fA-F]{64}$ ]] || exit 2
  printf '%s  %s\n' "$INFINILM_ARCHIVE_SHA256" "$INFINILM_ARCHIVE" | sha256sum -c -
  marker="$INFINILM_RUNTIME/.snapshot-sha256"
  if [[ -f "$marker" && $(<"$marker") == "$INFINILM_ARCHIVE_SHA256" ]]; then
    "$INFINILM_RUNTIME/conda/bin/python" -c 'import torch, transformers, fastapi, uvicorn'
    echo 'RepoPilot model runtime already installed.'
    exit 0
  fi
  if [[ -e "$INFINILM_RUNTIME" ]]; then
    echo 'Choose a fresh INFINILM_RUNTIME directory; an incomplete or different runtime exists.' >&2
    exit 1
  fi
  mkdir -p "$(dirname -- "$INFINILM_RUNTIME")"
  mkdir -- "$INFINILM_RUNTIME"
  tar --no-same-owner -I zstd -xf "$INFINILM_ARCHIVE" -C "$INFINILM_RUNTIME"
  mkdir "$INFINILM_RUNTIME/conda"
  tar --no-same-owner -xzf "$INFINILM_RUNTIME/python.tar.gz" -C "$INFINILM_RUNTIME/conda"
  "$INFINILM_RUNTIME/conda/bin/python" "$INFINILM_RUNTIME/conda/bin/conda-unpack"
  if [[ -d "$INFINILM_RUNTIME/overlays" ]]; then
    "$INFINILM_RUNTIME/conda/bin/python" -m pip install --no-index --no-deps --force-reinstall "$INFINILM_RUNTIME"/overlays/*.whl
  fi
  "$INFINILM_RUNTIME/conda/bin/python" -c 'import torch, transformers, fastapi, uvicorn'
  printf '%s\n' "$INFINILM_ARCHIVE_SHA256" > "$marker"
fi
echo 'RepoPilot environment ready.'
