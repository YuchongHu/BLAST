#!/usr/bin/env bash
set -euo pipefail

disk="${1:?disk index 1..4 is required}"
case "${disk}" in 1|2|3|4) ;; *) exit 2 ;; esac

root=/opt/ambry-blast
host="$(hostname -s)"
port=$((6766 + disk))
props="${root}/config/server-${host}-${port}.properties"
mount="/mnt/ambry-disk${disk}"
data_name="$(<"${root}/config/data-directory-name")"
data="${mount}/${data_name}"
diag="${root}/diagnostics/${host}-${port}"

mountpoint -q "${mount}"
test -f "${props}"
test -d "${data}" && test -w "${data}" && test ! -L "${data}"
test "$(findmnt -n -T "${data}" -o TARGET)" = "${mount}"
mkdir -p "${root}/logs" "${root}/run" "${diag}"

exec /usr/bin/java -Xms2g -Xmx6g -XX:MaxDirectMemorySize=2g \
  -XX:+ExitOnOutOfMemoryError -XX:+HeapDumpOnOutOfMemoryError \
  -XX:HeapDumpPath="${diag}/heap.hprof" \
  -Xlog:gc*:file="${diag}/gc.log":time,uptime,level,tags:filecount=3,filesize=64M \
  -Djava.io.tmpdir="${root}/run" \
  -Dambry.log.file="${root}/logs/${host}-${port}.log" \
  -cp "${root}/lib/ambry.jar" com.github.ambry.server.AmbryMain \
  --serverPropsFilePath "${props}" \
  --hardwareLayoutFilePath "${root}/config/HardwareLayout.json" \
  --partitionLayoutFilePath "${root}/config/PartitionLayout.json"
