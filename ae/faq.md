# Frequently Asked Questions and Troubleshooting

## General & Environment

### Q1: `quick` or `build-sim` fails with `Permission denied` when executing binaries in `/tmp`
Some servers mount `/tmp` with `noexec`. Point `TMPDIR` and `--out` to a writable, executable directory such as `/var/tmp`:
```bash
export TMPDIR=/var/tmp
./ae/run.sh quick
```

### Q2: Why does `git clone` not include `BLAST-python/crush/`?
`BLAST-python/.gitignore` excludes `crush/`. To make placement simulation reproducible from a clean Git checkout without external downloads, the 94 unmodified `python-crush` 1.0.36 source files and their SHA-256 checksums are bundled in `ae/simulation/python-crush-src.tar.xz` and `ae/simulation/sources.sha256`. Build them into any fresh directory with:
```bash
./ae/run.sh build-sim /var/tmp/blast-sim-build
```
Do **not** run `BLAST-python/install.sh` for AE; its legacy `requirements.txt` pins NumPy 1.12.1 and conflicts with Python 3.10/3.11.

### Q3: `./ae/run.sh plot` fails or asks about `matplotlib`
`ae/analysis/plot.py` uses **only the Python 3 standard library** and outputs SVG vector graphics plus an `index.html` gallery and `manifest.json`. It requires no `matplotlib` or third-party packages. Ensure the `--out` directory does not already exist (the script refuses to overwrite previous runs).

---

## Ceph Build & Local 7-OSD Cluster (`./ae/run.sh local`)

### Q4: `ae/local/smoke_cluster.sh` exits with `NOT RUN: missing requirements` or `rebuild targets from this checkout`
1. Ensure the build directory was configured directly from **this** checkout with `WITH_MGR=ON`, `WITH_RBD=ON`, `WITH_BLUESTORE=ON`, and `WITH_CEPHFS=ON` (`ceph-mgr` imports the `cephfs` Cython extension at startup). Use `./ae/run.sh build-ceph /var/tmp/blast-ceph-build`.
2. Re-run `ninja` on the required targets if any files under `src/` were touched.

### Q5: `vstart.sh` fails starting `ceph-mgr` with `handle_auth_bad_method`
Exporting `CEPH_KEYRING` in the shell environment before launching `vstart.sh` overrides `ceph-mgr`'s default `$mgr_data/keyring` path, forcing `ceph-mgr` to read the admin keyring (which lacks `[mgr.x]`). `ae/local/smoke_cluster.sh` keeps `CEPH_KEYRING` unset during `vstart.sh` and exports it only for the client driver afterwards.

### Q6: `bin/ceph` fails with `PackageNotFoundError: No package metadata was found for prettytable`
`prettytable` queries `importlib.metadata` at import time. If staging Python dependencies into `<build>/ae-runtime/python` without system `apt` packages, copy both the package directories **and** their corresponding `*.egg-info` / `*.dist-info` directories.

### Q7: `ae/local/smoke_cluster.sh` fails on `unshare` (`Operation not permitted`)
The local cluster launcher uses unprivileged user, network, PID, and mount namespaces so it never collides with host networking or existing Ceph configs. Check `sysctl kernel.unprivileged_userns_clone` (or AppArmor userns restrictions) or run inside a standard Ubuntu 22.04 VM.

### Q8: `ceph osd pool create ... --weighted-hash` uses threshold `0.03` instead of the paper's `0.02`
The Ceph MON default option `mon_blast_imbalance_threshold` in `src/common/options/mon.yaml.in` is `0.03`. Before creating weighted pools to match §6.1 ($\lambda_{\text{target}} = 2\%$), explicitly set:
```bash
ceph config set mon mon_blast_imbalance_threshold 0.02
```
Then inspect the actual chosen `hash_func_num` in `ceph osd dump -f json`. Also note that `find_minimum_d` in the MON scans `d` in `1..100` and returns `-EINVAL` (`-22`) if no depth in `1..100` meets the target.

### Q9: Why does `ae/local/smoke_test.py` use `DATA_PGS=32` instead of `8` for the 7-OSD local test?
For EC(4,2) (`width=6`) across 7 OSDs, each PG omits exactly one OSD. With only 8 PGs, at least one OSD appears in all 8 PGs with 97.55% probability, imposing an irreducible imbalance floor of $7/6 - 1 = 16.67\%$ regardless of weights and causing `find_minimum_d` to return `-EINVAL`. Using `DATA_PGS=32` ensures full OSD coverage for both `rep3` and `ec42`.

---

## Cloud Experiments & Performance Measurement

