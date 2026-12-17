#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "$0")/common.sh"

nodes=""
mode=""
put_count=10000
concurrency=8
object_size=1024
while [[ $# -gt 0 ]]; do
  case "$1" in
    --nodes) nodes="$2"; shift 2 ;;
    --mode) mode="$2"; shift 2 ;;
    --put-count) put_count="$2"; shift 2 ;;
    --concurrency) concurrency="$2"; shift 2 ;;
    --object-size) object_size="$2"; shift 2 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done
validate_nodes "${nodes}"
[[ "${mode}" == "uniform" || "${mode}" == "blast" ]] || exit 2
cluster_dir="$(cluster_dir_for_nodes "${nodes}")"
output="${cluster_dir}/results/${mode}/load"
mkdir -p "${output}"
python3 "${BLAST_RUNTIME_ROOT}/scripts/scan_store_files.py" \
  --cluster-dir "${cluster_dir}" --output "${output}/store_before.csv"
python3 "${BLAST_RUNTIME_ROOT}/scripts/runtime_client.py" load \
  --output-dir "${output}" --put-count "${put_count}" --concurrency "${concurrency}" \
  --object-size "${object_size}" --seed 24680
python3 "${BLAST_RUNTIME_ROOT}/scripts/scan_store_files.py" \
  --cluster-dir "${cluster_dir}" --output "${output}/store_after.csv"
echo "load test completed: nodes=${nodes}, mode=${mode}, PUTs=${put_count}"
