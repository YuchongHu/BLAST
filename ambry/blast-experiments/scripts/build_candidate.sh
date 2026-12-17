#!/usr/bin/env bash
set -euo pipefail

repo="$(cd "$(dirname "$0")/../.." && pwd)"
output="${1:-${repo}/blast-experiments/generated/build}"
gradle_cache="${BLAST_GRADLE_USER_HOME:-${GRADLE_USER_HOME:-$HOME/.gradle}}"
mkdir -p "${output}"
if [[ -e "${output}/ambry.jar" || -e "${output}/build-info.txt" ]]; then
  echo "Refusing to overwrite existing build in ${output}" >&2
  exit 2
fi
output="$(cd "${output}" && pwd)"
cd "${repo}"

GRADLE_USER_HOME="${gradle_cache}" "${repo}/gradlew" allJar -x javadoc --no-daemon
cp "${repo}/target/ambry.jar" "${output}/ambry.jar"
{
  echo "upstream_base_commit=2ff84c464bdf935197c0de19fa77ccc1ecc44c8d"
  echo "jar_sha256=$(sha256sum "${output}/ambry.jar" | awk '{print $1}')"
  echo "built_at_utc=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  java -version 2>&1 | sed 's/^/java=/'
} > "${output}/build-info.txt"
printf 'candidate=%s\n' "${output}/ambry.jar"
