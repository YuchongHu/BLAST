# Ambry + BLAST Experiment Archive

This directory is a complete, independently buildable Ambry source snapshot with the BLAST partition-selection implementation, offline layout simulation, deterministic 8/12/16-node disk-fault-domain configuration generation, multi-host deployment scripts, a fixed 4-MiB workload client, and the core paper results.

The upstream base is commit `2ff84c464bdf935197c0de19fa77ccc1ecc44c8d` (Ambry v0.5.172). Provenance and licensing are documented in [UPSTREAM.md](UPSTREAM.md), [LICENSE](LICENSE), and [NOTICE](NOTICE). [README-UPSTREAM.md](README-UPSTREAM.md) preserves the original upstream README.

The archive excludes candidate JARs, Gradle caches, experiment blobs, raw per-request logs, GC logs, heap dumps, SSH keys, private addresses, and real inventories. The only retained JAR is `gradle-wrapper.jar`, which is required for builds. The experiment does not install, start, configure, or use MySQL or MySQL-backed Repair Requests.

## Selector modes

- `native`: the original Ambry writable-partition selection path.
- `blast-full`: scores every writable partition using BLAST weights and weighted rendezvous hashing (WRH).
- `blast-d7` / `blast-d20`: deterministically sample 7 or 20 distinct candidates and apply the same weights and WRH scorer used by Full.

A logical PUT reuses its mapping key across retries, slip puts, and reselection. GET and DELETE recover the partition from the existing Blob ID and do not invoke the selector. See [CHANGELOG-BLAST.md](CHANGELOG-BLAST.md) for production and test changes.

## Directory structure

```text
ambry/                         Complete Ambry Gradle multi-module source
├── blast_experiment/          Static-layout simulation and analysis
├── blast_runtime/             Earlier single-host runtime experiments
├── blast-experiments/         Standardized paper experiment entry point
│   ├── config/profiles/       8/P96, 12/P144, and 16/P192 profiles
│   ├── deploy/                Ansible, systemd units, and launchers
│   ├── inventory/             Sanitized inventory template
│   ├── scripts/               Build, test, generation, and management tools
│   ├── workload/              Fixed 4-MiB PUT/GET client
│   └── results/               Core summaries and compact machine-readable data
└── docs/                      Deployment, protocol, and safety documentation
```

## Build and critical regressions

Linux, a JDK, Python 3, and Bash are required. The first Gradle build may download dependencies.

```bash
cd /path/to/ambry
./blast-experiments/scripts/test_critical.sh
./blast-experiments/scripts/build_candidate.sh
```

`test_critical.sh` runs selector/layout tests and targeted no-MySQL Router regressions. MySQL-only Repair Requests tests are explicitly reported as `NOT_RUN_EXTERNAL_FIXTURE`; they are never represented as passing. The candidate JAR is written to `blast-experiments/generated/build/ambry.jar` by default.

## Offline simulation

```bash
./blast-experiments/scripts/run_offline_simulation.sh

./blast-experiments/scripts/manage_cluster.sh generate \
  blast-experiments/config/profiles/fd16-p192-disk-cap70-4mib.json \
  blast-experiments/generated/fd16-p192
```

The generator emits HardwareLayout, PartitionLayout, BLAST weights, four Frontend modes, per-Storage-instance properties, validation results, a layout fingerprint, and a SHA-256 manifest. It refuses to overwrite a non-empty output directory.

## Multi-host deployment overview

The deployment model uses four preformatted and mounted ext4 data disks per Storage host, one DataNode/JVM per disk, and four Frontends per client host. Scripts do not format disks, edit fstab, mount or unmount filesystems, install MySQL, or erase historical data.

```bash
cp blast-experiments/inventory/inventory.example.ini \
   blast-experiments/inventory/inventory.ini
# Replace documentation addresses and the SSH-key path locally.

PROFILE=blast-experiments/config/profiles/fd16-p192-disk-cap70-4mib.json
INV=blast-experiments/inventory/inventory.ini
GEN=blast-experiments/generated/fd16-p192

./blast-experiments/scripts/manage_cluster.sh generate "$PROFILE" "$GEN"
./blast-experiments/scripts/manage_cluster.sh preflight "$PROFILE" "$INV"
./blast-experiments/scripts/build_candidate.sh
./blast-experiments/scripts/manage_cluster.sh deploy "$PROFILE" "$INV" "$GEN" \
  blast-experiments/generated/build/ambry.jar
./blast-experiments/scripts/manage_cluster.sh start "$INV" native
./blast-experiments/scripts/manage_cluster.sh status "$INV"
python3 blast-experiments/scripts/smoke_test.py --host CLIENT_IP --port 1274
./blast-experiments/scripts/manage_cluster.sh stop "$INV"
```

Preflight is a read-only gate that validates inventory cardinality, hostnames, Java/Python, ports, services, four ext4 mount points, and free space. Deployment writes only `/opt/ambry-blast` and profile-specific data subdirectories. See [docs/MULTI_HOST_DEPLOYMENT.md](docs/MULTI_HOST_DEPLOYMENT.md).

## Formal experiment protocol

The core experiments use 4-MiB objects, RF=3, a disk fault domain, and 8/P96, 12/P144, and 16/P192 scales. Each mode starts from a clean equivalent baseline, performs a fixed PUT count to reach approximately 70% actual filesystem-used delta, and then performs one non-repeating GET over exactly the same blob corpus. Successful IOPS, throughput, and P99 are reported separately for PUT and GET. The workload uses Ambry HTTP POST/GET, not fio.

Native, Full, D7, and D20 use the same object count, payload seed, object indices, client concurrency, and GET order. Data cleanup is a separately authorized destructive operation and is not automated by this repository. See [docs/EXPERIMENT_PROTOCOL.md](docs/EXPERIMENT_PROTOCOL.md).

## Core results

See [CORE-EXPERIMENT-SUMMARY.md](blast-experiments/results/CORE-EXPERIMENT-SUMMARY.md). Across the capacity-scale runs:

- Native disk imbalance λ: 12.46%–13.10%.
- BLAST-Full λ: 1.30%–1.73%; BLAST-D20 λ: 1.81%–2.80%.
- Full/D20 PUT IOPS improvement over Native: 6.44%–7.83%.
- Full/D20 GET IOPS improvement over Native: 9.64%–10.65%.
- PUT P99 reduction: 8.07%–14.59%; GET P99 reduction: 22.28%–43.36%.

These are single-round capacity-scale results. Small Full-versus-D20 differences are not claimed to be statistically significant.

## Before publishing

1. Run critical tests, the build, and all three profile generators. See [VALIDATION.md](VALIDATION.md).
2. Ensure no real inventory, key, credential, private address, raw blob/request CSV, log, or heap dump is present.
3. Retain the Apache 2.0 `LICENSE`, `NOTICE`, `UPSTREAM.md`, and upstream commit.
4. Attribute the upstream Ambry copyright and identify the BLAST modifications.

See [docs/SAFETY.md](docs/SAFETY.md) for the safety boundary and archive checks.
