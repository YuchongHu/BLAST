#!/usr/bin/env bash
set -euo pipefail

repo="$(cd "$(dirname "$0")/../.." && pwd)"
cd "${repo}"
export GRADLE_USER_HOME="${BLAST_GRADLE_USER_HOME:-${GRADLE_USER_HOME:-$HOME/.gradle}}"
layout_output="$(mktemp -d "${TMPDIR:-/tmp}/ambry-blast-static-layouts.XXXXXX")"
fixture="${repo}/blast-experiments/fixtures/scale16-profile-a"
trap 'rm -rf -- "${layout_output}"' EXIT

if [[ ${1:-} == --focused ]]; then
  shift
  router_tests=(
    --tests '*PutOperationTest.testPartitionMappingKeyLifecycle'
    --tests '*PutOperationTest.testSlippedPutsWithServerErrors'
    --tests '*GetBlobOperationTest.testGetUsesBlobIdPartitionWithoutSelection*'
    --tests '*DeleteManagerTest.testDeleteUsesBlobIdPartitionWithoutSelection'
  )
  status=PASSED_FOCUSED_TESTS
else
  router_tests=(
    --tests com.github.ambry.router.PutOperationTest
    --tests com.github.ambry.router.GetBlobOperationTest
    --tests com.github.ambry.router.DeleteManagerTest
  )
  status=PASSED_CRITICAL_TESTS
fi

python3 -B blast-experiments/scripts/check_d7_vectors.py
BLAST_LAYOUT_OUTPUT_DIR="${layout_output}" \
BLAST_SCALE16_LAYOUT_DIR="${fixture}" \
"${repo}/gradlew" "$@" \
  :ambry-clustermap:test --rerun \
  --tests com.github.ambry.clustermap.Murmur3HashTest \
  --tests com.github.ambry.clustermap.BlastPartitionSelectorTest \
  --tests com.github.ambry.clustermap.BlastStaticLayoutGeneratorTest \
  --no-daemon

python3 - "${repo}/ambry-clustermap/build/test-results/test/TEST-com.github.ambry.clustermap.BlastStaticLayoutGeneratorTest.xml" <<'PY'
import sys
import xml.etree.ElementTree as ET
suite = ET.parse(sys.argv[1]).getroot()
if int(suite.attrib.get("tests", 0)) != 2 or int(suite.attrib.get("failures", 0)) or int(suite.attrib.get("skipped", 0)):
    raise SystemExit("BlastStaticLayoutGeneratorTest must execute two tests with failures=0 and skipped=0")
print("BlastStaticLayoutGeneratorTest: tests=2 failures=0 skipped=0")
PY

"${repo}/gradlew" "$@" \
  :ambry-router:test --rerun \
  "${router_tests[@]}" \
  --no-daemon

echo "${status}"
echo "NOT_RUN_EXTERNAL_FIXTURE: MySQL-backed Repair Requests tests"