### Q10: `ae/cloud/node.py` fails with `unexpected fio dependency` or `library checksum mismatch`
The benchmark harness verifies via `ldd $(which fio)` that `fio`'s `rbd` engine dynamically loads this fork's exact `librados.so` and `librbd.so` from `/opt/blast-ae/lib` (pinned by SHA-256 in the inventory JSON). Never substitute kernel RBD (`krbd` / `/dev/rbd*`), which bypasses userspace BLAST object-to-PG routing and creation-time version lookup.

### Q11: `ae/analysis/stats.py` reports `invalid-no-verified-migration-overlap` for `mgr-balancer` `on`
A `during-migration` measurement is valid **only** when target pool PGs remain actively remapping/backfilling with observable recovery progress throughout the entire concurrent `fio` window. If migration finishes mid-window, the round crosses a phase boundary and is rejected rather than mislabeled.

### Q12: Why does `ae/cloud/run.py` refuse write experiments?
Write benchmarks destroy data on target images. `ae/cloud/run.py` defaults to dry-run planning; live writes require `--execute`, a pinned cluster `fsid`, pinned `librados`/`librbd` digests, peak OSD utilization strictly below 85%, and `--write-scratch <exact-inventory-tag>`.

---

## Ambry Prototype

### Q13: Why did the legacy `d7_golden_vectors.json` fail on the current Java selector?
`d7_golden_vectors.json` was generated against an earlier SHA-256/mix64 selector before Ambry migrated to MurmurHash3 x64_128 + LSQR. `ambry/blast-experiments/scripts/check_d7_vectors.py` provides an independent Python reference for MurmurHash3 x64_128, validating all 100 entries in `d7_murmur3_vectors.json`, which `BlastStaticLayoutGeneratorTest` verifies with zero skips.

### Q14: `BlastStaticLayoutGeneratorTest` fails resolving `storage01`
The scale-16 layout fixture uses logical hostnames `storage01..storage16`. `ambry/blast-experiments/scripts/test_critical.sh` passes `-Djdk.net.hosts.file=<tmp>/hosts` automatically so no `/etc/hosts` changes are required. Always invoke tests through `test_critical.sh` rather than raw `./gradlew`.

### Q15: Why is Paper Figure 17 (Exp #12) marked unresolved instead of reproduced?
The accepted manuscript describes Exp #12 as a 10-round `fio` benchmark on Ambry, whereas the archived multi-host evidence under `ambry/blast-experiments/results/core-disk-domain/` consists of single-round HTTP POST/GET experiments (with `blast-d20` in a separate batch) whose disk imbalance and IOPS differ from Figure 17. Per AE integrity guidelines, the artifact provides the verified Ambry solver, Java selector/router tests, layout generator, and HTTP benchmark protocol (`ae/ambry/http.md`), while explicitly keeping Figure 17 outside the reproduced-results claims.

---

## Cloud Troubleshooting (Verified on 32-OSD Cluster)

### Q16: Why does `ae/cloud/deploy.py` preload `libjemalloc2` and set `osd memory target = 2147483648`?
Prebuilt Ceph binaries compiled with `-DALLOCATOR=libc` (glibc `malloc`) retain fragmented heap arenas across high-PG EC(4,2) runs even after BlueStore mempool caches drop below 10 MB, which can exhaust 16 GiB RAM on 4-OSD storage nodes (no swap) and stall `ceph-mon`/`sshd`. Preloading `libjemalloc2` (`MALLOC_CONF=dirty_decay_ms:5000,muzzy_decay_ms:5000`) together with `osd memory target = 2147483648` and `MALLOC_ARENA_MAX=2` returns freed heap pages to the kernel and kept >10 GiB RAM available per storage node across full EC(4,2) and failure-compensation runs.

### Q17: Why can `ceph osd out` return `-EINVAL` (`-22`) for Version 2 at high utilization when `mon_blast_imbalance_threshold = 0.02`?
`OSDMonitor::build_pg_weight_version` calls `find_minimum_d` against **uniform** OSD load rather than the combined post-compensation total (`occupied + remaining * A * P`). Because compensating weights at ~35–45% utilization intentionally skew incoming writes by more than 2% toward under-loaded OSDs, no `d` in `1..100` may satisfy `imbalance <= 0.02`, causing `-EINVAL`. Without modifying C++ source, temporarily raising the threshold before the topology change allows automatic Version 2 generation:
```bash
ceph config set mon mon_blast_imbalance_threshold 0.05
ceph osd out 0
# wait for recovery and Version 2 creation, then restore:
ceph config set mon mon_blast_imbalance_threshold 0.02
```
