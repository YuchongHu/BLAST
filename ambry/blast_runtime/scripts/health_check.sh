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

running=0
for ((index=1; index<=nodes; index++)); do
  pid_file="$(printf '%s/pids/server-node%02d.pid' "${cluster_dir}" "${index}")"
  [[ -f "${pid_file}" ]] || { echo "missing ${pid_file}" >&2; exit 1; }
  pid="$(<"${pid_file}")"
  pid_matches_experiment "${pid}" || { echo "invalid/dead server PID ${pid}" >&2; exit 1; }
  port_is_open $((6700 + index)) || { echo "server port is closed" >&2; exit 1; }
  running=$((running + 1))
done
frontend_pid="$(<"${cluster_dir}/pids/frontend.pid")"
pid_matches_experiment "${frontend_pid}" || { echo "invalid/dead frontend PID" >&2; exit 1; }
port_is_open 1174 || { echo "frontend port is closed" >&2; exit 1; }
curl --noproxy '*' -fsS http://127.0.0.1:1174/healthCheck >/dev/null

if rg -n 'disk.*unavailable|Could not start store|Exception during bootstrap' \
  "${cluster_dir}/logs/${mode}"-*.log >/tmp/blast-health-errors.txt 2>/dev/null; then
  cat /tmp/blast-health-errors.txt >&2
  exit 1
fi
echo "healthy: ${running}/${nodes} servers, frontend, and all expected ports"
