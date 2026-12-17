# BLAST placement experiments

These tests create new CRUSH maps and place individual 4 MiB objects in memory.
They use the fork's C++ solver, sampler and scoring hash. A placement simulation
can measure storage imbalance and CPU work per object. It cannot measure Ceph
IOPS, p99 latency, migration time, or correctness of RBD reads across epochs.

## Start here

Use a little-endian Linux host with 32-bit C `int`, 1 CPU, 2 GiB RAM and
at least 100 MiB of free scratch space. We tested Ubuntu 22.04 x86-64, GCC
11.4, Boost 1.74, CMake 3.22 and CPython 3.10 and 3.11. On Ubuntu, install
missing build prerequisites with `sudo apt-get install build-essential cmake
libboost-dev python3-dev`. Use a Python with matching development headers.
The build uses no package downloads and needs no root privileges.

From the repository root, run the following in the same shell. Choose a
workspace on an executable filesystem. Every output directory must be new.

```bash
work=$(mktemp -d)
echo "$work"
python3 -B -S ae/simulation/build.py --out "$work/build"
python3 -B -S ae/simulation/run.py --build "$work/build" --out "$work/paired"
python3 -B -S ae/simulation/verify.py --build "$work/build" --paired "$work/paired"
cat "$work/paired/results.csv"
```

On a Xeon Silver 4214, building took about 43 seconds and 476 MiB peak RSS.
The paired test took about 11 seconds and 22 MiB. Verification took a few
seconds. The `-S` switch excludes the installed Python site packages. The
extension also works with separate scripts via `PYTHONPATH="$work/build"`
when run with the same Python ABI. Those other scripts may need their own
dependencies.

The default run uses 32 modeled OSDs, 4 per host, 1,024 PGs, pool 3,
three replicas on separate hosts and 32 GiB per OSD. The common key stream
is `q9-0`, `q9-1`, ... Each policy stops as soon as **one** OSD reaches
85% utilization. The number of writes therefore differs by policy.

| Policy | Objects at first crossing | Imbalance (%) |
|---|---:|---:|
| Jenkins baseline without mgr-balancer | 61,802 | 20.195 |
| WRH-full | 72,234 | 2.836 |
| WRH-d with d = 7 | 71,807 | 3.448 |

These are measured smoke-test values for this specific input. Check counts
exactly and compare percentages to the displayed rounding. For a different
layout or capacity, inspect the output and the direction of the effect. The
small model has more sampling noise than a 1 TB OSD. The verification step recomputes the Jenkins baseline using the Python binding,
checks a known CRUSH topology fingerprint, and compares LSQR weights and all
sampled PG counts against the standalone [C++ driver](../quick_driver.cc).

## Other profiles

Run any subset. The first three commands take about 16, 1 and 1 seconds,
respectively, on our test host. The smaller heterogeneous test takes about
19 seconds. Allow several minutes per large sweep or CERN run. These are
single deterministic trials. The storage capacities below describe the
model and consume no equivalent physical disk space.

```bash
python3 -B -S ae/simulation/run.py --build "$work/build" --profile d --out "$work/d"
python3 -B -S ae/simulation/run.py --build "$work/build" --profile dynamic --out "$work/expand"
python3 -B -S ae/simulation/run.py --build "$work/build" --profile failure --out "$work/fail"
python3 -B -S ae/simulation/run.py --build "$work/build" --profile heterogeneous --capacity-gib 4 --out "$work/hetero"
python3 -B -S ae/simulation/run.py --build "$work/build" --profile sweep --out "$work/sweep"
python3 -B -S ae/simulation/run.py --build "$work/build" --profile cern --out "$work/cern"
```

| Profile and paper context | What the test covers |
|---|---|
| `paired`, Fig. 6(a) | Compare three replica-placement policies on one shared CRUSH layout. No mgr-balancer. |
| `d`, Fig. 12 | Use 32 OSDs and d from 1 to 500 at ten points. Expect a large early reduction in imbalance and rising CPU cost. Individual points can be non-monotone. |
| `failure`, Fig. 13 | Start with 64 OSDs and 2,048 PGs. Set the CRUSH override weight of OSD 63 or both 62 and 63 to zero. Report the 63 or 62 surviving OSDs. |
| `dynamic`, Fig. 14 | Start with 32 OSDs and 1,024 PGs. Add 4 or 32 OSDs. Keep the PG count fixed. |
| `heterogeneous`, Fig. 15 | Simulate 32, 48 and 64 OSDs with 1,024, 1,024 and 2,048 PGs. Per-host capacities and CRUSH weights follow 1:2:3:4. Set the solver target to 3 times each disk's capacity share. The example uses 4, 8, 12 and 16 GiB. |
| `sweep`, Figs. 2–3 | Baseline only. Evaluate all nine OSD scales from 40 to 7,200 and a small subset of the PG sweep at 80, 160 and 320 OSDs with 2^12, 2^14 and 2^16 PGs. This subset cannot validate the high-PG plateau. |
| `cern`, Fig. 6(d) | Use 7,200 OSDs and 262,144 PGs for the baseline and d = 15. No full all-PG scan or mgr-balancer simulation. |

