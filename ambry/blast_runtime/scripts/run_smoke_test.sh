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
output="${cluster_dir}/results/${mode}/smoke"
python3 "${BLAST_RUNTIME_ROOT}/scripts/runtime_client.py" smoke --output-dir "${output}"
python3 "${BLAST_RUNTIME_ROOT}/scripts/verify_blob_replicas.py" \
  --cluster-dir "${cluster_dir}" \
  --smoke-result "${output}/smoke_result.json" \
  --output "${output}/replica_verification.json"

frontend_pid="$(<"${cluster_dir}/pids/frontend.pid")"
pid_matches_experiment "${frontend_pid}" || exit 1
kill "${frontend_pid}"
deadline=$((SECONDS + 30))
while kill -0 "${frontend_pid}" 2>/dev/null && (( SECONDS < deadline )); do sleep 1; done
rm -f -- "${cluster_dir}/pids/frontend.pid"

manifest="${cluster_dir}/config/manifest.json"
hardware="$(read_manifest_value "${manifest}" hardwareLayout)"
partitions="$(read_manifest_value "${manifest}" partitionLayout)"
frontend_log="${cluster_dir}/logs/${mode}-frontend-restart.log"
setsid java -Xms128m -Xmx512m -XX:+ExitOnOutOfMemoryError \
  -cp "${BLAST_JAR}" com.github.ambry.frontend.AmbryFrontendMain \
  --hardwareLayoutFilePath "${hardware}" \
  --partitionLayoutFilePath "${partitions}" \
  --serverPropsFilePath "${cluster_dir}/config/frontend-${mode}.properties" \
  >"${frontend_log}" 2>&1 &
printf '%s\n' "$!" > "${cluster_dir}/pids/frontend.pid"
wait_for_port 1174 120

blob_id="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["blob_id"])' \
  "${output}/smoke_result.json")"
status="$(curl --noproxy '*' -sS -o "${output}/get-after-frontend-restart.body" -w '%{http_code}' \
  "http://127.0.0.1:1174/${blob_id#/}")"
printf '%s\n' "${status}" > "${output}/get-after-frontend-restart.status"
[[ "${status}" == "410" ]] || {
  echo "expected deleted blob to remain 410 after frontend restart; got ${status}" >&2
  exit 1
}
echo "smoke test passed, including frontend restart and deleted GET"
