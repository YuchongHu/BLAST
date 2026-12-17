#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
layout_dir="${repo_root}/blast_experiment/layouts"
result_dir="${repo_root}/blast_experiment/results/cluster_scale_sensitivity"
gradle_cache_dir="${BLAST_GRADLE_USER_HOME:-/tmp/ambry-blast-gradle-cache}"

cd "${repo_root}"

BLAST_LAYOUT_OUTPUT_DIR="${layout_dir}" \
GRADLE_USER_HOME="${gradle_cache_dir}" \
  ./gradlew :ambry-clustermap:test \
  --tests com.github.ambry.clustermap.BlastStaticLayoutGeneratorTest --no-daemon

python_command=(python3)
if ! python3 -c 'import numpy' >/dev/null 2>&1; then
  dependency_dir="${BLAST_PYTHON_DEPS:-/tmp/ambry-blast-python-deps}"
  if ! PYTHONPATH="${dependency_dir}" python3 -c 'import numpy' >/dev/null 2>&1; then
    mkdir -p "${dependency_dir}"
    if ! PYTHONPATH="${dependency_dir}" python3 -m pip --version >/dev/null 2>&1; then
      get_pip_path="${dependency_dir}/get-pip.py"
      env -u HTTP_PROXY -u HTTPS_PROXY -u ALL_PROXY \
        -u http_proxy -u https_proxy -u all_proxy \
        curl -fsSL https://bootstrap.pypa.io/get-pip.py -o "${get_pip_path}"
      env -u HTTP_PROXY -u HTTPS_PROXY -u ALL_PROXY \
        -u http_proxy -u https_proxy -u all_proxy \
        python3 "${get_pip_path}" --target "${dependency_dir}"
    fi
    env -u HTTP_PROXY -u HTTPS_PROXY -u ALL_PROXY \
      -u http_proxy -u https_proxy -u all_proxy \
      PYTHONPATH="${dependency_dir}" python3 -m pip install \
      --target "${dependency_dir}" -r blast_experiment/requirements.txt
  fi
  python_command=(env "PYTHONPATH=${dependency_dir}" python3)
fi

"${python_command[@]}" blast_experiment/cluster_scale_experiment.py \
  --layout-dir blast_experiment/layouts/cluster_scale_sensitivity \
  --output-dir "${result_dir}"

legacy_result="$(mktemp /tmp/ambry-blast-summary.XXXXXX.csv)"
"${python_command[@]}" blast_experiment/analyze_layouts.py \
  --layout-dir blast_experiment/layouts \
  --output "${legacy_result}"
cmp "${legacy_result}" blast_experiment/results/summary.csv

"${python_command[@]}" blast_experiment/cluster_scale_experiment.py \
  --layout-dir blast_experiment/layouts/cluster_scale_sensitivity \
  --output-dir "${result_dir}" \
  --check-only

echo "Cluster-scale experiment completed successfully: ${result_dir}"
