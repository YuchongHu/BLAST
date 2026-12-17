#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "$0")/common.sh"

put_count=10000
while [[ $# -gt 0 ]]; do
  case "$1" in
    --put-count) put_count="$2"; shift 2 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

"${BLAST_RUNTIME_ROOT}/scripts/build.sh"

# Run the functional and fail-open checks on the small cluster before the load
# matrix.  run_fault_tests expects a healthy BLAST cluster and stops it when
# all fault scenarios are complete.
"${BLAST_RUNTIME_ROOT}/scripts/generate_cluster.sh" \
  --nodes 3 --partitions "$(partitions_for_nodes 3)" --layout-seed 1
"${BLAST_RUNTIME_ROOT}/scripts/start_cluster.sh" --nodes 3 --mode uniform
"${BLAST_RUNTIME_ROOT}/scripts/run_smoke_test.sh" --nodes 3 --mode uniform
"${BLAST_RUNTIME_ROOT}/scripts/stop_cluster.sh" --nodes 3
"${BLAST_RUNTIME_ROOT}/scripts/reset_cluster_data.sh" --nodes 3
"${BLAST_RUNTIME_ROOT}/scripts/generate_cluster.sh" \
  --nodes 3 --partitions "$(partitions_for_nodes 3)" --layout-seed 1
"${BLAST_RUNTIME_ROOT}/scripts/start_cluster.sh" --nodes 3 --mode blast
"${BLAST_RUNTIME_ROOT}/scripts/run_smoke_test.sh" --nodes 3 --mode blast
"${BLAST_RUNTIME_ROOT}/scripts/run_fault_tests.sh" 3

for nodes in 8 12 16; do
  partitions="$(partitions_for_nodes "${nodes}")"
  "${BLAST_RUNTIME_ROOT}/scripts/generate_cluster.sh" \
    --nodes "${nodes}" --partitions "${partitions}" --layout-seed 1
  for mode in uniform blast; do
    if [[ "${mode}" == "blast" ]]; then
      "${BLAST_RUNTIME_ROOT}/scripts/reset_cluster_data.sh" --nodes "${nodes}"
      "${BLAST_RUNTIME_ROOT}/scripts/generate_cluster.sh" \
        --nodes "${nodes}" --partitions "${partitions}" --layout-seed 1
    fi
    "${BLAST_RUNTIME_ROOT}/scripts/start_cluster.sh" --nodes "${nodes}" --mode "${mode}"
    "${BLAST_RUNTIME_ROOT}/scripts/capture_resources.sh" --nodes "${nodes}" --mode "${mode}"
    "${BLAST_RUNTIME_ROOT}/scripts/run_load_test.sh" \
      --nodes "${nodes}" --mode "${mode}" --put-count "${put_count}" --concurrency 8 --object-size 1024
    "${BLAST_RUNTIME_ROOT}/scripts/stop_cluster.sh" --nodes "${nodes}"
    "${BLAST_RUNTIME_ROOT}/scripts/collect_results.sh" --nodes "${nodes}" --mode "${mode}"
  done
done

"${BLAST_RUNTIME_ROOT}/scripts/summarize_runtime.sh"
echo "single-host matrix complete"
