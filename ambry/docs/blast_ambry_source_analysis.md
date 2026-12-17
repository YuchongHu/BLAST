# BLAST–Ambry Source Integration Analysis

## Baseline and scope

The implementation is based on LinkedIn Ambry v0.5.172, commit `2ff84c464bdf935197c0de19fa77ccc1ecc44c8d`. BLAST changes writable-partition selection for new PUT operations while retaining Native Ambry as a first-class baseline. It does not change the partition-replica layout at runtime, replica placement, Blob ID format, or on-disk storage format.

Relative to the upstream commit, the core implementation adds 608 production Java lines and removes five (net +603). Regression tests add 782 lines and remove four. These Git line counts include comments and blank lines and therefore should not be described as strict source lines of code.

## Production integration

### Configuration and API

`ClusterMapConfig` defines:

- selector mode: `native`, `blast-full`, or `blast-d`;
- BLAST-D candidate count;
- weight-file path;
- selector-stat output path.

`RestUtils` exposes the PUT mapping-key header. `ClusterMap` provides the mapping-aware writable-partition selection entry point while preserving the existing Native API.

### Selector implementation

`BlastPartitionSelector` is the main implementation. It:

- loads and validates a versioned JSON weight document;
- validates cluster name, partition count, RF, complete partition-ID set, finite positive weights, normalized weight sum, and layout fingerprint;
- uses a request-scoped mapping key;
- implements deterministic weighted rendezvous hashing;
- scores every writable partition in Full mode;
- samples `d` distinct writable candidates without replacement in D mode;
- applies the same weight and WRH function to Full and D candidates;
- makes D equivalent to Full when `d` reaches the writable-partition count;
- records weight-load, fallback, invalid-weight, candidate-score, and selection statistics.

Native mode stays on Ambry's original selection path and does not load BLAST weights.

### Static and Helix cluster maps

`StaticClusterManager`, `PartitionLayout`, and `HelixClusterManager` delegate mapping-aware PUT selection to BLAST only when the configured mode requests it. `ClusterMapUtils` computes the canonical partition-to-replica fingerprint used to bind a weight file to one exact layout.

### Router behavior

`PutOperation` creates one logical mapping key and reuses it throughout the operation. Slip-put and partition reselection do not generate a new key. This makes weighted selection stable across retries while still allowing exclusion of failed candidates.

GET and DELETE do not run BLAST. Ambry's Blob ID already encodes the selected partition, so existing-object operations recover and route to that partition directly.

## Weight generation

Offline tools construct a disk-by-partition incidence matrix:

```text
A[i,p] = 1 iff partition p has a replica on disk i
```

They solve for partition probabilities `w` that minimize disk-load error:

```text
minimize ||A w - b||²
subject to sum(w) = 1 and w >= 0
```

The bounded variant additionally restricts each weight to 0.5–1.5 times Uniform. Runtime Java code loads the resulting static weights; it does not solve the optimization problem per request.

## Mapping-key semantics

The mapping key identifies a logical PUT attempt family, not an existing blob. Requirements are:

- one key per logical new PUT;
- reuse across network retries and slip-put/reselection;
- different independent PUTs receive different keys;
- GET and DELETE never create or consume a selector mapping key.

The fixed workload client derives reproducible experiment keys from the run scope, payload seed, and object index. Production callers may supply an opaque request-scoped key.

## Regression coverage

### `BlastPartitionSelectorTest`

Coverage includes:

- Native uses the original path and does not load weights;
- Full scores all writable partitions;
- D samples exactly `d` distinct candidates;
- Full and D use the same WRH golden vector;
- `d >= P` is identical to Full;
- deterministic selection and order independence;
- invalid mode, invalid D, malformed weights, missing partitions, NaN, and weight-sum validation;
- layout fingerprint mismatch and fallback counters;
- observed weighted frequencies.

### `BlastStaticLayoutGeneratorTest`

This test creates deterministic Ambry-valid static layouts, checks replica and capacity constraints, verifies reproducibility, reloads a scale-16 fixture through production layout classes, and validates Python/Java D7 selection parity. The archive test runner supplies explicit fixtures so both tests execute with `skipped=0`.

### Router regressions

- `PutOperationTest` checks one mapping key per logical PUT and reuse during reselection.
- `GetBlobOperationTest` checks that GET uses the Blob ID partition without selection.
- `DeleteManagerTest` checks the same property for DELETE.
- `NonBlockingRouterTest` retains broader integration coverage, while MySQL-backed Repair Requests tests remain external-fixture-only.

## MySQL boundary

The formal Native/Full/D7/D20 experiments do not use MySQL or MySQL-backed Repair Requests. The complete upstream Ambry source still contains its original MySQL modules, and a full `allJar` build compiles them, but formal runtime properties do not configure or load them.

Test reporting distinguishes:

- `PASSED_CRITICAL_TESTS`: BLAST and no-MySQL Router paths that executed successfully;
- `EXPECTED_SKIPS`: unrelated conditional upstream cases;
- `NOT_RUN_EXTERNAL_FIXTURE`: database tests that require external MySQL;
- `FAILURES`: actual executed-test failures.

Unexecuted database tests are never reported as passing.

## Deployment architecture

Paper experiments use four DataNode/JVM instances per Storage host, one per physical disk. Four client hosts each run four Frontends. Generated layouts support 8/P96, 12/P144, and 16/P192 profiles with RF=3 and a disk fault domain.

The deployment workflow is:

1. generate and validate a deterministic layout and weight manifest;
2. run read-only Ansible preflight;
3. build the candidate JAR after critical tests pass;
4. deploy into `/opt/ambry-blast` and profile-specific data subdirectories;
5. start exactly one selector mode;
6. run smoke and fixed-object experiments;
7. stop all experiment services before any separately authorized cleanup.

Deployment scripts do not format disks, edit fstab, mount filesystems, install MySQL, or erase data.

## Known limitations

- Weights are static and tied to one exact layout fingerprint.
- Dynamic Helix layout evolution and online weight reload are outside the experiment scope.
- A disk fault domain does not guarantee replicas on distinct physical hosts.
- Core capacity-scale tables contain one formal round per mode/topology; small differences between Full and D20 are not statistical-significance claims.
- The fixed 4-MiB protocol is designed to expose disk balance effects and does not reproduce arbitrary immutable-object size distributions.

## Reproduction entry points

```bash
./blast-experiments/scripts/test_critical.sh
./blast-experiments/scripts/run_offline_simulation.sh
./blast-experiments/scripts/build_candidate.sh
./blast-experiments/scripts/manage_cluster.sh generate PROFILE OUTPUT
```

See `README.md`, `docs/MULTI_HOST_DEPLOYMENT.md`, and `docs/EXPERIMENT_PROTOCOL.md` for complete instructions.
