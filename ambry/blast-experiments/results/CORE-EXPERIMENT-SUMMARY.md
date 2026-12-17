# Core Ambry Native, BLAST-Full, and BLAST-D20 Results

## 1. Purpose

This report summarizes the primary capacity-scale Ambry + BLAST experiments under a disk fault domain. The main comparison is:

1. **Ambry Native:** the original writable-partition selection path.
2. **BLAST-Full:** score every writable partition with BLAST weights and WRH.
3. **BLAST-D20:** select 20 distinct candidates for each new PUT, then use the same weights and WRH scorer as Full.

BLAST-D7 appears as a supplementary result. BLAST substantially improves disk balance, increases PUT/GET throughput, and reduces P99 tail latency. D20 approaches Full's I/O performance while evaluating far fewer candidates.

## 2. Experiment design

| Physical Storage hosts | Disk DataNodes | Partitions | PUT objects | GET objects |
|---:|---:|---:|---:|---:|
| 8 | 32 | 96 | 140,030 | 140,030 |
| 12 | 48 | 144 | 210,045 | 210,045 |
| 16 | 64 | 192 | 280,060 | 280,060 |

Controlled conditions:

- Four physical disks and four DataNode/JVM instances per Storage host.
- Disk fault domain and RF=3; every partition uses three distinct disk DataNodes.
- Fixed 4-MiB objects.
- Approximately 70% aggregate actual filesystem-used delta.
- Four physical clients, four Frontends per client, and 16 Frontends total.
- Sixteen workload processes at concurrency 4 each; total concurrency 64.
- Application-level automatic retries disabled.
- Fixed-count PUT followed by one non-repeating cold-cache GET over the same corpus.
- PUT and GET IOPS/P99 measured separately through Ambry HTTP POST/GET, not fio.

Native, Full, and D7 are from the original three-mode single-round matrix. D20 was run later under the same topology, capacity, object count, concurrency, and request protocol. Large differences support engineering trends; Full-versus-D20 throughput differences below approximately 1% are not treated as statistically significant. Formal significance claims require repeated rounds with rotated mode order.

## 3. Core results

Disk imbalance is:

`lambda = (maximum per-disk bytes - mean per-disk bytes) / mean per-disk bytes × 100%`

Lower lambda indicates better balance.

### 3.1 Disk balance

| Scale | Native lambda | BLAST-Full lambda | BLAST-D20 lambda | Full reduction vs Native | D20 reduction vs Native |
|---|---:|---:|---:|---:|---:|
| 8/P96 | 12.464% | **1.304%** | 1.814% | 89.54% | 85.44% |
| 12/P144 | 13.103% | **1.731%** | 2.797% | 86.79% | 78.65% |
| 16/P192 | 12.646% | **1.639%** | 2.264% | 87.04% | 82.10% |

Native remains between 12.46% and 13.10% at all scales. Full reduces lambda to 1.30%–1.73%; D20 reaches 1.81%–2.80% and removes 78.65%–85.44% of Native imbalance.

### 3.2 PUT IOPS

| Scale | Mode | PUT IOPS | PUT throughput | IOPS vs Native |
|---|---|---:|---:|---:|
| 8/P96 | Native | 282.857 | 1,131.428 MiB/s | — |
| 8/P96 | Full | 304.333 | 1,217.331 MiB/s | +7.59% |
| 8/P96 | D20 | **305.013** | **1,220.051 MiB/s** | +7.83% |
| 12/P144 | Native | 411.758 | 1,647.033 MiB/s | — |
| 12/P144 | Full | **441.141** | **1,764.566 MiB/s** | +7.14% |
| 12/P144 | D20 | 438.394 | 1,753.575 MiB/s | +6.47% |
| 16/P192 | Native | 530.269 | 2,121.076 MiB/s | — |
| 16/P192 | Full | **569.028** | **2,276.113 MiB/s** | +7.31% |
| 16/P192 | D20 | 564.438 | 2,257.752 MiB/s | +6.44% |

Full and D20 improve PUT IOPS by 6.44%–7.83%. D20 differs from Full by +0.22%, −0.62%, and −0.81% at 8, 12, and 16 nodes.

### 3.3 GET IOPS

| Scale | Mode | GET IOPS | GET throughput | IOPS vs Native |
|---|---|---:|---:|---:|
| 8/P96 | Native | 227.977 | 911.908 MiB/s | — |
| 8/P96 | Full | **250.391** | **1,001.565 MiB/s** | +9.83% |
| 8/P96 | D20 | 249.959 | 999.836 MiB/s | +9.64% |
| 12/P144 | Native | 336.982 | 1,347.929 MiB/s | — |
| 12/P144 | Full | **372.883** | **1,491.534 MiB/s** | +10.65% |
| 12/P144 | D20 | 372.215 | 1,488.858 MiB/s | +10.46% |
| 16/P192 | Native | 451.442 | 1,805.768 MiB/s | — |
| 16/P192 | Full | **496.252** | **1,985.008 MiB/s** | +9.93% |
| 16/P192 | D20 | 495.357 | 1,981.429 MiB/s | +9.73% |

Full and D20 improve GET IOPS by 9.64%–10.65%. D20 is within approximately 0.17%–0.18% of Full.

### 3.4 PUT P99

