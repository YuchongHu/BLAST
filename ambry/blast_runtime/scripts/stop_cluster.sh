#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "$0")/common.sh"

nodes=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --nodes) nodes="$2"; shift 2 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done
validate_nodes "${nodes}"
cluster_dir="$(cluster_dir_for_nodes "${nodes}")"

stop_pid_file() {
  local pid_file="$1"
  [[ -f "${pid_file}" ]] || return 0
  local pid
  pid="$(<"${pid_file}")"
  if pid_matches_experiment "${pid}"; then
    kill "${pid}"
    local deadline=$((SECONDS + 30))
    while kill -0 "${pid}" 2>/dev/null && (( SECONDS < deadline )); do
      sleep 1
    done
    if kill -0 "${pid}" 2>/dev/null; then
      kill -KILL "${pid}"
    fi
  else
    echo "refusing to signal PID ${pid}: command line is not this experiment" >&2
  fi
  rm -f -- "${pid_file}"
}

stop_pid_file "${cluster_dir}/pids/frontend.pid"
for ((index=1; index<=nodes; index++)); do
  stop_pid_file "$(printf '%s/pids/server-node%02d.pid' "${cluster_dir}" "${index}")"
done
rm -f -- "${cluster_dir}/pids/mode"

for port in 1174 $(seq 6701 $((6700 + nodes))); do
  if port_is_open "${port}"; then
    echo "warning: port ${port} is still open" >&2
  fi
done
echo "stopped ${nodes}-node cluster"
