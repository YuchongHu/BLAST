#!/usr/bin/env bash
set -euo pipefail
[[ $# == 1 ]] || { echo "usage: $0 BUILD_DIR" >&2; exit 2; }
root=$(realpath "$(dirname "$0")/../..")
build=$(realpath -m "$1")
[[ "$build" != "$root" && "$build" != /tmp/* && "$root" != /tmp/* ]] ||
  { echo 'Use a separate build and source outside /tmp for the isolated local cluster.' >&2; exit 2; }
cmake -S "$root" -B "$build" -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DPython3_EXECUTABLE:FILEPATH=/usr/bin/python3 -DWITH_SYSTEM_BOOST=ON \
  -DWITH_MGR=ON -DWITH_RBD=ON -DWITH_BLUESTORE=ON -DALLOCATOR=libc \
  -DWITH_MGR_DASHBOARD_FRONTEND=OFF -DWITH_GRAFANA=OFF -DWITH_TESTS=ON \
  -DWITH_RADOSGW=OFF -DWITH_CEPHFS=ON -DWITH_LIBCEPHFS=ON \
  -DWITH_LIBCEPHSQLITE=OFF -DWITH_OPENLDAP=OFF -DWITH_FUSE=OFF \
  -DWITH_RDMA=OFF -DWITH_MANPAGE=OFF -DWITH_KRBD=OFF -DWITH_LTTNG=OFF \
  -DWITH_BABELTRACE=OFF -DWITH_JAEGER=OFF -DWITH_GSSAPI=OFF \
  -DWITH_FIO=OFF -DWITH_BROTLI=OFF
ninja -C "$build" -j "${JOBS:-4}" ceph-mon ceph-osd ceph-mgr monmaptool ceph-conf \
  ceph-authtool cls_rbd cls_lock cython_rados cython_rbd cython_cephfs ec_jerasure \
  compressor_plugins crypto_plugins rbd rados osdmaptool crushtool \
  unittest_osdmap unittest_pg_sample unittest_murmur3 unittest_pg_weight_lsqr
