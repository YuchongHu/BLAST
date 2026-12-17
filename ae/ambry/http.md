# Optional multi-host Ambry HTTP experiment

This procedure exercises the archived disk-domain design with a fresh build. The [evidence limits](README.md) apply to every run. Only local generation, tests, the JAR build, playbook syntax, process planning and mocked manifest handling have been checked for AE. The deployment and live traffic steps require dedicated test hardware.

## Resources

Use the [profile JSON](../../ambry/blast-experiments/config/profiles) for the experiment dimensions. Each storage host has four independently mounted ext4 filesystems and one DataNode JVM per disk. Each partition has three distinct disk replicas. Multiple replicas may share a physical host.

| Profile prefix | Storage hosts | Disks | Partitions | POSTs, then the same number of GETs |
|---|---:|---:|---:|---:|
| fd8-p96 | 8 | 32 | 96 | 140,030 |
| fd12-p144 | 12 | 48 | 144 | 210,045 |
| fd16-p192 | 16 | 64 | 192 | 280,060 |

* Use four additional clients. Each runs four Frontend JVMs and four concurrent load processes with four requests outstanding per process. Total concurrency is 64. Use 4 MiB objects, HTTP POST for PUT and a cold GET pass over the same mode's corpus.
* The archive reports about 97.87 GiB of filesystem capacity per disk and about 70% aggregate used-space delta. The fixed object count determines the workload. Larger disks change the fill percentage. Allow at least the historical usable capacity plus appropriate operational headroom. The bundled preflight checks only 35 GB free, below even the **average** 51.28 GiB of replicated payload per disk. The historical peak single-disk use reached 84.85%. Verify per-disk free space independently before writing.
* JVM maxima per storage host total 24 GiB heap plus 8 GiB direct buffers. Per client they total 16 GiB heap plus 8 GiB direct buffers. Also budget for native memory, OS, clients and filesystem cache. See [storage](../../ambry/blast-experiments/deploy/bin/start-storage.sh) and [frontend](../../ambry/blast-experiments/deploy/bin/start-frontend.sh) flags. Record actual CPU, memory, network, storage and synchronization settings.
* The 12 historical cells took roughly 17–19.2 minutes of combined measured PUT and GET time **each**, about 3.5 hours total, excluding provisioning, replication convergence, resets and cold-cache preparation. Runtime varies with hardware.

## Prepare locally

From a fresh shell in the repository root, configure JDK 11 and run the [Java checks](README.md) first. Use a controller with Ansible, SSH and a working Python environment. Ansible Core 2.16.20 was used to check playbook syntax on Python 3.10.12. Use an isolated environment on each client with the same source checkout and `python3 -m pip install -r ambry/blast-experiments/requirements.txt`. The HTTP client imports Requests, tested at 2.34.2. MySQL services are unnecessary.

```bash
cd ambry
OUT=$(mktemp -d)
S=./blast-experiments/scripts
P=blast-experiments/config/profiles/fd8-p96-disk-cap70-4mib.json
"$S/build_candidate.sh" "$OUT/build"
"$S/manage_cluster.sh" generate "$P" "$OUT/layout"
(cd "$OUT/layout" && sha256sum -c profile.sha256)
python3 -m json.tool "$OUT/layout/validation.json"
```

Expect `PASS`, positive finite weights, no disk with zero replicas and distinct replica disks. All three profiles generated and passed checksum validation in the local check. The 32/48/64-disk expected native imbalance was 11.111% in each profile. The respective weighted expectations were approximately 0.352%, 0.192% and 0.168%. These are theoretical loads only.

The generator uses a disk membership target of 8 or 10 replicas per disk, LSQR and projection to [0.5/P, 1.5/P] for P partitions. The lower bound was active for all three profiles. It supplies explicit D7 and D20 settings. Automatic minimum-d selection for a specified imbalance target remains unverified. Record the new layout fingerprint and weights hash. The historical D20 and Native/Full batches have different fingerprints at each scale, and regenerated profiles differ from both. The fingerprint includes names, ports and mount paths and enters the hash calculation. A difference alone cannot identify whether the underlying placement changed. At every scale the audit files agree on the object index sets and payload digest across modes, while D20 has a different mapping-key digest from Native, Full and D7. Compare D20 as a separate batch.

## Deploy only to an isolated test cluster

