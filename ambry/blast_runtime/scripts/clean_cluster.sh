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
target="$(cluster_dir_for_nodes "${nodes}")"
case "${target}" in
  "${BLAST_RUNTIME_ROOT}"/clusters/nodes-*) ;;
  *) echo "unsafe cleanup target: ${target}" >&2; exit 1 ;;
esac
echo "cleanup target: ${target}"
if [[ "${dry_run}" == true ]]; then
  find "${target}" -maxdepth 3 -type f 2>/dev/null | head -100
  exit 0
fi
if [[ -d "${target}/pids" ]] && find "${target}/pids" -name '*.pid' -type f | grep -q .; then
  echo "PID files exist; run stop_cluster.sh first" >&2
  exit 1
fi
rm -rf -- "${target}"
echo "removed ${target}"
