#!/usr/bin/env bash
# Unified BLAST FAST '27 AE entry point (Sep 16 submitted codebase).
# Run from any directory. Relative output arguments are relative to the caller.
set -euo pipefail
umask 077
here=$(realpath "$(dirname "$0")")
root=$(dirname "$here")
export PYTHONDONTWRITEBYTECODE=1
unset CEPH_CONF CEPH_ARGS CEPH_KEYRING
cmd=${1:-help}
if (( $# )); then shift; fi
case "$cmd" in
  quick) exec python3 -IB "$here/quick.py" ;;
  verify)
    out=$(mktemp -d)
    trap 'rm -rf "$out"' EXIT
    echo "Test directory $out"
    cd "$root"
    g++ -std=c++17 -O2 -Isrc src/test/osd/{TestPgWeightLsqr,TestPgSample,TestMurmur3}.cc \
      -lgtest -lgtest_main -pthread -o "$out/check"
    "$out/check"
    python3 -m unittest discover -s ae/tests
    for pair in "64 2048" "252 8192" "7200 262144"; do
      read -r osds pgs <<< "$pair"
      python3 BLAST-python/BLAST/imbalance_estimate.py --osd_num "$osds" --pg_num "$pgs"
    done
    ;;
  ambry) exec bash "$here/ambry/run.sh" "$@" ;;
  build-sim) exec python3 -B -S "$here/simulation/build.py" --out "$@" ;;
  paired|sweep|d|dynamic|failure|heterogeneous|cern)
    exec python3 -IB "$here/simulation/run.py" --profile "$cmd" "$@" ;;
  ec42|variable)
    exec python3 -IB "$here/simulation/run_ext.py" --profile "$cmd" "$@" ;;
  upmap) exec python3 -IB "$here/simulation/upmap_sim.py" "$@" ;;
  solver) exec python3 -IB "$here/bench/solver.py" "$@" ;;
  build-ceph) exec bash "$here/env/build-ceph.sh" "$@" ;;
  package-ceph) exec bash "$here/env/package-ceph.sh" "$@" ;;
  unit)
    cd "${1:?build path required}"
    export LD_LIBRARY_PATH="$PWD/lib:${LD_LIBRARY_PATH:-}"
    for test in pg_weight_lsqr pg_sample murmur3 osdmap; do
      "bin/unittest_$test"
    done ;;
  local) exec bash "$here/local/smoke_cluster.sh" "$@" ;;
  mapping)
    b=$(realpath "${1:?build path required}")
    out=${2:?supply a new directory}
    cpu=${CPU:-$(python3 -Ic 'import os; print(min(os.sched_getaffinity(0)))')}
    mkdir "$out"
    echo "$cpu" > "$out/cpu.txt"
    bench="$b/bin/blast_bench_mapping"
    if [[ ! -x "$bench" ]]; then
      g++ -std=c++17 -O3 -DNDEBUG -I"$root/src" -I"$root/src/include" -I"$b/include" \
        "$here/bench/mapping.cc" \
        "$b/lib/libglobal.a" "$b/lib/libceph-common.so" "$b/lib/liberasure_code.a" \
        -Wl,-rpath,"$b/lib" -pthread -ldl -o "$out/blast_bench_mapping"
      bench="$out/blast_bench_mapping"
    fi
    LD_LIBRARY_PATH="$b/lib:${LD_LIBRARY_PATH:-}" taskset -c "$cpu" "$bench" > "$out/default.csv"
    LD_LIBRARY_PATH="$b/lib:${LD_LIBRARY_PATH:-}" taskset -c "$cpu" "$bench" --paper-scale > "$out/paper-scale.csv"
    exec python3 -IB "$here/bench/check.py" "$out" ;;
  trace) exec python3 -IB "$here/traces/check.py" "$@" ;;
  plot) exec python3 -IB "$here/analysis/plot.py" "$@" ;;
  deploy) exec python3 -IB "$here/cloud/deploy.py" "$@" ;;
  balance) exec python3 -IB "$here/cloud/experiments.py" balance "$@" ;;
  performance|latency) exec python3 -IB "$here/cloud/run.py" io "$@" ;;
  failure-cloud) exec python3 -IB "$here/cloud/experiments.py" failure "$@" ;;
  expansion-cloud) exec python3 -IB "$here/cloud/experiments.py" expansion "$@" ;;
  trace-cloud) exec python3 -IB "$here/cloud/experiments.py" trace "$@" ;;
  cloud) exec python3 -IB "$here/cloud/run.py" "$@" ;;
  cloud-ops) exec python3 -IB "$here/cloud/ops.py" "$@" ;;
  stats|collect) exec python3 -IB "$here/analysis/stats.py" "$@" ;;
  *) echo 'See README.md. Commands: quick verify ambry build-sim paired sweep d dynamic failure heterogeneous cern ec42 variable upmap solver build-ceph package-ceph unit local mapping trace plot deploy balance performance latency failure-cloud expansion-cloud trace-cloud cloud cloud-ops stats collect'
     [[ "$cmd" == help ]] ;;
esac