Follow [hostname, SSH and mount prerequisites](../../ambry/docs/MULTI_HOST_DEPLOYMENT.md). Copy the inventory example to a **private** local path and configure exactly the selected number of storage nodes and four clients. Each storage host needs `/mnt/ambry-disk1` through `/mnt/ambry-disk4`. Use matching short hostnames and verifiable SSH host keys. Check ports 6767–6770 on storage and 1274–1277 on clients. Use only synthetic data. The sample KMS setting is shared with upstream test configurations.

Deployment writes under `/opt/ambry-blast`, the profile-specific mount directories and `/etc/systemd/system` with administrative privileges. The launcher replaces prior same-mode selector statistics. Archive results before restarting. Run these commands **only** on fresh, dedicated test resources. The preflight and deploy steps need an explicitly configured inventory.

```bash
: "${INVENTORY:?set the absolute path to your private inventory}"
MODE=native
"$S/manage_cluster.sh" preflight "$P" "$INVENTORY"
"$S/manage_cluster.sh" deploy "$P" "$INVENTORY" "$OUT/layout" "$OUT/build/ambry.jar"
"$S/manage_cluster.sh" start "$INVENTORY" "$MODE"
"$S/manage_cluster.sh" status "$INVENTORY"
python3 "$S/smoke_test.py" --host client01 --port 1274
```

Expect HTTP 201 followed by HTTP 200 and exact payload equality. Exclude this blob from measured requests. On failure stop this test cluster, retain diagnostics, and check layout hashes, hostname resolution, mounts and service logs before proceeding.

## Run the workload

On **each client**, from its own checkout root, use the same profile and mode as the controller. Set `CLIENT` to 1 through 4 for client01 through client04. Use the same private local output root for both phases on that client. These commands only print the four local process commands.

```bash
P=ambry/blast-experiments/config/profiles/fd8-p96-disk-cap70-4mib.json
MODE=native
CLIENT=1
RUN=$(mktemp -d)
python3 ae/ambry/client_phase.py "$P" "$MODE" "$CLIENT" put "$RUN"
python3 ae/ambry/client_phase.py "$P" "$MODE" "$CLIENT" get "$RUN"
```

1. Add `--execute` to the **put** command on all four hosts and synchronize their starts. The helper checks the hostname and deployed mode/profile, then runs the original [formal client](../../ambry/blast-experiments/workload/formal_client.py) against local Frontends. The four hosts must coordinate phase barriers externally. A failed or incomplete phase invalidates the round.
2. Check 16 disjoint index ranges, the exact request count, HTTP 201, unique Blob IDs and zero errors. Wait for replication and writes to stabilize. Save capacity, disk and service metrics, apply a consistent cold-cache protocol approved for the dedicated cluster and record it. The archive does not supply the historical cache-control command.
3. Add `--execute` to **get** only after all PUT clients complete the barrier. Check HTTP 200, 4 MiB responses, and exact equality of the PUT and GET Blob ID sets. Use the [verify example](../../ambry/docs/EXPERIMENT_PROTOCOL.md) with a collected PUT manifest and the matching PartitionLayout to sample content and replica correctness.
4. Collect `$RUN/<profile>/<mode>/clientNN/{put,get}/<process>/` with `summary.json`, `requests.csv` and PUT `blobs.csv`. Keep raw IDs private. For each phase divide successful operations by the global elapsed interval from earliest start to latest completion with synchronized clocks. Compute p99 from pooled successful request latencies using linear interpolation. Compute disk imbalance as 100 × (maximum replica bytes / mean replica bytes − 1). Report filesystem used-space delta separately.
5. On the controller run `"$S/manage_cluster.sh" stop "$INVENTORY"`. Save selector statistics, logs, JAR and layout hashes. Repeat for `blast-full`, `blast-d7` and `blast-d20` only after restoring an equivalent clean test baseline. The scripts do not automate a data reset.

The helper matches the checked-in per-process counts, payload seeds and request seeds for all 384 archived process/phase entries. It explicitly uses contiguous PUT indices, a profile-wide mapping scope, and local GET shards sorted by object index before seeded permutation. The original controller and per-request traces are missing, so exact equivalence of key scopes and shard assignments is unknown. These commands support a new HTTP comparison. Keep all runs separate from the historical summaries and from the manuscript's fio results.
