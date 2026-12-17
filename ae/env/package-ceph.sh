#!/usr/bin/env bash
# Package a relocatable /opt/blast-ae bundle from a completed Ceph Ninja build.
# Does not contact remote hosts or modify the build directory.
set -euo pipefail

usage() {
  cat >&2 <<'EOF'
usage: package-ceph.sh BUILD_DIR OUT_DIR [--replay-build DIR]
Creates OUT_DIR/blast-ceph-bundle.tar.gz (layout for /opt/blast-ae),
OUT_DIR/manifest.json, and OUT_DIR/SHA256SUMS.
EOF
  exit 2
}

(( $# >= 2 )) || usage
build=$(realpath "$1")
out=$(realpath -m "$2")
shift 2
replay=""
while (( $# )); do
  case "$1" in
    --replay-build)
      (( $# >= 2 )) || usage
      replay=$(realpath "$2")
      shift 2
      ;;
    *) usage ;;
  esac
done

root=$(realpath "$(dirname "$0")/../..")
cache=$build/CMakeCache.txt
[[ -r $cache ]] || { echo "missing $cache" >&2; exit 1; }
grep -Fxq "CMAKE_HOME_DIRECTORY:INTERNAL=$root" "$cache" || {
  echo "build was configured from a different source tree" >&2
  exit 1
}
[[ ! -e $out ]] || { echo "OUT_DIR already exists: $out" >&2; exit 1; }

bins=(ceph ceph-mon ceph-mgr ceph-osd ceph-authtool ceph-conf
      monmaptool osdmaptool crushtool rados rbd)
for b in "${bins[@]}"; do
  [[ -x $build/bin/$b ]] || { echo "missing binary: $build/bin/$b" >&2; exit 1; }
done
for f in libceph-common.so librados.so librbd.so libcls_rbd.so libcls_lock.so libec_jerasure.so; do
  [[ -e $build/lib/$f ]] || { echo "missing library: $build/lib/$f" >&2; exit 1; }
done
for mod in rados rbd cephfs; do
  compgen -G "$build/lib/cython_modules/lib.3/$mod.*.so" >/dev/null || {
    echo "missing cython module: $mod" >&2
    exit 1
  }
done

mkdir -p "$out"
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT

prefix=$stage/blast-ae
mkdir -p "$prefix"/{bin,lib,python/lib.3,mgr}

for b in "${bins[@]}"; do
  cp -a "$build/bin/$b" "$prefix/bin/"
done
if [[ -x $build/bin/blast_bench_mapping ]]; then
  cp -a "$build/bin/blast_bench_mapping" "$prefix/bin/"
fi
if [[ -n $replay ]]; then
  for rb in blast-ceph-replay blast-latency-merge; do
    [[ -x $replay/$rb ]] || { echo "missing replay binary: $replay/$rb" >&2; exit 1; }
    cp -a "$replay/$rb" "$prefix/bin/"
  done
fi

shopt -s nullglob
for lib in "$build"/lib/libceph*.so* "$build"/lib/librados*.so* "$build"/lib/librbd*.so* \
           "$build"/lib/libcls_*.so* "$build"/lib/libec_*.so* "$build"/lib/libos_*.so*; do
  cp -a "$lib" "$prefix/lib/"
done
if [[ -d $build/ae-runtime/lib ]]; then
  cp -a "$build"/ae-runtime/lib/*.so* "$prefix/lib/"
fi
cp -a "$build"/lib/cython_modules/lib.3/{rados,rbd,cephfs}.*.so "$prefix/python/"
cp -a "$build"/lib/cython_modules/lib.3/{rados,rbd,cephfs}.*.so "$prefix/python/lib.3/"

for py in "$root"/src/pybind/*.py; do
  cp -a "$py" "$prefix/python/"
done
if [[ -d $root/src/python-common/ceph ]]; then
  cp -a "$root/src/python-common/ceph" "$prefix/python/"
fi
if [[ -d $build/ae-runtime/python ]]; then
  cp -a "$build"/ae-runtime/python/. "$prefix/python/"
fi
cp -a "$root/src/pybind/mgr/." "$prefix/mgr/"
find "$prefix/python" "$prefix/mgr" -name '__pycache__' -type d -prune -exec rm -rf {} +

librados_real=$(readlink -f "$prefix/lib/librados.so")
librbd_real=$(readlink -f "$prefix/lib/librbd.so")
librados_sha=$(sha256sum "$librados_real" | awk '{print $1}')
librbd_sha=$(sha256sum "$librbd_real" | awk '{print $1}')
if git -C "$root" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  git_head=$(git -C "$root" rev-parse HEAD)
  git_dirty=$(git -C "$root" status --short -- src | wc -l)
  git_branch=$(git -C "$root" rev-parse --abbrev-ref HEAD 2>/dev/null || echo "fast27-ae")
elif [[ -r "$root/src/.git_version" ]]; then
  git_head=$(head -n 1 "$root/src/.git_version")
  git_dirty=0
  git_branch="tarball"
else
  git_head="tarball"
  git_dirty=0
  git_branch="tarball"
fi

(
  cd "$prefix"
  find bin lib -maxdepth 2 \( -type f -o -type l \) | sort | while read -r rel; do
    if [[ -f $rel && ! -L $rel ]]; then
      sha256sum "$rel"
    fi
  done
) > "$prefix/SHA256SUMS"

cat > "$prefix/manifest.json" <<EOF
{
  "kind": "blast-ceph-bundle",
  "branch": "$git_branch",
  "source_head": "$git_head",
  "src_dirty_entries": $git_dirty,
  "target_prefix": "/opt/blast-ae",
  "libraries": {
    "librados": "$librados_sha",
    "librbd": "$librbd_sha"
  },
  "ubuntu_2204_runtime_apt": [
    "fio",
    "jq",
    "libaio1",
    "libboost-iostreams1.74.0",
    "libboost-program-options1.74.0",
    "libboost-python1.74.0",
    "libboost-thread1.74.0",
    "libcryptsetup12",
    "libfmt8",
    "liblz4-1",
    "libsnappy1v5",
    "libudev1",
    "libzstd1",
    "python3.10"
  ]
}
EOF

cp "$prefix/SHA256SUMS" "$out/SHA256SUMS"
cp "$prefix/manifest.json" "$out/manifest.json"
tar -C "$stage" -czf "$out/blast-ceph-bundle.tar.gz" blast-ae
sha256sum "$out/blast-ceph-bundle.tar.gz" > "$out/bundle.sha256"

echo "Packaged $out/blast-ceph-bundle.tar.gz"
echo "librados sha256: $librados_sha"
echo "librbd   sha256: $librbd_sha"
