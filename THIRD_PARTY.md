# Third-Party Components and License Notices

This artifact combines original BLAST extensions with upstream open-source storage systems and supporting libraries. Any redistribution of source or binary packages must preserve all upstream license and notice files listed below.

| Component | Path in Repository | License | Provenance / Notes |
|---|---|---|---|
| **BLAST Extensions & AE Harness** | `ae/`, `src/osd/pg_weight_lsqr.h`, `src/osd/pg_sample.h`, `src/osd/murmur3.h`, `src/librbd/BlastObjectTimes.*` | Apache License, Version 2.0 | See root [LICENSE](LICENSE). |
| **Ceph (v17.2.6 Quincy fork)** | `src/`, `cmake/`, `qa/`, etc. | LGPL-2.1 / LGPL-3.0 / GPL-2.0 / Apache-2.0 / BSD (multi-licensed per file) | Retain [COPYING](COPYING), [COPYING-LGPL2.1](COPYING-LGPL2.1), [COPYING-LGPL3](COPYING-LGPL3), and [COPYING-GPL2](COPYING-GPL2). Note 26 top-level git submodules (44 recursively) tracked in `.gitmodules`. |
| **python-crush (v1.0.36 fork)** | `BLAST-python/LICENSE`, `ae/simulation/python-crush-src.tar.xz` | GNU General Public License v3.0 (GPLv3) | `ae/simulation/python-crush-src.tar.xz` bundles 94 unmodified source files (with `sources.sha256` verification) because `BLAST-python/.gitignore` excludes `crush/`. Source redistribution obligations of GPLv3 apply when distributing compiled `crush` extensions. |
| **LinkedIn Ambry (v0.5.172 snapshot)** | `ambry/` | Apache License, Version 2.0 | Retain [ambry/LICENSE](ambry/LICENSE), [ambry/NOTICE](ambry/NOTICE), and [ambry/UPSTREAM.md](ambry/UPSTREAM.md). Gradle wrapper downloads upstream Maven/Gradle dependencies at build time (not bundled in the repository). |
| **GoogleTest** | System package (`libgtest-dev`) or Ceph submodule `src/googletest` | BSD-3-Clause | Required only for C++ unit test targets (`./ae/run.sh verify`, `unittest_*`). |
| **fio (Flexible I/O Tester)** | External system package (`fio`) | GPL-2.0 | Required only for real-cluster Ceph I/O benchmarks (Exp #2–#4, #8–#9). Must be linked with RBD engine support. |

## External Trace Datasets (Not Redistributed in Git)

The following external traces are referenced by Exp #5 and Exp #11 and are **not** bundled inside the public repository due to size and third-party dataset terms:

1. **Alibaba Cloud Block Storage (EBS) Trace** (Exp #5, Fig. 10):
   * Obtained from the public Alibaba Cloud Block Trace dataset and preprocessed into the 24-image `scaled24` workload (31,003,680 requests, 67,359 prefill objects, 4 MiB object size).
   * Verify local inputs via `./ae/run.sh trace --ebs <path-to-ceph_handoff>` (checks `manifest.json` SHA-256 `fcaf78f4c95577831b44a4691635a12ba320865276732f6cf6dbe1f2653d9f93`).
2. **IBM Docker Registry Trace** (Exp #11, Fig. 16):
   * Derived from the public IBM Docker Registry (`dal09_2017-07-18-2`) trace (59,722 backend objects, 204,501,042,848 bytes total, 9,071,642,272 bytes in `< 4 MiB` tail chunks = `4.436%`).
   * Verify local inputs via `./ae/run.sh trace --ibm <path-to-backend_objects.csv>` (checks SHA-256 `b4465aba1d12415900d5efc1c73541da2f707d5a21fe25078f964bf9cf5a7724`).

Users must obtain both traces under their respective upstream dataset licenses.
