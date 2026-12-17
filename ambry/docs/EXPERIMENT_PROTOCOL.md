# Fixed 4-MiB Capacity-Scale Experiment Protocol

## 1. Objective and controlled variables

The core comparison is Native, BLAST-Full, BLAST-D7, and BLAST-D20. Every mode uses the same topology, layout, RF, object size, object count, payload seed, object indices, concurrency, and GET order; only the writable-partition selector changes. Profile object counts target approximately 70% aggregate actual filesystem-used delta.

The workload uses Ambry HTTP POST and GET, not fio. Each PUT creates an immutable blob, and GET reads the corpus created by the same mode; this is not block-offset trace replay.

## 2. Per-mode sequence

1. Confirm that the mode starts from a clean, equivalent profile-specific directory.
2. Start Storage and the selected Frontend mode; verify all instances.
3. Run a small smoke test outside the measured interval.
4. Start 16 workload processes across four clients, with concurrency 4 per process, and issue the profile's fixed PUT count.
5. Merge process `blobs.csv` files and verify unique object indices, HTTP 201, object size, and total count.
6. Wait for replication and disk writes to stabilize; record `df`, iostat, and service metrics, and apply the same cache protocol in every mode.
7. Split the corpus into 16 non-overlapping shards and GET each blob exactly once.
8. Verify HTTP 200 and 4-MiB responses; sample payload SHA-256 and partition correctness.
9. Save summaries, manifests, layout/JAR hashes, environment data, and disk-capacity snapshots.

Do not reuse Blob IDs created by a different selector mode. Deterministic payload definitions and request indices may be reused.

## 3. Client examples

```bash
python3 -m pip install -r blast-experiments/requirements.txt

python3 blast-experiments/workload/formal_client.py load \
  --operation put --url http://127.0.0.1:1274 --concurrency 4 \
  --count 8752 --payload-seed 20260801 --request-seed 1 \
  --corpus-name native-run1 --mapping-scope fd8-p96-native-run1 \
  --object-index-offset 0 --stop-on-failure \
  --result-dir results/raw/native/client01-process01-put

python3 blast-experiments/workload/formal_client.py load \
  --operation get --url http://127.0.0.1:1274 --concurrency 4 \
  --count 8752 --payload-seed 20260801 --request-seed 1 \
  --corpus-name native-run1 --blob-pool corpus-part-01.csv \
  --get-order permutation --stop-on-failure \
  --result-dir results/raw/native/client01-process01-get
```

The controller assigns non-overlapping offsets/counts and corpus shards. The client records per-request nanosecond latency, a blob manifest, and a summary; HTTP automatic retries are disabled.

```bash
python3 blast-experiments/workload/formal_client.py verify \
  --url http://127.0.0.1:1274 --blob-pool all-blobs.csv \
  --sample-count 100 --sample-seed 20260801 \
  --partition-layout blast-experiments/generated/fd8-p96/PartitionLayout.json \
  --result-dir results/raw/native/correctness
```

## 4. Metrics

- PUT IOPS = successful POST count / actual PUT wall-clock interval.
- GET IOPS = successful GET count / actual GET wall-clock interval.
- PUT/GET P99 = the 99th percentile of successful end-to-end request latency for each operation.
- Throughput = successful logical bytes / actual wall-clock interval.
- Disk imbalance `λ = (max(disk bytes) - mean(disk bytes)) / mean(disk bytes) × 100%`.

Failed requests are excluded from successful IOPS but must be reported; formal paper rounds require zero errors. Do not add per-process IOPS unless their measurement windows are identical. Prefer aggregation over the global earliest-start to latest-completion interval.

Current core tables are single-round capacity-scale results. They support engineering trends but not statistical-significance claims for Full-versus-D20 differences below approximately 1%. Significance analysis requires at least three rounds with rotated mode order.