| Scale | Mode | PUT P99 | Reduction vs Native |
|---|---|---:|---:|
| 8/P96 | Native | 1,408.734 ms | — |
| 8/P96 | Full | 1,213.791 ms | 13.84% |
| 8/P96 | D20 | **1,213.723 ms** | 13.84% |
| 12/P144 | Native | 1,172.681 ms | — |
| 12/P144 | Full | **1,001.640 ms** | 14.59% |
| 12/P144 | D20 | 1,008.318 ms | 14.02% |
| 16/P192 | Native | 993.134 ms | — |
| 16/P192 | Full | **885.843 ms** | 10.80% |
| 16/P192 | D20 | 913.037 ms | 8.07% |

### 3.5 GET P99

| Scale | Mode | GET P99 | Reduction vs Native |
|---|---|---:|---:|
| 8/P96 | Native | 3,815.602 ms | — |
| 8/P96 | Full | **2,250.484 ms** | 41.02% |
| 8/P96 | D20 | 2,399.827 ms | 37.10% |
| 12/P144 | Native | 3,450.248 ms | — |
| 12/P144 | Full | 2,030.710 ms | 41.14% |
| 12/P144 | D20 | **1,954.107 ms** | 43.36% |
| 16/P192 | Native | 2,251.485 ms | — |
| 16/P192 | Full | **1,702.993 ms** | 24.36% |
| 16/P192 | D20 | 1,749.878 ms | 22.28% |

Full and D20 reduce PUT P99 by 8.07%–14.59% and GET P99 by 22.28%–43.36%. D20's lower P144 GET P99 is from a separate round and is not evidence that D20 is inherently faster than Full.

## 4. Supplementary BLAST-D7 results

| Scale | lambda | PUT IOPS | PUT P99 | GET IOPS | GET P99 |
|---|---:|---:|---:|---:|---:|
| 8/P96 | 2.599% | 305.022 | 1,182.257 ms | 247.763 | 3,035.547 ms |
| 12/P144 | 3.277% | 440.234 | 1,009.920 ms | 370.266 | 2,232.066 ms |
| 16/P192 | 3.665% | 569.037 | 900.142 ms | 491.893 | 1,896.028 ms |

| Scale | PUT IOPS gain | GET IOPS gain | PUT P99 reduction | GET P99 reduction | lambda reduction |
|---|---:|---:|---:|---:|---:|
| 8/P96 | 7.84% | 8.68% | 16.08% | 20.44% | 79.15% |
| 12/P144 | 6.92% | 9.88% | 13.88% | 35.31% | 74.99% |
| 16/P192 | 7.31% | 8.96% | 9.36% | 15.79% | 71.02% |

D20 further reduces lambda relative to D7 by 30.19%, 14.64%, and 38.24% at 8, 12, and 16 nodes. D7 is the lower-computation option; D20 more closely approaches Full.

## 5. Scaling and capacity control

| D20 topology | PUT IOPS | GET IOPS | PUT P99 | GET P99 | lambda |
|---|---:|---:|---:|---:|---:|
| 8/P96 | 305.013 | 249.959 | 1,213.723 ms | 2,399.827 ms | 1.814% |
| 12/P144 | 438.394 | 372.215 | 1,008.318 ms | 1,954.107 ms | 2.797% |
| 16/P192 | 564.438 | 495.357 | 913.037 ms | 1,749.878 ms | 2.264% |

From 8 to 16 nodes, PUT IOPS increases 85.05%, GET IOPS 98.18%, PUT P99 falls 24.77%, and GET P99 falls 27.08%. Node count, disk count, partitions, and data volume all change together, so this is not a partition-count-only causal result.

| Scale | Native used delta | Full | D7 | D20 |
|---|---:|---:|---:|---:|
| 8/P96 | 69.8513% | 69.8525% | 69.8437% | 69.8409% |
| 12/P144 | 69.8449% | 69.8566% | 69.8518% | 69.8486% |
| 16/P192 | 69.8484% | 69.8537% | 69.8508% | 69.8522% |

All modes stay within 69.84%–69.86%, ruling out a materially smaller write volume as the source of performance differences.

## 6. Production-path audit

| Scale | Formal PUTs | Mappings including smoke | Total candidate scores | Candidates per new mapping |
|---|---:|---:|---:|---:|
| 8/P96 | 140,030 | 140,031 | 2,800,620 | 20 |
| 12/P144 | 210,045 | 210,046 | 4,200,920 | 20 |
| 16/P192 | 280,060 | 280,061 | 5,601,220 | 20 |

All D20 audits confirm total scores equal mappings × 20, retries reuse the PUT mapping key, GET uses the existing Blob ID, fallback and invalid-weight counts are zero, reselection excess is zero, PUT/GET/blob sets match, indices are unique, every object is 4 MiB, HTTP status is 201/200, formal errors are zero, MySQL is disabled, and no heap dump occurred.

## 7. Fault-domain limitation

This is a disk fault domain, not a physical-node fault domain. Replicas use distinct disk DataNodes but may share a physical host:

- P96: 66 partitions span three hosts and 30 span two.
- P144: 113 span three hosts and 31 span two.
- P192: 159 span three hosts, 32 span two, and one partition uses three disks on one host.

The results establish disk-level balance and I/O effects; they are not node-fault-domain durability results.

## 8. Conclusion

Across 8, 12, and 16 nodes with 4-MiB objects and approximately 70% filesystem-used delta, Native produces 12.5%–13.1% disk imbalance. Full reduces it to 1.3%–1.7%, and D20 to 1.8%–2.8%. Full and D20 improve PUT IOPS by roughly 6%–8%, GET IOPS by roughly 10%, and substantially reduce PUT/GET P99. D20 evaluates only 20 candidates while approaching Full's I/O performance, making it a practical balance between selection cost and load quality.

Compact source results are under `core-disk-domain/`; raw per-request data and blobs are intentionally excluded from the public archive.
