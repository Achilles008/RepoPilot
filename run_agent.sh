#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
exec "${AGENT_PYTHON:-python3}" "$ROOT/agent.py" "$@"
