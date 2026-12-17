# BLAST Multi-Host Experiment Tools

This directory provides a unified workflow for deterministic layout generation, read-only preflight, deployment, service control, smoke testing, and fixed-trace PUT/GET experiments.

The scripts target a disk fault domain: four disks on each Storage host run four separate Ambry DataNode/JVM instances. The three RF=3 replicas must use distinct `(hostname, port)` disk instances; a disk fault domain does not require three distinct physical hosts.

## Profiles

| File | Storage hosts | Disks | Partitions | PUT/GET objects |
|---|---:|---:|---:|---:|
| `fd8-p96-disk-cap70-4mib.json` | 8 | 32 | 96 | 140,030 |
| `fd12-p144-disk-cap70-4mib.json` | 12 | 48 | 144 | 210,045 |
| `fd16-p192-disk-cap70-4mib.json` | 16 | 64 | 192 | 280,060 |

All profiles use RF=3, 4-MiB objects, approximately 70% actual filesystem-used delta, four clients, 16 Frontends, 16 workload processes, and total concurrency 64. Treat the profile JSON as the source of truth.

## Entry points

```text
scripts/test_critical.sh          Critical no-MySQL regressions
scripts/build_candidate.sh        Candidate JAR and build metadata
scripts/run_offline_simulation.sh Static-layout simulation
scripts/manage_cluster.sh         generate/preflight/deploy/start/status/stop
scripts/smoke_test.py             One 4-MiB POST and content-verified GET
workload/formal_client.py         Fixed PUT and non-repeating/pseudorandom GET
```

See [../docs/MULTI_HOST_DEPLOYMENT.md](../docs/MULTI_HOST_DEPLOYMENT.md) and [../docs/EXPERIMENT_PROTOCOL.md](../docs/EXPERIMENT_PROTOCOL.md).

The generator emits HardwareLayout, PartitionLayout, fingerprinted weights, per-instance Storage properties, four Frontend modes, `validation.json`, `manifest.json`, and `profile.sha256`. Generated directories and local inventories are excluded by `.gitignore`. `fixtures/scale16-profile-a` is a deterministic, credential-free fixture that ensures `BlastStaticLayoutGeneratorTest` executes instead of skipping.
