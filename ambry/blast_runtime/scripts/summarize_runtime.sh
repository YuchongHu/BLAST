#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "$0")/common.sh"
python3 "${BLAST_RUNTIME_ROOT}/scripts/summarize_runtime.py"
