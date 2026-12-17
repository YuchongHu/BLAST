#!/usr/bin/env bash
set -euo pipefail

port="${1:?frontend port is required}"
case "${port}" in 1274|1275|1276|1277) ;; *) exit 2 ;; esac

root=/opt/ambry-blast
host="$(hostname -s)"
mode="$(<"${root}/run/current-mode")"
case "${mode}" in native|blast-full|blast-d7|blast-d20) ;; *) exit 3 ;; esac
source_props="${root}/config/frontend-${mode}.properties"
runtime_props="${root}/run/frontend-${host}-${port}.properties"
stats="${root}/stats/${mode}/${host}-${port}.csv"

test -f "${source_props}"
mkdir -p "${root}/run" "${root}/logs" "${root}/stats/${mode}" "${root}/diagnostics/frontend-${host}-${port}"
sed -e "s/HOSTNAME/${host}/g" -e "s/FRONTEND_PORT/${port}/g" \
  -e "s#STATS_FILE.csv#${host}-${port}.csv#g" "${source_props}" > "${runtime_props}"
rm -f "${stats}"

exec /usr/bin/java -Xms1g -Xmx4g -XX:MaxDirectMemorySize=2g \
  -XX:+ExitOnOutOfMemoryError -XX:+HeapDumpOnOutOfMemoryError \
  -XX:HeapDumpPath="${root}/diagnostics/frontend-${host}-${port}/heap.hprof" \
  -Xlog:gc*:file="${root}/diagnostics/frontend-${host}-${port}/gc.log":time,uptime,level,tags:filecount=3,filesize=64M \
  -Dambry.log.file="${root}/logs/frontend-${host}-${port}.log" \
  -cp "${root}/lib/ambry.jar" com.github.ambry.frontend.AmbryFrontendMain \
  --serverPropsFilePath "${runtime_props}" \
  --hardwareLayoutFilePath "${root}/config/HardwareLayout.json" \
  --partitionLayoutFilePath "${root}/config/PartitionLayout.json"
