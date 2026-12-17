#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "$0")/common.sh"

nodes=""
dry_run=false
while [[ $# -gt 0 ]]; do
  case "$1" in
    --nodes) nodes="$2"; shift 2 ;;
    --dry-run) dry_run=true; shift ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done
validate_nodes "${nodes}"
cluster_dir="$(cluster_dir_for_nodes "${nodes}")"
target="${cluster_dir}/data"
case "${target}" in
  "${BLAST_RUNTIME_ROOT}"/clusters/nodes-*/data) ;;
  *) echo "unsafe data reset target: ${target}" >&2; exit 1 ;;
esac
if find "${cluster_dir}/pids" -name '*.pid' -type f 2>/dev/null | grep -q .; then
  echo "PID files exist; stop the cluster before resetting data" >&2
  exit 1
fi
echo "data reset target: ${target}"
if [[ "${dry_run}" == true ]]; then
  find "${target}" -maxdepth 4 -type f 2>/dev/null | head -100
  exit 0
fi
rm -rf -- "${target}"
mkdir -p "${target}"
echo "reset logical data while preserving configs, logs, and results"
