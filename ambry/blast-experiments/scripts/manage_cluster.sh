#!/usr/bin/env bash
set -euo pipefail

experiment_root="$(cd "$(dirname "$0")/.." && pwd)"
export ANSIBLE_CONFIG="${experiment_root}/ansible.cfg"

usage() {
  cat <<'EOF'
Usage:
  manage_cluster.sh generate PROFILE_JSON OUTPUT_DIR
  manage_cluster.sh preflight PROFILE_JSON INVENTORY
  manage_cluster.sh deploy PROFILE_JSON INVENTORY GENERATED_DIR AMBRY_JAR
  manage_cluster.sh start INVENTORY MODE
  manage_cluster.sh status INVENTORY
  manage_cluster.sh stop INVENTORY

MODE: native | blast-full | blast-d7 | blast-d20
EOF
}

need_file() { test -f "$1" || { echo "missing file: $1" >&2; exit 2; }; }
profile_value() {
  python3 - "$1" "$2" <<'PY'
import json, sys
value = json.load(open(sys.argv[1], encoding="utf-8"))[sys.argv[2]]
print(value)
PY
}

command="${1:-}"
case "${command}" in
  generate)
    test "$#" = 3 || { usage; exit 2; }
    need_file "$2"
    exec python3 "${experiment_root}/scripts/generate_multihost.py" --profile "$2" --output "$3"
    ;;
  preflight)
    test "$#" = 3 || { usage; exit 2; }
    need_file "$2"; need_file "$3"
    storage_count="$(profile_value "$2" storageNodeCount)"
    client_count="$(profile_value "$2" clientCount)"
    exec ansible-playbook -i "$3" "${experiment_root}/deploy/playbooks/preflight.yml" \
      -e "expected_storage_count=${storage_count}" -e "expected_client_count=${client_count}"
    ;;
  deploy)
    test "$#" = 5 || { usage; exit 2; }
    need_file "$2"; need_file "$3"; test -d "$4" || { echo "missing generated directory: $4" >&2; exit 2; }; need_file "$5"
    test -f "$4/validation.json" && test -f "$4/manifest.json"
    test "$(profile_value "$2" profileId)" = "$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["profile"]["profileId"])' "$4/manifest.json")"
    data_name="ambry-$(profile_value "$2" profileId)"
    ansible-playbook -i "$3" "${experiment_root}/deploy/playbooks/preflight.yml" \
      -e "expected_storage_count=$(profile_value "$2" storageNodeCount)" \
      -e "expected_client_count=$(profile_value "$2" clientCount)"
    exec ansible-playbook -i "$3" "${experiment_root}/deploy/playbooks/deploy.yml" \
      -e "experiment_root=${experiment_root}" -e "generated_dir=$(realpath "$4")" \
      -e "ambry_jar=$(realpath "$5")" -e "data_directory_name=${data_name}"
    ;;
  start)
    test "$#" = 3 || { usage; exit 2; }
    need_file "$2"
    case "$3" in native|blast-full|blast-d7|blast-d20) ;; *) usage; exit 2 ;; esac
    exec ansible-playbook -i "$2" "${experiment_root}/deploy/playbooks/start.yml" -e "selector_mode=$3"
    ;;
  status)
    test "$#" = 2 || { usage; exit 2; }
    need_file "$2"
    exec ansible-playbook -i "$2" "${experiment_root}/deploy/playbooks/status.yml"
    ;;
  stop)
    test "$#" = 2 || { usage; exit 2; }
    need_file "$2"
    exec ansible-playbook -i "$2" "${experiment_root}/deploy/playbooks/stop.yml"
    ;;
  *) usage; exit 2 ;;
esac