The two large profiles stop at **100% peak** following §3.2, including
the CERN simulation referenced by §6.1. All others stop at **85% peak**.
Write granularity allows a single replica's rounding at the crossing.
Use `--capacity-gib 1024` to model a larger 1 TiB disk or `--pool 1`
to change the layout. The PG counts used for the OSD sweep are the explicit
pairs in `run.py:SCALES`. Neither a reduced capacity nor this choice of
pool is established as the original paper input. These experiments cannot
supply the ten independent measurements and Student-t intervals of §6.1.

### Dynamic controls

For both topology changes, prefill to 50% **peak** with d = 7. This prefill
is a lightweight test choice. Freeze all existing object-to-PG choices, then
project their integer counts through the new CRUSH map. Compare two policies
for incoming writes, both using d = 7. The `static` control solves on the new
topology without accounting for prior data. The `compensated` run calls
`ceph_pg_weight::compensation_target` with the original weights, actual
replica volume divided by the expanded or surviving capacity, and the MON
planning target of 1.0. This planning target differs from the 85% peak
stopping rule. The driver checks that both policies start with identical
prefill counts and remapped loads. No PG splits, live recovery, metadata
updates, or data migration are timed.

For the default input the static and compensated imbalance values were
5.389% and 3.459% after 32 to 36 expansion, 12.853% and 7.909% after
32 to 64 expansion, 7.448% and 5.733% after one failure, and 7.287%
and 5.439% after two. These controls measure the effect of steering incoming objects. They do not
implement the paper's migration baselines.

## Reading results and diagnosing failures

* `results.csv` records each layout hash, observed object count, peak,
  imbalance, solver diagnostics and time. The per-case JSON includes the
  integer replica load, capacity in replica slots, PG counts and weights.
  The driver and wrapper check the weight bounds and sum, per-PG host
  separation, replica conservation and first peak crossing. Equation (4)
  uses 100 × (max utilization / arithmetic mean utilization − 1), including
  heterogeneous disks. The layout digest covers ordered little-endian
  32-bit OSD IDs in PG order.
* The native headers [pg_weight_lsqr.h](../../src/osd/pg_weight_lsqr.h)
  and [pg_sample.h](../../src/osd/pg_sample.h) supply damped LSQR with
  damping 1e-6, bounded normalization and sampling. The score follows
  [OSDMap.cc](../../src/osd/OSDMap.cc) with the same MurmurHash3 seeds.
  The Jenkins function is compiled from [ceph_hash.cc](../../src/common/ceph_hash.cc).
  Power-of-two PG counts allow the baseline to use the low-bit mask.
* `d` is the actual forced depth (0 for the baseline). `auto_d` separately
  reports the solver's 2% estimate over depths 1–100. 0 means unused on
  the baseline or heterogeneous case. A negative result means no qualifying
  depth was returned. For example, pool 3 yields 8 in the paired run and
  −22 for compensated 32 to 36 and 64 to 62. A MON using that search can
  reject an update. The fixed-depth experiments deliberately measure the
  paper's chosen d and do not demonstrate that automatic selection always
  reproduces it.
* `ns_per_object` includes key creation, placement and in-memory counters
  for new writes. It excludes topology setup, solving and prefill. Do not
  compare these timings to end-to-end Ceph times or Fig. 11 ratios.
* For a build error inspect `build.log` under the requested build directory.
  Retain failed outputs for diagnosis and choose a fresh directory on retry.
  A Python ABI mismatch requires a rebuild with that interpreter. Avoid
  `BLAST-python/install.sh` for this workflow. The script uses a different
  build setup and cleans files in its working directory.

## Source provenance and notices

`python-crush-src.tar.xz` contains 94 unmodified files from the local
BLAST-python fork of python-crush 1.0.36. The archive includes the binding,
translation units, their Linux header dependencies, CMake configuration,
package metadata, authors and GPLv3 license. It excludes build products,
test data and unrelated Ceph sources. These files would otherwise be
absent from a Git checkout because `BLAST-python/.gitignore` excludes
`crush/`. The individual file hashes in `sources.sha256` use paths relative
to `BLAST-python/`. The builder verifies them before compilation.

The build selects Ceph's existing spinlock option `NO_ATOMIC_OPS` for
reference counters. It applies two binding fixes only to the extracted
copy in the new directory, initializing a cleanup flag for disabled
choose-args allocation and preventing an extra reference to each returned
Python integer. Neither affects CRUSH choices. Inspect the pristine sources
with `tar -tf ae/simulation/python-crush-src.tar.xz`. Preserve the included
license, per-file copyright notices and the repository's
[COPYING](../../COPYING), [LGPL 2.1](../../COPYING-LGPL2.1),
[LGPL 3](../../COPYING-LGPL3), [GPL 2](../../COPYING-GPL2) and
[python-crush license](../../BLAST-python/LICENSE) with any redistribution.
