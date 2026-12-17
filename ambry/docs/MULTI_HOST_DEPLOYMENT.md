# Multi-Host Deployment Guide

## 1. Deployment model and prerequisites

- The controller has Ansible and can access all hosts with an experiment-specific SSH key.
- Storage short hostnames follow `storage01`... and clients follow `client01`....
- Every Storage host has four independently mounted ext4 filesystems at `/mnt/ambry-disk1` through `/mnt/ambry-disk4`.
- Java is installed on all hosts; clients additionally have Python 3 and `requests`.
- Storage ports 6767–6770 and client ports 1274–1277 are unused.
- Network, time synchronization, and resource limits are consistent across experiment hosts.

The repository does not discover or format disks, edit fstab, mount filesystems, install packages, or erase data. Administrators must perform such operations in a separate authorized change window.

## 2. Inventory and name resolution

Copy `blast-experiments/inventory/inventory.example.ini` to the ignored `inventory.ini`, then replace documentation addresses and the SSH-key path. DNS or `/etc/hosts` must resolve all short inventory hostnames on every machine. Never commit real addresses or keys.

```bash
ANSIBLE_CONFIG=blast-experiments/ansible.cfg \
ansible -i blast-experiments/inventory/inventory.ini all -m ping
```

## 3. Generate and audit a layout

```bash
PROFILE=blast-experiments/config/profiles/fd16-p192-disk-cap70-4mib.json
INV=blast-experiments/inventory/inventory.ini
GEN=blast-experiments/generated/fd16-p192

./blast-experiments/scripts/manage_cluster.sh generate "$PROFILE" "$GEN"
python3 -m json.tool "$GEN/validation.json"
sha256sum -c "$GEN/profile.sha256"
./blast-experiments/scripts/manage_cluster.sh preflight "$PROFILE" "$INV"
```

The generator refuses to overwrite a non-empty directory. `validation.json` must confirm the expected topology, RF, disk count, distinct replica disks, positive finite weights, and matching fingerprint.

Preflight is read-only. Any hostname, mount, filesystem, capacity, port, or active-Ambry mismatch aborts the workflow. Do not automatically stop an existing cluster to make preflight pass.

## 4. Build and deploy

```bash
./blast-experiments/scripts/test_critical.sh
./blast-experiments/scripts/build_candidate.sh
./blast-experiments/scripts/manage_cluster.sh deploy "$PROFILE" "$INV" "$GEN" \
  blast-experiments/generated/build/ambry.jar
```

Deployment writes `/opt/ambry-blast` and profile-specific subdirectories such as `/mnt/ambry-disk1/ambry-fd16-p192-disk-cap70-4mib`. It neither overwrites unrelated Ambry data directories nor starts services automatically.

## 5. Start, smoke test, and stop

```bash
./blast-experiments/scripts/manage_cluster.sh start "$INV" native
./blast-experiments/scripts/manage_cluster.sh status "$INV"
python3 blast-experiments/scripts/smoke_test.py --host CLIENT_IP --port 1274
./blast-experiments/scripts/manage_cluster.sh stop "$INV"
```

Replace `native` with `blast-full`, `blast-d7`, or `blast-d20`. Storage instances listen on 6767–6770; Frontends listen on 1274–1277. Stop the current mode and verify port release before switching. If a clean baseline is required, data removal needs separate administrator authorization; this repository has no automatic wipe operation.

## 6. Common failures

- **Active Ambry detected:** stop and verify that the inventory does not include a protected cluster.
- **Mount check failure:** stop; never allow experiment data to fall through to the system filesystem.
- **Weight fingerprint mismatch:** regenerate layout and weights from the same profile; do not mix artifacts.
- **Frontend 503 or failed PUT:** inspect Storage instances, cluster name, hostname resolution, and server logs.
- **One host fails during a measured run:** invalidate the round; do not silently retry only failed requests.
- **MySQL error:** formal properties must not contain MySQL or Repair Requests settings; audit the JAR and properties.
