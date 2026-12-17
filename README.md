# BLAST: Balancing Ceph Storage via Proactive Imbalance Compensation (FAST '27 Artifact)

This repository contains the prototype implementations, placement simulator, microbenchmarks, local cluster verification suite, and cloud evaluation harness for our FAST '27 paper:

> **BLAST: Balancing Ceph Storage via Proactive Imbalance Compensation** (FAST '27, Paper #69)

* **Target Badges:** Artifacts Available, Artifacts Functional, Results Reproduced (tiered evaluation; see [ae/claims.csv](ae/claims.csv) for claim-by-claim status and disclosed discrepancies).
* **Accepted Manuscript:** Verified against the accepted FAST '27 Fall submission PDF (`7dc8d16fea77ba6a44e4939e91df3bcf144f3fff9410bfecb31f13df9c46a058`, 85% peak stop rule in Exp #1, up to 27.5 pp imbalance reduction over Ceph without `mgr-balancer`, up to 95.6% write IOPS improvement over Ceph with `mgr-balancer`).
* **Artifact Home Page & Obtaining the Code:**
  * Public repository: `https://github.com/YuchongHu/BLAST` (release tag `v17.2.6-blast-fast27-ae`).
  * For **Getting Started**, **Lightweight Simulation**, **Ambry**, and **Plotting** (no Ceph submodules required): `git clone https://github.com/YuchongHu/BLAST.git`
  * For **Full Ceph Source Build** (`./ae/run.sh build-ceph`): `git clone --recursive https://github.com/YuchongHu/BLAST.git` (or run `git submodule update --init --recursive` inside an existing clone), or extract the self-contained Zenodo source archive (which includes all submodules and `src/.git_version`).
* **Codebase Scope:** Preserves the exact Ceph 17.2.6 (Quincy) BLAST fork (`src/`) and Ambry v0.5.172 prototype from the submitted manuscript: LSQR weight optimization (§4.1), Weighted Rendezvous Hashing with $O(d)$ sampling and analytical *d*-selection (§4.2), and timestamp-indexed multi-version compensating weights (§4.3).
* **Supporting Documents:** [Hardware & Software Requirements](ae/requirements.md) · [Claim-to-Artifact Matrix](ae/claims.csv) · [FAQ & Troubleshooting](ae/faq.md) · [Placement Simulation Details](ae/simulation/README.md) · [Ambry Evaluation](ae/ambry/README.md) · [Ambry Multi-Host HTTP Protocol](ae/ambry/http.md) · [Third-Party Licenses](THIRD_PARTY.md).

All commands below run from the **repository root** and write outputs only to fresh directories so existing evidence is never overwritten.

---

## Getting Started Instructions

**Goal:** Verify BLAST's core C++ LSQR weight solver, active imbalance compensation, WRH-*d* vs. WRH-full placement, C++ and Python unit tests, Table 1 analytical estimates, Ambry static solver/D7 vectors, and offline CRUSH placement simulation on a single Linux server.

* **Hardware:** 2–4 vCPU, 2–8 GiB RAM, 1 GiB free disk space on an executable filesystem (outside `noexec` `/tmp`).
* **Software (Ubuntu 22.04):** `build-essential cmake libboost-dev python3-dev libgtest-dev` (no root, no network, no Ceph cluster needed).
* **Expected Runtime:** ~2–3 minutes total (well within 30 minutes).

### Step 1: 15-Second Placement Smoke Check (C++ Solver + WRH)
Compiles the repository's C++ solver/WRH driver against the fixed 32-OSD, 1,024-PG, 3-replica layout ([ae/pool1-layout.txt](ae/pool1-layout.txt)) and places 100,000 objects comparing equal-weight WRH vs. BLAST LSQR-weighted WRH across five values of *d*:

```bash
./ae/run.sh quick
```

**Expected output:**

| *d* | Equal-Weight WRH Imbalance (%) | BLAST LSQR WRH Imbalance (%) |
|---:|---:|---:|
| 1 | 19.168000 | 19.168000 |
| 7 | 20.309333 | 2.890667 |
| 8 | 20.746667 | 2.976000 |
| 12 | 21.642667 | 2.880000 |
| 1024 (full) | 21.024000 | 1.674667 |

*Scope:* Confirms weight bounds, unit sum ($\le 10^{-12}$), replica conservation, and active imbalance reduction from LSQR weights. Equal-weight WRH is an ablation control, not stock Ceph Jenkins or real disk I/O.

### Step 2: Core C++ & Python Unit Verification + Table 1
Runs 57 C++ GoogleTest checks (`TestPgWeightLsqr`, `TestPgSample`, `TestMurmur3`), the AE harness unit tests (`ae/tests`), and recomputes Paper Table 1 (Eq. 10):

```bash
./ae/run.sh verify
```

**Expected result:**
* `57 tests from 10 test suites` pass in C++.
* All `ae/tests` unit tests (`13 tests`) pass with 0 failures.
* Table 1 analytical estimates print exact matches:
  * 64 OSDs / 2,048 PGs: `29.4%`
  * 252 OSDs / 8,192 PGs: `33.7%`
  * 7,200 OSDs / 262,144 PGs: `40.3%`

### Step 3: Paired Placement Simulation Against Native Ceph Jenkins
Builds the bundled `python-crush` 1.0.36 sources offline (verifying 94 file SHA-256 digests), compares native Ceph Jenkins (`off`), `WRH-full`, and `WRH-d` (`d=7`) on a shared 32-OSD / 1,024-PG / 3-replica CRUSH map up to 85% peak OSD utilization, and cross-checks weights and sampled PG counts against the independent C++ driver:

```bash
WORK=$(mktemp -d /var/tmp/blast-ae-gs.XXXXXX)
./ae/run.sh build-sim "$WORK/sim"
./ae/run.sh paired --build "$WORK/sim" --out "$WORK/paired"
python3 -B -S ae/simulation/verify.py --build "$WORK/sim" --paired "$WORK/paired"
```

**Expected result:**
* `ceph` (native Jenkins, no balancer): `61,802` objects, `20.195%` imbalance.
* `full` (WRH-full, `d=1024`): `72,234` objects, `2.836%` imbalance.
* `d` (WRH-*d*, `d=7`, `auto_d=8`): `71,807` objects, `3.448%` imbalance.
* `verify.py` exits 0 with zero mismatches.

### Step 4: Ambry Python Solver & Independent D7 Reference Check
Validates the 10 Ambry solver tests, independently checks all 100 MurmurHash3 x64_128 D7 mapping vectors, and computes expected disk replica loads across all 30 bundled layouts:

```bash
./ae/run.sh ambry "$WORK/ambry"
```

**Expected result:** All 10 unit tests pass, all 100 D7 vectors match, and all 30 layouts satisfy weighted disk imbalance $\le 10^{-9}\%$ (down from `1.04%–12.28%` under uniform weights), printing `PASS: static expected loads only. No Ambry I/O.`

---

## Detailed Instructions

Each subsection below maps directly to BLAST's core claims in [ae/claims.csv](ae/claims.csv) and states its exact evidence tier (`fresh-simulation`, `fresh-microbench`, `real-local-ceph`, `real-cluster`, or `archive-http-single-round`).

### 1. Placement & Balancer Simulation Suite (Figs. 2–4, 6, 12–16)
Reuses the `$WORK/sim` build from Getting Started Step 3. See [ae/simulation/README.md](ae/simulation/README.md) for full semantics and parameters.

```bash
# Fig. 12: parameter d sweep (d = 1..500, 32 OSDs / 1024 PGs, 85% peak) — ~15 s
./ae/run.sh d --build "$WORK/sim" --out "$WORK/d"

# Fig. 13: single/dual OSD failure active compensation (64->63, 64->62) — ~2 s
./ae/run.sh failure --build "$WORK/sim" --out "$WORK/failure"

# Fig. 14: cluster expansion active compensation (32->36, 32->64) — ~2 s
./ae/run.sh dynamic --build "$WORK/sim" --out "$WORK/dynamic"

# Fig. 15: heterogeneous 1:2:3:4 OSDs (32/48/64 OSDs, proportional target) — ~20 s
./ae/run.sh heterogeneous --build "$WORK/sim" --out "$WORK/heterogeneous"

# Fig. 6(a)-(c) EC(4,2): 32/48/64 OSDs, host failure domain, 85% peak — ~2 min
./ae/run.sh ec42 --build "$WORK/sim" --out "$WORK/ec42"

# Fig. 16 variable-sized objects (IBM Docker Registry CSV or built-in empirical distribution) — ~2 min
./ae/run.sh variable --build "$WORK/sim" --out "$WORK/variable"
# (pass --ibm /path/to/backend_objects.csv when the external IBM trace is present)

# Fig. 4 offline proxy: mgr-balancer upmap residual PG imbalance (requires Ceph build) — ~15 s
./ae/run.sh upmap --build "$CEPH_BUILD" --out "$WORK/upmap"

# Figs. 2-3: native Ceph OSD scale sweep (40..7200) & PG sweep subset (2^12..2^16) — ~3-5 min
./ae/run.sh sweep --build "$WORK/sim" --out "$WORK/sweep"

# Fig. 6(d): CERN-scale 7,200 OSD / 262,144 PG simulation (native vs. d=15, 100% peak) — ~3-5 min
./ae/run.sh cern --build "$WORK/sim" --out "$WORK/cern"
```

**Expected trends (single deterministic trials; reference CSVs in `ae/evidence/`):**
* **Fig. 4 offline `upmap` (`upmap.csv`):** Default `deviation=5` leaves `3.12%–5.21%` residual PG-copy imbalance across 32–256 OSDs (59→575 remaps); tightening to `deviation=1` reaches `0.00%–1.04%` at nearly 2× the remaps (101→964).
* **EC(4,2) (`ec42.csv`):** Reduces 32/48/64-OSD imbalance from `15.34% / 20.13% / 14.40%` (native) to `1.20% / 1.20% / 1.28%` (`WRH-full`) and `2.16% / 3.00% / 2.22%` (`WRH-d7`).
* **Variable-sized objects (`variable.csv`, real IBM 59,722 objects):** Reduces 32/48/64-OSD imbalance from `21.13% / 29.16% / 23.14%` (native) to `1.84% / 3.09% / 2.45%` (`WRH-full`) and `2.55% / 4.17% / 3.93%` (`WRH-d7`).
* **Parameter *d* (`d.csv`):** Sharp initial imbalance drop from `20.54%` (*d*=1) to `3.45%` (*d*=7) and `1.70%` (*d*=10), with placement CPU time scaling roughly linearly with *d* (~`342 ns` at *d*=1 to ~`169.5 us` at *d*=500).
* **Failure (`failure.csv`) & Expansion (`dynamic.csv`):** Active compensation lowers final imbalance vs. static re-solving in every scenario (`7.45% -> 5.73%` 1-OSD fail; `7.29% -> 5.44%` 2-OSD fail; `5.39% -> 3.46%` 32→36 expansion; `12.85% -> 7.91%` 32→64 expansion).
* **Heterogeneous (`heterogeneous.csv`):** Reduces imbalance from `25.71% / 45.98% / 31.55%` (native) to `1.87% / 2.11% / 2.56%` (`WRH-full`) and `4.71% / 5.23% / 5.13%` (`WRH-d7`) at 32/48/64 OSDs.
* **CERN 7,200 OSDs (`cern.csv`):** Reduces native imbalance from `36.31%` to `4.50%` (`d=15`, `auto_d=13`).

### 2. LSQR Solver Overhead & Mapping Microbenchmark (Table 2, Fig. 11)

#### LSQR Solver Benchmark (Table 2)
Measures 10 repeats of unmodified `src/osd/pg_weight_lsqr.h` across 32, 48, 64, and 7,200 OSDs (RF3), reporting `solve_ms`, process peak RSS (`VmHWM` in KiB — note process peak RSS exceeds incremental solver allocation), iteration count, residual, and weight constraint compliance:

```bash
./ae/run.sh solver --build "$WORK/sim" --out "$WORK/solver" --repeats 10
```

Idle-host reference (`ae/evidence/solver.csv`): median solve times `0.504 / 0.533 / 1.004 / 72.649 ms` (`17 / 18 / 16 / 18` iterations), analytical solver workspace `0.05 / 0.05 / 0.10 / 13.05 MiB` (process peak `VmHWM` `1.95 / 3.61 / 3.65 / 25.50 MiB`) across `32 / 48 / 64 / 7,200` OSDs.

#### Object-to-PG Mapping Microbenchmark (Fig. 11 CPU Cost)
Requires a compiled Ceph Release build (`$CEPH_BUILD`, see Section 3). Compiles and runs [ae/bench/mapping.cc](ae/bench/mapping.cc) pinned to a single CPU across 32, 48, 64, 128, 256 OSDs (5 repeats × 2,048 keys) and 7,200 OSDs (3 repeats × 64 keys), measuring combined `object_locator_to_pg` + `pg_to_up_acting_osds` latency with identical checksums across every repeat:

```bash
./ae/run.sh mapping "$CEPH_BUILD" "$WORK/mapping"
```

*Scope:* Demonstrates $O(d)$ vs. $O(n)$ per-mapping CPU scaling: on an idle pinned CPU (`ae/evidence/mapping/`), `wrh-d` adds only `1.3–8.8 us/mapping` over native Jenkins across 32–7,200 OSDs (`8.72 vs 7.30 us` at 32 OSDs; `51.28 vs 49.95 us` at 256 OSDs; `1,370.41 vs 1,361.66 us` at 7,200 OSDs), whereas `wrh-full` rises to `139.40 us` (32 OSDs), `1,116.64 us` (256 OSDs), and `32,781.54 us` (7,200 OSDs). Do not divide standalone microbenchmark latency by a separate cluster's average I/O latency to derive Figure 11's end-to-end I/O ratio.

### 3. Full Ceph Prototype Build & Local Isolated 7-OSD Live Cluster
Builds the Ceph 17.2.6 BLAST fork (MON, MGR, OSD, `librados`, `librbd`, Cython `rados`/`rbd`/`cephfs`, EC `jerasure`, `rbd`/`rados` CLIs, and 4 C++ unit test binaries) in an out-of-tree directory outside `/tmp`:

```bash
CEPH_BUILD=/var/tmp/blast-ceph-build
JOBS=$(nproc) ./ae/run.sh build-ceph "$CEPH_BUILD"

# Run compiled C++ unit test suites (pg_weight_lsqr, pg_sample, murmur3, osdmap):
./ae/run.sh unit "$CEPH_BUILD"
```

#### Local Isolated 7-OSD Ceph Cluster Verification (RF3 + EC 4+2, Multi-Version Timestamp Weights)
Launches a private, network/PID/mount-namespace-isolated real Ceph cluster (`1 MON`, `1 MGR`, `7 BlueStore OSDs`, zero impact on host networking or existing configs) with `mon_blast_imbalance_threshold = 0.02` and executes [ae/local/smoke_test.py](ae/local/smoke_test.py):

```bash
./ae/run.sh local "$CEPH_BUILD"
```

**What this live cluster test verifies (for both `rep3` and `ec42` pools):**
1. Creating `--weighted-hash` pools triggers live MON LSQR weight solving, automatic *d* selection, and initial `pg_weight_versions` publication.
2. Userspace `librbd` writes 4 MiB objects under Version 1 and passes byte-for-byte **cold readback** (SHA-256).
3. Controlled single-OSD failure (`ceph osd out`) automatically triggers MON multi-version weight recomputation (**Version 2**, new fingerprint, immutable history); new objects are written under Version 2 while historical Version 1 objects remain readable via cold client readback.
4. Bringing the OSD back (`ceph osd in`) triggers **Version 3** publication and passes cold readback for all Version 1, Version 2, and Version 3 objects.

**Pass criterion:** Exit code `0`, and the retained private run directory's `evidence.jsonl` ends with `{"event": "live_passed", "layouts": ["rep3", "ec42"]}` after two `layout_passed` events.

*Verified reference (`ae/evidence/local-cluster-summary.json`):* Completed in `5m 02s` with `0` errors (`22` events: `rep3` versions `1 -> 2 -> 3` with `d = 7 -> 5 -> 7`; `ec42` versions `1 -> 2 -> 3` with `d = 2 -> 1 -> 2`; `12` SHA-256-verified cold readbacks across all versions; `2` `layout_passed`; `live_passed`). Note that this release includes a minimal 2-line `librados::OPERATION_RETURNVEC` bugfix in `src/librbd/BlastObjectTimes.cc` and `src/cls/rbd/cls_rbd_client.cc` so `blast_btime_set` returns the claimed timestamp on initial RBD object writes.

### 4. Ambry Prototype Evaluation (Exp #12 / Generality)
See [ae/ambry/README.md](ae/ambry/README.md) for full details and [ae/ambry/http.md](ae/ambry/http.md) for the optional multi-host HTTP deployment procedure.

```bash
# Quick Python static solver & 100 D7 vector check (no JDK):
./ae/run.sh ambry "$WORK/ambry-quick"

# Re-verify archived single-round HTTP summaries (no I/O):
python3 -B ae/ambry/archive.py "$WORK/ambry-http.csv"

# Full Java verification & fresh 75-layout generation (requires JDK 11 + Gradle deps):
(
  cd ambry
  ./blast-experiments/scripts/test_critical.sh --focused --max-workers=4
  ./blast-experiments/scripts/run_offline_simulation.sh "$WORK/ambry-layouts" --max-workers=4
)
```

**Expected result:** Focused Java suite reports `PASSED_FOCUSED_TESTS` (35 tests passed, 0 skips across Murmur3, `BlastPartitionSelector`, `BlastStaticLayoutGenerator`, and Router PUT/GET/DELETE lifecycle); fresh layout generation produces 75 validated JSON layouts matching the bundled 30-layout summary byte-for-byte under the current solver.

### 5. Production Trace Input Verification (Exp #5 & #11)
When the external Alibaba EBS (`scaled24` handoff) and/or IBM Docker Registry (`backend_objects.csv`) trace files are available locally, verify their exact SHA-256 digests and statistics before any cluster replay:

```bash
./ae/run.sh trace --ibm /path/to/backend_objects.csv --ebs /path/to/ceph_handoff
```

Expected: IBM trace confirms `59,722` objects totaling `204,501,042,848` bytes with `< 4 MiB` tail chunks equal to `4.436%` of total bytes (paper §6.7: `4.4%`); Alibaba EBS confirms `24` images, `31,003,680` requests, and `67,359` prefill objects.

### 6. Full Cloud Cluster Evaluation (Exp #1–#5, #8–#11)

#### Option A: Pre-Deployed Cloud Testbed for FAST '27 AEC Reviewers (Recommended)
To avoid requiring reviewers to provision and bootstrap a multi-node cluster from scratch, we provide **FAST '27 AEC reviewers** with SSH access to a dedicated, pre-deployed **32-OSD Ubuntu 22.04 Alibaba Cloud Ceph cluster** (8 storage nodes × 4 SSDs + 4 client nodes) built from this exact release commit:

* **How to request access:** Send a message on the **FAST '27 AE HotCRP submission thread** to request SSH credentials and coordinate a non-overlapping evaluation window (credentials are shared privately via HotCRP and are never stored in this public repository).
* **Recommended reviewer workflow on the pre-deployed testbed:**
  1. **Verify compilation from source** on the 32-vCPU client/build node (`./ae/run.sh quick`, `./ae/run.sh verify`, and optionally `./ae/run.sh build-ceph /var/tmp/blast-check-build && ./ae/run.sh unit /var/tmp/blast-check-build`).
  2. **Verify binary provenance & cluster health** (`ceph --version`, `/opt/blast-ae/SHA256SUMS`, `./ae/run.sh cloud check "$INV" --execute --out "$WORK/check"`), confirming `fio` dynamically loads the exact compiled `librados.so` and `librbd.so` digests.
  3. **Run automated cluster experiments** (`balance`, `performance`, `failure-cloud`, `collect`, `plot`) directly against the healthy 32-OSD cluster using the commands below.

#### Option B: Self-Deployment on Your Own Ubuntu 22.04 Cluster
Designed for dedicated Alibaba Cloud (or equivalent bare-metal/VM) Ubuntu 22.04 test clusters (recommended core configuration: **8–16 storage nodes × 4 SSDs = 32–64 OSDs + 4 client nodes**). Pre-configured templates for `32/48/64 OSDs` × `RF3/EC(4,2)` live in `ae/profiles/cloud-*.json`. Every live command defaults to read-only **dry-run**; add `--execute` (plus explicit `--format-scratch-disks <tag>` or `--write-scratch <tag>` for mutations).

1. **Package pre-built binaries once** (avoids compiling Ceph on every cloud VM):
   ```bash
   ./ae/run.sh package-ceph "$CEPH_BUILD" "$WORK/bundle"
   ```
2. **Install runtime packages, push `/opt/blast-ae`, bootstrap blank disks, and create pools/images:**
   ```bash
   INV=ae/profiles/cloud-32-rf3.json   # copy privately and set SSH aliases, FSID, and library SHA-256s
   ./ae/run.sh deploy install-deps "$INV"                  # add --execute when ready
   ./ae/run.sh deploy push-bundle  "$INV" --bundle "$WORK/bundle/blast-ceph-bundle.tar.gz"
   ./ae/run.sh deploy bootstrap    "$INV" --mon-ip <MON_IP> --devices /dev/nvme1n1 /dev/nvme2n1 /dev/nvme3n1 /dev/nvme4n1
   ./ae/run.sh deploy setup-pools  "$INV" --image-gib 512  # size >= ceil(osds * osd_gib / replica_factor / clients * 1.15)
   ```
3. **Survey hardware and verify client `fio` library pinning:**
   ```bash
   ./ae/run.sh cloud survey "$INV" --execute --out "$WORK/survey"
   ./ae/run.sh cloud check  "$INV" --execute --out "$WORK/check"
   ```
   `node.py` enforces NTP synchronization (`timedatectl`), exact cluster FSID match, `fio --enghelp=rbd`, and exact `ldd` SHA-256 match against `/opt/blast-ae/lib/librados.so` and `librbd.so` (preventing accidental fallback to stock Ceph or `krbd`).
4. **Run Exp #1 (85% peak balance), Exp #2–#4 (IOPS & p99), Exp #5 (EBS trace), Exp #8–#9 (failure & expansion):**
   ```bash
   # Exp #1: fill until peak OSD reaches 85% and record per-OSD utilization & lambda:
   ./ae/run.sh balance "$INV" --target-peak 85 --batch-gib 8 --out "$WORK/balance"

   # Exp #2-#4: synchronized multi-client fio read/write rounds (IOPS + histogram-pooled p99):
   ./ae/run.sh performance "$INV" --execute --out "$WORK/run-r1"

   # Exp #8-#9 & #5: failure, expansion, and Alibaba EBS scaled24 replay plans:
   ./ae/run.sh failure-cloud   "$INV" --victims 0 1
   ./ae/run.sh expansion-cloud "$INV" --add-hosts ae-s08 --devices /dev/nvme1n1 /dev/nvme2n1 /dev/nvme3n1 /dev/nvme4n1
   ./ae/run.sh trace-cloud     "$INV" --handoff /path/to/ceph_handoff
   ```
5. **Aggregate rounds, verify migration phase, and compute 95% Student-t CIs:**
   ```bash
   ./ae/run.sh cloud-ops phase "$WORK/run-r1"
   ./ae/run.sh collect "$WORK"/run-r* --out "$WORK/agg"
   ```
   `stats.py` merges raw `clat_ns` completion-latency histograms across synchronized clients (never averaging per-client p99s), classifies migration phases (`blast-auto-steady`, `native-off-steady`, `native-on-during`, `native-on-after`, rejecting windows with incomplete migration overlap), and emits 95% Student-*t* half-widths when 10 independent rounds are provided.

### 7. Plotting & Provenance Manifest
Generates standalone SVG charts, an `index.html` gallery, and a SHA-256 `manifest.json` using only the Python 3 standard library:

```bash
./ae/run.sh plot --in ae/evidence --out "$WORK/figures"
# Optionally include fresh solver, archived Ambry HTTP, or cloud rounds CSVs:
./ae/run.sh plot --in ae/evidence --solver "$WORK/solver/solver.csv" \
  --ambry "$WORK/ambry-http.csv" --cloud-rounds "$WORK/agg/rounds.csv" --out "$WORK/figures-all"
```

Every SVG carries an explicit provenance tag (`[fresh-simulation]`, `[fresh-microbench]`, `[fresh-cloud]`, or `[archive-http-single-round]`) and skips missing inputs cleanly without fabricating points or error bars.

---

## Disclosed Limitations and Paper-to-Code Differences

To maintain strict scientific transparency during Artifact Evaluation, we explicitly disclose the following gaps between the accepted manuscript and this release:

1. **MON Default Threshold:** `mon_blast_imbalance_threshold` defaults to `0.03` in code; set `ceph config set mon mon_blast_imbalance_threshold 0.02` before creating weighted pools to match §6.1 ($\lambda_{\text{target}}=2\%$).
2. **Automatic *d* Search Range:** `find_minimum_d` in the MON scans $d \in [1, 100]$ (returning `-EINVAL` if unmet), whereas Fig. 12 sweeps up to $d=500$. Fixed-*d* simulation and microbenchmark drivers cover $d$ up to 500 directly.
3. **WRH-full & Dynamic Global-Remapping Controls on Live Ceph:** The MON records the selected $d$ per pool version; forcing `WRH-full` ($d=n$) or full historical object remapping on versioned pools is not exposed via a single CLI flag on this commit.
4. **Heterogeneous OSD Native MON Path (Fig. 15):** The placement simulator (`ae/simulation/run.py --profile heterogeneous`) implements proportional per-OSD targets $r \cdot c_i / \sum c_j$, whereas the Ceph MON solver still computes uniform targets $r/m$.
5. **Ambry Fig. 17 Provenance:** The accepted manuscript describes Exp #12 as 10-round `fio` benchmarks, whereas the archived multi-host evidence (`ambry/blast-experiments/results/core-disk-domain/`) is single-round HTTP POST/GET with differing imbalance/IOPS. Figure 17 is therefore excluded from reproduced claims; Ambry functionality is verified via unit tests, independent D7 vectors, Java Router/selector tests, and layout generation.

---

## License

Our BLAST extensions and AE harness are released under the **Apache License, Version 2.0** ([LICENSE](LICENSE)). Upstream Ceph, `python-crush`, and Ambry files retain their original licenses; see [THIRD_PARTY.md](THIRD_PARTY.md).
