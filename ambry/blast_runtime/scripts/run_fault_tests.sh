#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "$0")/common.sh"

nodes="${1:-3}"
validate_nodes "${nodes}"
cluster_dir="$(cluster_dir_for_nodes "${nodes}")"
fault_dir="${cluster_dir}/results/faults"
mkdir -p "${fault_dir}"

# Test one logical server down while the BLAST frontend remains up.
server_pid_file="${cluster_dir}/pids/server-node01.pid"
server_pid="$(<"${server_pid_file}")"
pid_matches_experiment "${server_pid}"
kill "${server_pid}"
deadline=$((SECONDS + 30))
while kill -0 "${server_pid}" 2>/dev/null && (( SECONDS < deadline )); do sleep 1; done
rm -f -- "${server_pid_file}"
python3 "${BLAST_RUNTIME_ROOT}/scripts/runtime_client.py" smoke \
  --output-dir "${fault_dir}/one-node-down"

"${BLAST_RUNTIME_ROOT}/scripts/stop_cluster.sh" --nodes "${nodes}"

make_fault_config() {
  local kind="$1"
  local weight_file="$2"
  local output="${cluster_dir}/config/frontend-fault-${kind}.properties"
  awk -v replacement="${weight_file}" '
    /^blast.partition.weights.file=/ { print "blast.partition.weights.file=" replacement; next }
    { print }
  ' "${cluster_dir}/config/frontend-blast.properties" > "${output}"
  printf '%s\n' "${output}"
}

printf '{broken\n' > "${cluster_dir}/config/weights-corrupt.json"
corrupt_props="$(make_fault_config corrupt "${cluster_dir}/config/weights-corrupt.json")"
BLAST_FRONTEND_PROPS_OVERRIDE="${corrupt_props}" \
  "${BLAST_RUNTIME_ROOT}/scripts/start_cluster.sh" --nodes "${nodes}" --mode blast
python3 "${BLAST_RUNTIME_ROOT}/scripts/runtime_client.py" smoke \
  --output-dir "${fault_dir}/corrupt-weights"
rg -n 'safely fall back to Ambry Uniform' "${cluster_dir}/logs/blast-frontend.log" \
  > "${fault_dir}/corrupt-weights-fallback.log"
"${BLAST_RUNTIME_ROOT}/scripts/stop_cluster.sh" --nodes "${nodes}"

python3 - "${cluster_dir}/config/weights.json" "${cluster_dir}/config/weights-wrong-fingerprint.json" <<'PY'
import json
import sys
data = json.load(open(sys.argv[1], encoding="utf-8"))
data["layoutFingerprint"] = "sha256:" + "0" * 64
with open(sys.argv[2], "w", encoding="utf-8") as stream:
  json.dump(data, stream, indent=2)
PY
mismatch_props="$(make_fault_config mismatch "${cluster_dir}/config/weights-wrong-fingerprint.json")"
BLAST_FRONTEND_PROPS_OVERRIDE="${mismatch_props}" \
  "${BLAST_RUNTIME_ROOT}/scripts/start_cluster.sh" --nodes "${nodes}" --mode blast
python3 "${BLAST_RUNTIME_ROOT}/scripts/runtime_client.py" smoke \
  --output-dir "${fault_dir}/fingerprint-mismatch"
rg -n 'layoutFingerprint does not match|safely fall back' "${cluster_dir}/logs/blast-frontend.log" \
  > "${fault_dir}/fingerprint-mismatch-fallback.log"
"${BLAST_RUNTIME_ROOT}/scripts/stop_cluster.sh" --nodes "${nodes}"

echo "fault tests passed: one-node-down, corrupt weights, fingerprint mismatch"
