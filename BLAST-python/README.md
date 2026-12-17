# BLAST-python

A Python simulation framework for prototyping and evaluating BLAST's core algorithms before full Ceph integration. See the [top-level README](../README.md) for a description of BLAST's design and motivation.

---

## Project Structure

```
BLAST-python/
├── BLAST/
│   ├── BLAST.py              # Main simulation: Balancer class, write methods, main()
│   ├── imbalance_estimate.py # Theoretical imbalance estimator (balls-into-bins model)
│   ├── utils.py              # Ceph hash utilities (crush_hash32_rjenkins1_2, ceph_stable_mod)
│   └── config.json           # Simulation parameters
├── crush/              # python-crush: Python bindings for libcrush (CRUSH map engine)
├── setup/
│   └── _setup_hooks.py # Build hook: invokes cmake to generate acconfig.h
├── setup.py
├── setup.cfg
└── install.sh          # One-shot build and install script
```

---

## Requirements

| Dependency          | Version      | Notes                              |
|---------------------|--------------|------------------------------------|
| Ubuntu              | 22.04        |                                    |
| Python              | 3.11         | via conda                          |
| cmake               | >= 3.5       | system or conda-forge              |
| libatomic-ops-dev   | any          | system or conda-forge              |
| Boost               | 1.74.0       | built from source                  |
| mmh3                | any          | MurmurHash3 for rendezvous hashing |
| numpy               | any          |                                    |
| scipy               | any          | sparse least-squares solver        |
| cvxpy               | any          |                                    |
| pbr / d2to1         | any          | required by python-crush build     |
| setuptools          | < 58         | required by python-crush build     |

---

## Installation

A one-shot install script is provided. Run it from the project root:

```bash
# Full install (auto-detects sudo)
bash install.sh

# If Boost is already installed on your system
bash install.sh --skip-boost

# Force sudo usage (e.g. you have root access)
bash install.sh --sudo

# Force no-sudo (system packages installed via conda-forge)
bash install.sh --no-sudo

# Combine flags freely
bash install.sh --skip-boost --no-sudo
```

The script performs the following steps:

| Step | Action |
|------|--------|
| 1 | Create conda environment `BLAST-python` with Python 3.11 |
| 2 | Install `cmake` and `libatomic-ops-dev` (apt or conda-forge) |
| 3 | Install Python packages via pip |
| 4 | Download, build, and install Boost 1.74.0 from source |
| 5 | Build and install `python-crush` via `setup.py` |

### Manual Installation

```bash
# 1. Create conda environment
conda create -n BLAST-python python=3.11
conda activate BLAST-python

# 2. System dependencies
sudo apt-get update && sudo apt-get install -y cmake libatomic-ops-dev
# or, without sudo:
# conda install -c conda-forge cmake libatomic_ops

# 3. Python packages
pip install mmh3 numpy scipy pbr d2to1 cvxpy "setuptools<58"

# 4. Build Boost 1.74.0
wget https://archives.boost.io/release/1.74.0/source/boost_1_74_0.tar.gz
tar -zxvf boost_1_74_0.tar.gz
cd boost_1_74_0
./bootstrap.sh --with-python=$(which python) --prefix=/usr/local
./b2 -j$(nproc)
sudo ./b2 install
cd ..

# 5. Build python-crush
rm -rf build/ crush.egg-info/
python setup.py install
```

---

## Configuration

All simulation parameters are controlled via `BLAST/config.json`:

| Parameter               | Description |
|-------------------------|-------------|
| `balance_method`        | `"BLAST-full"`: optimal, O(pg_num) per object; `"BLAST-d"`: near-optimal, O(d) per object; other: baseline Ceph CRUSH |
| `host_num`              | Number of hosts in the cluster |
| `disk_num`              | Number of OSDs per host |
| `overall_used_capacity` | Target cluster utilization ratio (0.0 – 1.0) |
| `type`                  | `"rep"` for replication, `"ec"` for erasure coding |
| `k`                     | Number of EC data chunks (ignored for `"rep"`) |
| `m`                     | Number of EC parity chunks (ignored for `"rep"`) |
| `pg_num`                | Total number of Placement Groups; must be a power of 2 |
| `d`                     | Candidate pool size for d-choice rendezvous hashing (`BLAST-d` only) |
| `lsqr_damp`             | Tikhonov damping factor for the least-squares solver |
| `osd_caps`              | Per-OSD capacity in GB as a list of length `host_num × disk_num`; `null` for uniform capacity |

To simulate a heterogeneous cluster, set `osd_caps` to a list of per-OSD capacities. The list length must equal `host_num × disk_num`.

---

## Running

### Placement simulation

```bash
conda activate BLAST-python
cd BLAST
python BLAST.py
```

Results are printed to stdout and appended to `BLAST/BLAST.txt`:

```
MAX/MIN used capacity deviation: 1.012 / 0.987
```

Values close to 1.0 indicate good balance. The baseline Ceph mode typically shows higher deviation.

### Theoretical imbalance estimator

`imbalance_estimate.py` computes the predicted percent imbalance of vanilla Ceph (without `mgr-balancer`) from the balls-into-bins model (Equation 10 in the paper) without running a full simulation:

```bash
python imbalance_estimate.py --osd_num <N> --pg_num <P> [--replica_num <R>]
```

`--replica_num` defaults to 3. Example output:

```
OSD num      : 252
PG num       : 8192
Replica num  : 3
Imbalance λ  : 33.7%
```

The function `estimate_imbalance(osd_num, pg_num, replica_num)` can also be imported directly.
