#!/usr/bin/env bash
set -euo pipefail

BLAST_REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
BLAST_RUNTIME_ROOT="${BLAST_REPO_ROOT}/blast_runtime"
BLAST_JAR="${BLAST_REPO_ROOT}/target/ambry.jar"

validate_nodes() {
  case "${1:-}" in
    3|8|12|16) ;;
    *) echo "nodes must be one of 3, 8, 12, 16" >&2; return 2 ;;
  esac
}

partitions_for_nodes() {
  case "$1" in
    3) echo 12 ;;
    8) echo 96 ;;
    12) echo 144 ;;
    16) echo 192 ;;
  esac
}

cluster_dir_for_nodes() {
  printf '%s/clusters/nodes-%02d\n' "${BLAST_RUNTIME_ROOT}" "$1"
}

read_manifest_value() {
  python3 - "$1" "$2" <<'PY'
import json
import sys
with open(sys.argv[1], encoding="utf-8") as stream:
  value = json.load(stream)[sys.argv[2]]
if isinstance(value, list):
  print(" ".join(str(item) for item in value))
else:
  print(value)
PY
}

pid_matches_experiment() {
  local pid="$1"
  [[ -r "/proc/${pid}/cmdline" ]] || return 1
  tr '\0' ' ' < "/proc/${pid}/cmdline" | grep -Fq "${BLAST_JAR}"
}

port_is_open() {
  local port="$1"
  (exec 3<>"/dev/tcp/127.0.0.1/${port}") >/dev/null 2>&1
}

wait_for_port() {
  local port="$1"
  local timeout_seconds="$2"
  local deadline=$((SECONDS + timeout_seconds))
  while (( SECONDS < deadline )); do
    if port_is_open "${port}"; then
      return 0
    fi
    sleep 1
  done
  return 1
}
