#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "$0")/common.sh"

nodes=""
partitions=""
layout_seed=1
while [[ $# -gt 0 ]]; do
  case "$1" in
    --nodes) nodes="$2"; shift 2 ;;
    --partitions) partitions="$2"; shift 2 ;;
    --layout-seed) layout_seed="$2"; shift 2 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done
validate_nodes "${nodes}"
expected="$(partitions_for_nodes "${nodes}")"
partitions="${partitions:-${expected}}"
[[ "${partitions}" == "${expected}" ]] || {
  echo "nodes=${nodes} requires partitions=${expected}" >&2
  exit 2
}
output="$(cluster_dir_for_nodes "${nodes}")"
python3 "${BLAST_RUNTIME_ROOT}/scripts/generate_runtime_cluster.py" \
  --nodes "${nodes}" --partitions "${partitions}" --layout-seed "${layout_seed}" --output "${output}"
