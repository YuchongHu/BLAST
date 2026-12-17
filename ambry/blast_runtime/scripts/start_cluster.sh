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
[[ "${mode}" == "uniform" || "${mode}" == "blast" ]] || {
  echo "mode must be uniform or blast" >&2
  exit 2
}
[[ -f "${BLAST_JAR}" ]] || {
  echo "missing ${BLAST_JAR}; run build.sh first" >&2
  exit 1
}

cluster_dir="$(cluster_dir_for_nodes "${nodes}")"
manifest="${cluster_dir}/config/manifest.json"
[[ -f "${manifest}" ]] || {
  echo "missing cluster manifest; run generate_cluster.sh first" >&2
  exit 1
}
mkdir -p "${cluster_dir}/pids" "${cluster_dir}/logs" "${cluster_dir}/results/${mode}"
hardware="$(read_manifest_value "${manifest}" hardwareLayout)"
partitions="$(read_manifest_value "${manifest}" partitionLayout)"

for pid_file in "${cluster_dir}"/pids/*.pid; do
  [[ -e "${pid_file}" ]] || continue
  old_pid="$(<"${pid_file}")"
  if pid_matches_experiment "${old_pid}"; then
    echo "experiment process ${old_pid} is already running; stop it first" >&2
    exit 1
  fi
done

for ((index=1; index<=nodes; index++)); do
  port=$((6700 + index))
  props="$(printf '%s/config/server-node%02d.properties' "${cluster_dir}" "${index}")"
  log="$(printf '%s/logs/%s-server-node%02d.log' "${cluster_dir}" "${mode}" "${index}")"
  setsid java -Xms64m -Xmx192m -XX:+ExitOnOutOfMemoryError \
    -cp "${BLAST_JAR}" com.github.ambry.server.AmbryMain \
    --hardwareLayoutFilePath "${hardware}" \
    --partitionLayoutFilePath "${partitions}" \
    --serverPropsFilePath "${props}" >"${log}" 2>&1 &
  pid=$!
  printf '%s\n' "${pid}" > "$(printf '%s/pids/server-node%02d.pid' "${cluster_dir}" "${index}")"
  if ! wait_for_port "${port}" 90; then
    echo "server node ${index} did not open port ${port}; see ${log}" >&2
    exit 1
  fi
done

frontend_log="${cluster_dir}/logs/${mode}-frontend.log"
frontend_props="${BLAST_FRONTEND_PROPS_OVERRIDE:-${cluster_dir}/config/frontend-${mode}.properties}"
setsid java -Xms128m -Xmx512m -XX:+ExitOnOutOfMemoryError \
  -cp "${BLAST_JAR}" com.github.ambry.frontend.AmbryFrontendMain \
  --hardwareLayoutFilePath "${hardware}" \
  --partitionLayoutFilePath "${partitions}" \
  --serverPropsFilePath "${frontend_props}" \
  >"${frontend_log}" 2>&1 &
frontend_pid=$!
printf '%s\n' "${frontend_pid}" > "${cluster_dir}/pids/frontend.pid"
if ! wait_for_port 1174 120; then
  echo "frontend did not open port 1174; see ${frontend_log}" >&2
  exit 1
fi

printf '%s\n' "${mode}" > "${cluster_dir}/pids/mode"
"${BLAST_RUNTIME_ROOT}/scripts/health_check.sh" --nodes "${nodes}" --mode "${mode}"
echo "started ${nodes}-node ${mode} cluster"
