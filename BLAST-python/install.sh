#!/usr/bin/env bash
# install.sh — one-shot build and install script for BLAST-python
# Tested on Ubuntu 22.04 with conda + Python 3.11
#
# Usage:
#   bash install.sh                          # run all steps (auto-detect sudo)
#   bash install.sh --skip-boost             # skip boost download/build (if already installed)
#   bash install.sh --sudo                   # force use of sudo for system packages and boost install
#   bash install.sh --no-sudo                # force conda-forge fallback, no sudo anywhere
#   bash install.sh --skip-boost --no-sudo   # combine flags freely

set -euo pipefail  # exit on error, treat unset vars as error, propagate pipe failures

# ─────────────────────────────────────────────
# Configuration
# ─────────────────────────────────────────────
CONDA_ENV="BLAST-python"
PYTHON_VER="3.11"
BOOST_VER="1.74.0"
BOOST_DIR="boost_1_74_0"
BOOST_ARCHIVE="${BOOST_DIR}.tar.gz"
BOOST_URL="https://archives.boost.io/release/${BOOST_VER}/source/${BOOST_ARCHIVE}"
BOOST_PREFIX="/usr/local"
BUILD_JOBS=$(nproc)  # use all available CPU cores

SKIP_BOOST=false
# USE_SUDO: true = force sudo, false = force no-sudo, auto = detect at runtime
USE_SUDO="auto"
for arg in "$@"; do
    [[ "$arg" == "--skip-boost" ]] && SKIP_BOOST=true
    [[ "$arg" == "--sudo"       ]] && USE_SUDO=true
    [[ "$arg" == "--no-sudo"    ]] && USE_SUDO=false
done

# Resolve sudo availability once, used in steps 2 and 4
have_sudo() {
    case "${USE_SUDO}" in
        true)  return 0 ;;
        false) return 1 ;;
        auto)  command -v sudo &>/dev/null ;;
    esac
}

# ─────────────────────────────────────────────
# Helper
# ─────────────────────────────────────────────
log() { echo "[install.sh] $*"; }

# ─────────────────────────────────────────────
# Step 1: Create conda environment
# ─────────────────────────────────────────────
log "Step 1: Creating conda environment '${CONDA_ENV}' with Python ${PYTHON_VER}"
# Source conda so 'conda activate' works inside a non-interactive shell
# shellcheck disable=SC1091
source "$(conda info --base)/etc/profile.d/conda.sh"

if conda env list | grep -q "^${CONDA_ENV} "; then
    log "  Environment '${CONDA_ENV}' already exists, skipping creation."
else
    conda create -y -n "${CONDA_ENV}" python="${PYTHON_VER}"
fi
conda activate "${CONDA_ENV}"
log "  Active Python: $(python --version)"

# ─────────────────────────────────────────────
# Step 2: System dependencies
# ─────────────────────────────────────────────
log "Step 2: Installing system packages (cmake, libatomic-ops-dev)  [sudo=${USE_SUDO}]"
if have_sudo; then
    sudo apt-get update -qq
    sudo apt-get install -y cmake libatomic-ops-dev
else
    # No sudo: fall back to conda-forge
    log "  sudo not used, installing via conda-forge"
    conda install -y -c conda-forge cmake libatomic_ops
fi

# ─────────────────────────────────────────────
# Step 3: Python packages
# ─────────────────────────────────────────────
log "Step 3: Installing Python packages"
pip install --upgrade pip
pip install mmh3 numpy pbr d2to1 cvxpy scipy "setuptools<58"

# ─────────────────────────────────────────────
# Step 4: Build and install Boost 1.74.0
# ─────────────────────────────────────────────
if [ "${SKIP_BOOST}" = true ]; then
    log "Step 4: Skipping Boost (--skip-boost flag set)"
else
    log "Step 4: Building Boost ${BOOST_VER} (this may take several minutes)"

    # Download only if archive not already present
    if [ ! -f "${BOOST_ARCHIVE}" ]; then
        log "  Downloading ${BOOST_URL}"
        wget -q --show-progress "${BOOST_URL}"
    else
        log "  Archive ${BOOST_ARCHIVE} already present, skipping download."
    fi

    # Extract only if directory not already present
    if [ ! -d "${BOOST_DIR}" ]; then
        log "  Extracting ${BOOST_ARCHIVE}"
        tar -zxf "${BOOST_ARCHIVE}"
    else
        log "  Directory ${BOOST_DIR} already present, skipping extraction."
    fi

    cd "${BOOST_DIR}"

    PYTHON_BIN="$(which python)"
    log "  Bootstrapping with Python: ${PYTHON_BIN}"
    # --with-python: must match the Python used by this project
    # --prefix:      install path searched by CMake by default
    ./bootstrap.sh --with-python="${PYTHON_BIN}" --prefix="${BOOST_PREFIX}"

    log "  Building with ${BUILD_JOBS} parallel jobs"
    ./b2 -j"${BUILD_JOBS}"

    log "  Installing Boost to ${BOOST_PREFIX}"
    if have_sudo; then
        sudo ./b2 install
    else
        ./b2 install  # only works if BOOST_PREFIX is user-writable
    fi

    cd ..
    log "  Boost ${BOOST_VER} installed."
fi

# ─────────────────────────────────────────────
# Step 5: Build and install python-crush
# ─────────────────────────────────────────────
log "Step 5: Building python-crush (setup.py install)"
# Note: setup/_setup_hooks.py calls cmake to generate acconfig.h.
# libcrush's CMakeLists.txt declares cmake_minimum_required(VERSION 2.4.0),
# which newer CMake (>= 3.5) rejects unless CMAKE_POLICY_VERSION_MINIMUM=3.5
# is set. This is already patched in setup/_setup_hooks.py.

# Clean previous build artifacts to avoid stale compiled objects
rm -rf build/ crush.egg-info/
python setup.py install

log "─────────────────────────────────────────────"
log "Installation complete."
log "Activate the environment with:  conda activate ${CONDA_ENV}"
log "Run the simulation with:        cd BLAST && python BLAST.py"
log "─────────────────────────────────────────────"
