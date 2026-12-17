#!/usr/bin/env bash
set -euo pipefail

repo="$(cd "$(dirname "$0")/../.." && pwd)"
if (( $# )); then
  mkdir -- "$1"
  output="$(cd "$1" && pwd)"
  shift
else
  output="$(mktemp -d "${TMPDIR:-/tmp}/ambry-blast-layouts.XXXXXX")"
fi
echo "Output directory: ${output}"
cd "${repo}"
export GRADLE_USER_HOME="${BLAST_GRADLE_USER_HOME:-${GRADLE_USER_HOME:-$HOME/.gradle}}"
python3 -B blast-experiments/scripts/check_d7_vectors.py
# --rerun forces Java to populate the new directory even with a warm test cache.
BLAST_LAYOUT_OUTPUT_DIR="${output}" \
BLAST_SCALE16_LAYOUT_DIR="${repo}/blast-experiments/fixtures/scale16-profile-a" \
./gradlew "$@" :ambry-clustermap:test --rerun \
  --tests com.github.ambry.clustermap.BlastStaticLayoutGeneratorTest \
  --no-daemon

python3 -B blast_experiment/analyze_layouts.py --layout-dir "${output}" --output "${output}/summary.csv"
echo "Fresh layouts and static load analysis: ${output}"
