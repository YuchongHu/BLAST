#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "$0")/common.sh"

mkdir -p "${BLAST_RUNTIME_ROOT}/build"
gradle_cache="${BLAST_GRADLE_USER_HOME:-/tmp/ambry-blast-gradle-cache}"
# This environment's JDK may omit the javadoc binary. Runtime classes and tests are built normally.
GRADLE_USER_HOME="${gradle_cache}" "${BLAST_REPO_ROOT}/gradlew" allJar -x javadoc --no-daemon

{
  echo "git_commit=$(git -C "${BLAST_REPO_ROOT}" rev-parse HEAD)"
  echo "jar_sha256=$(sha256sum "${BLAST_JAR}" | awk '{print $1}')"
  echo "jar_path=${BLAST_JAR}"
  echo "built_at_utc=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  java -version 2>&1 | sed 's/^/java_version=/'
  GRADLE_USER_HOME="${gradle_cache}" "${BLAST_REPO_ROOT}/gradlew" --version --no-daemon |
    sed 's/^/gradle_version=/'
} > "${BLAST_RUNTIME_ROOT}/build/build-info.txt"

echo "built ${BLAST_JAR}"
