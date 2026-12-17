#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "$0")/common.sh"

nodes=""
mode=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --nodes) nodes="$2"; shift 2 ;;
    --mode) mode="$2"; shift 2 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done
validate_nodes "${nodes}"
[[ "${mode}" == "uniform" || "${mode}" == "blast" ]] || exit 2
cluster_dir="$(cluster_dir_for_nodes "${nodes}")"
[[ -f "${cluster_dir}/results/${mode}/partition_selection.csv" ]] || {
  echo "partition stats are written at frontend shutdown; stop the cluster before collecting" >&2
  exit 1
}
python3 "${BLAST_RUNTIME_ROOT}/scripts/collect_results.py" \
  --cluster-dir "${cluster_dir}" --mode "${mode}"
