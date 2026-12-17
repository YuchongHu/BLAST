#!/usr/bin/env bash
# Launch a disposable, namespace-isolated 7-OSD Ceph cluster (1 MON, 1 MGR, 7 BlueStore OSDs)
# and verify BLAST weighted pools (RF3 + EC 4+2), multi-version weights across OSD out/in,
# and cold client readback using the Sep 16 submitted codebase.
set -euo pipefail
[[ $# == 1 ]] || { echo "usage: bash $0 /absolute/ceph/ninja-build" >&2; exit 2; }
src=$(realpath "$(dirname "$0")/../..")
b=$(realpath "$1")
cache=$b/CMakeCache.txt
[[ -r $cache ]] || { echo "missing $cache" >&2; exit 1; }
grep -Fxq "CMAKE_HOME_DIRECTORY:INTERNAL=$src" "$cache" ||
    { echo "refusing build configured from a different source tree" >&2; exit 1; }
targets=(ceph-mon ceph-osd ceph-mgr monmaptool ceph-conf ceph-authtool
         cls_rbd cls_lock cython_rados cython_rbd cython_cephfs ec_jerasure compressor_plugins crypto_plugins)
missing=()
for t in WITH_MGR WITH_RBD WITH_BLUESTORE; do
    grep -Fxq "$t:BOOL=ON" "$cache" || missing+=("-D$t=ON")
done
for f in ceph ceph-mon ceph-mgr ceph-osd ceph-conf monmaptool ceph-authtool; do
    [[ -x $b/bin/$f ]] || missing+=("bin/$f")
done
for f in libceph-common.so librados.so librbd.so libcls_rbd.so libcls_lock.so libec_jerasure.so; do
    [[ -f $b/lib/$f ]] || missing+=("lib/$f")
done
for f in rados rbd cephfs; do
    compgen -G "$b/lib/cython_modules/lib.3/$f.*.so" >/dev/null || missing+=("cython_$f")
done
if (( ${#missing[@]} )); then
    printf 'NOT RUN: missing requirements: %s\n' "${missing[*]}" >&2
    printf 'Build: cmake --build %q --target %s\n' "$b" "${targets[*]}" >&2
    exit 1
fi
plan=$(ninja -n -C "$b" "${targets[@]}")
[[ $plan == *"ninja: no work to do." ]] ||
    { echo "NOT RUN: rebuild targets from this checkout" >&2; exit 1; }
python=$(sed -n 's/^Python3_EXECUTABLE:FILEPATH=//p' "$cache")
[[ -x $python && $src != /tmp/* && $python != /tmp/* ]] ||
    { echo "source and configured interpreter must remain visible with private /tmp" >&2; exit 1; }

run=$(mktemp -d /var/tmp/blast-local.XXXXXXXX)
printf 'Private run directory (retained): %s\n' "$run"
mkdir "$run/build"
if git -C "$src" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    git -C "$src" rev-parse HEAD > "$run/source-head"
    git -C "$src" status --short -- src > "$run/source-status"
elif [[ -r "$src/src/.git_version" ]]; then
    head -n 1 "$src/src/.git_version" > "$run/source-head"
    : > "$run/source-status"
else
    echo "tarball" > "$run/source-head"
    : > "$run/source-status"
fi
sha256sum "$b"/bin/{ceph,ceph-mon,ceph-mgr,ceph-osd} "$b"/lib/{librados,librbd,libcls_rbd,libec_jerasure}.so \
    "$b"/lib/cython_modules/lib.3/{rados,rbd,cephfs}.*.so > "$run/build.sha256"

# Isolated user/net/pid/mount namespace so this test never touches host networking or configs.
# Do NOT export CEPH_KEYRING during vstart.sh (it overrides ceph-mgr's $mgr_data/keyring).
exec env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin HOME="$run" LC_ALL=C USER=blastae \
    PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1 BLAST_HOST_NET="$(readlink /proc/self/ns/net)" \
    timeout -k 10s 30m unshare --user --map-root-user --net --pid --fork --kill-child \
    --mount --propagation private --mount-proc bash -euc '
        src=$1 b=$2 run=$3 python=$4
        cd "$run"
        mount --bind "$b" build
        mount -o remount,bind,ro build
        mount -t tmpfs tmpfs /tmp
        mount -t tmpfs tmpfs /run
        ip link set lo up
        export CEPH_ROOT="$src" CEPH_BUILD_DIR="$run/build" CEPH_DIR="$run"
        export CEPH_CONF="$run/ceph.conf"
        export MGR_PYTHON_PATH="$src/src/pybind/mgr"
        export LD_LIBRARY_PATH="$run/build/lib:$run/build/external/lib:$run/build/ae-runtime/lib"
        export PYTHONPATH="$run/build/lib/cython_modules/lib.3:$src/src/pybind:$src/src/python-common:$run/build/ae-runtime/python"
        export CEPH_ASOK_DIR="$run/out" CEPH_PORT=41000 CEPH_DEV=1
        export MON=1 MGR=1 OSD=7 MDS=0 FS=0 RGW=0 NFS=0
        bash "$src/src/vstart.sh" -n -i 127.0.0.1 --bluestore --without-dashboard \
            -o "bluestore block size = 4294967296" -o "rbd cache = false" \
            -o "rbd validate pool = false" -o "mgr stats period = 1" \
            -o "osd pg stat report interval max = 2" \
            -o "mon mgr digest period = 1" -o "mon mgr beacon grace = 120" \
            -o "mon blast imbalance threshold = 0.02" > vstart.log 2>&1
        export CEPH_KEYRING="$run/keyring"
        exec "$python" -B -u "$src/ae/local/smoke_test.py" > evidence.jsonl 2> driver.err
    ' blastae "$src" "$b" "$run" "$python"
