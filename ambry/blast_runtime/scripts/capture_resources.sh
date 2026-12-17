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
cluster_dir="$(cluster_dir_for_nodes "${nodes}")"
output="${cluster_dir}/results/${mode}/process_resource_usage.csv"
mkdir -p "$(dirname "${output}")"
echo "role,pid,rss_kb,cpu_percent,open_file_descriptors" > "${output}"
for pid_file in "${cluster_dir}"/pids/*.pid; do
  [[ -f "${pid_file}" ]] || continue
  pid="$(<"${pid_file}")"
  pid_matches_experiment "${pid}" || continue
  role="$(basename "${pid_file}" .pid)"
  read -r rss cpu < <(ps -o rss=,%cpu= -p "${pid}")
  fd_count="$(find "/proc/${pid}/fd" -mindepth 1 -maxdepth 1 2>/dev/null | wc -l)"
  echo "${role},${pid},${rss},${cpu},${fd_count}" >> "${output}"
done
{
  echo "captured_at_utc=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo "load_average=$(cat /proc/loadavg)"
  free -h
  df -h "${BLAST_RUNTIME_ROOT}"
  ulimit -n
} > "${cluster_dir}/results/${mode}/system_resources.txt"
echo "captured resources into ${output}"
