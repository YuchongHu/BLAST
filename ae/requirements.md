# Hardware and Software Requirements

BLAST supports a **tiered evaluation** so reviewers can validate core algorithms, C++ placement/solver/mapping code, Ambry generality, and a real isolated 7-OSD Ceph cluster on a single Linux server, while optionally reproducing full multi-node cloud experiments when cluster hardware is available.

## Summary by Evaluation Tier

| Tier | Scope | Minimum Hardware | Tested OS / Toolchain | Disk & Network | Typical Runtime |
|---|---|---|---|---|---|
| **Getting Started** (`quick`, `verify`, `ambry` Python) | LSQR solver, active compensation, WRH-*d*/full, 57 C++ unit tests, Table 1, Ambry static solver & D7 vectors | 2 vCPU, 2 GiB RAM | Ubuntu 22.04 x86-64, GCC 11.4 (C++17), Python 3.10/3.11, `libgtest-dev` (optional for `quick`) | 200 MiB scratch, **no network**, no root | < 1 min (`quick` ~15 s) |
| **Lightweight Placement & Solver** (`build-sim`, `paired`, `d`, `dynamic`, `failure`, `heterogeneous`, `solver`) | Fresh CRUSH topologies (`python-crush`), C++ placement simulations, Table 2 solver timing, Fig. 12 sweep | 4 vCPU, 8 GiB RAM | Same + `cmake`, `libboost-dev`, `python3-dev` | 1 GiB scratch, **no network**, no root | 2–5 min (all lightweight profiles); add ~10 min for 7,200-OSD `sweep`/`cern` |
| **Ambry Java Verification** | MurmurHash3, `BlastPartitionSelector`, `BlastStaticLayoutGenerator`, Router lifecycle, 75 fresh layouts | 4 vCPU, 8 GiB RAM | JDK 11 (Temurin/OpenJDK 11 with `javac`), Gradle 7.6.6 wrapper | 4 GiB for Gradle cache + build; online once for Maven/Gradle deps, then `--offline` | ~4–6 min (warm cache) |
| **Full Ceph Build + Local 7-OSD Live Cluster** (`build-ceph`, `unit`, `mapping`, `local`) | Complete Ceph 17.2.6 BLAST fork (MON/MGR/OSD/librados/librbd/Cython), 4 C++ test suites, Fig. 11 mapping microbenchmark, isolated 1-MON/1-MGR/7-BlueStore-OSD live cluster (RF3 + EC 4+2) | Build: 16+ vCPU, 32–64 GiB RAM; Run: 8 vCPU, 32 GiB RAM | Ubuntu 22.04 x86-64, GCC 11.4, CMake 3.22, Ninja, Python 3.10 dev, Cython, Boost 1.74, Linux unprivileged namespaces (`unshare`) | Build: 80–150 GiB; Local cluster run: ~10–30 GiB sparse files (outside `/tmp`) | Build: ~15–45 min on 36–48 cores; Local 7-OSD smoke cluster: ~5–10 min |
| **Full Cloud Evaluation (Paper Ceph Cluster)** | Exp #1–#5, #8–#11 (32/48/64/128/256 OSDs, RF3 & EC 4+2, 4 clients) | Core set (32–64 OSD): 16 storage nodes (`ecs.c9i.2xlarge`: 8 vCPU, 16 GiB, 4 × 1 TB SSD, 15 Gbps) + 4 client nodes (`ecs.c9i.8xlarge`: 32 vCPU, 64 GiB, 32 Gbps). Full 256-OSD matrix: 64 storage + 4 client nodes | Ubuntu 22.04 x86-64, NTP-synchronized clocks (`timedatectl`), `fio` with `rbd` ioengine, `jq`, pre-built `/opt/blast-ae` bundle | 4 × 1 TB dedicated scratch SSDs per storage node; SSH batch access | Hours to days depending on scale and repeat count (paper uses 10 repeats/point) |
| **Multi-Host Ambry HTTP Protocol** (optional, separate from Fig. 17) | 32/48/64 disk-domain HTTP POST/GET | 8/12/16 storage nodes (4 ext4 disks each, ≥32 GiB RAM) + 4 client nodes (≥32 GiB RAM) | Ubuntu 22.04, JDK 11, Ansible Core 2.16+, Python 3.10 + `requests` | >100 GiB usable free space per disk (average 51.3 GiB replicated payload, peak ~85%) | ~18–20 min measured PUT+GET per cell (12 cells total) |

## Software Dependencies by Tier

### 1. Getting Started & Lightweight Simulation (Ubuntu 22.04)
```bash
sudo apt-get update
sudo apt-get install -y build-essential cmake libboost-dev python3-dev libgtest-dev
```
* `quick` needs only `python3` and `g++` (C++17).
* `plot` uses Python 3 standard library only (produces SVG figures and an HTML gallery; no `matplotlib` required).
* `build-sim` compiles the bundled `python-crush` archive (`ae/simulation/python-crush-src.tar.xz`) offline after verifying all 94 file SHA-256 digests in `ae/simulation/sources.sha256`.

### 2. Full Ceph Build (Ubuntu 22.04)
Use `./ae/run.sh build-ceph <BUILD_DIR>` with GCC 11, CMake, Ninja, Boost 1.74, Python 3.10 development headers, Cython, `libudev-dev`, `liblua5.3-dev`, `libaio-dev`, `libblkid-dev`, `libcap-ng-dev`, `libcryptsetup-dev`, `libfmt-dev`, `libkeyutils-dev`, `liblz4-dev`, `libsnappy-dev`, `libssl-dev`, `libzstd-dev`, and runtime Python modules for `ceph`/`ceph-mgr` (`python3-prettytable`, `python3-yaml`, `python3-bcrypt`, `python3-dateutil`, `python3-requests`).

### 3. Cloud VM Runtime (When Using Pre-Built `/opt/blast-ae` Bundle)
Build once on a build host, package with `./ae/run.sh package-ceph <BUILD_DIR> <OUT_DIR>`, and install only runtime packages on Ubuntu 22.04 cloud nodes:
```bash
sudo apt-get update
sudo apt-get install -y fio jq libaio1 libboost-iostreams1.74.0 \
  libboost-program-options1.74.0 libboost-python1.74.0 libboost-thread1.74.0 \
  libcryptsetup12 libfmt8 liblz4-1 libsnappy1v5 libudev1 libzstd1 python3.10
```
Verify `fio --enghelp=rbd` succeeds and `LD_LIBRARY_PATH=/opt/blast-ae/lib ldd $(which fio)` resolves `librados.so.2` and `librbd.so.1` to `/opt/blast-ae/lib/`.

## Kernel / Namespace Requirements for Local 7-OSD Ceph (`./ae/run.sh local`)
`ae/local/smoke_cluster.sh` isolates its disposable 7-OSD cluster using unprivileged Linux namespaces:
```bash
unshare --user --map-root-user --net --pid --fork --kill-child \
  --mount --propagation private --mount-proc true
```
* Both the source tree and the build directory must reside **outside `/tmp`** (because the script mounts a private `tmpfs` over `/tmp`).
* On hosts where unprivileged user namespaces are disabled, run inside a dedicated Linux VM instead.
