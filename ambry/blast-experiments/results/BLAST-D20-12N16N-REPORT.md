# Ambry BLAST-D20 4-MiB, Approximately 70%-Capacity Report

## Status and protocol

Both runs are `COMPLETE_VALID`, both control-variable audits are `PASS`, and request errors are zero. The experiment uses neither EC, MySQL, nor fio; it exercises the BLAST-D20 production path through Ambry HTTP POST/GET.

| Parameter | Setting |
|---|---|
| Selector | BLAST-D20, `d=20` |
| Fault domain | Disk; one DataNode/JVM per disk |
| RF | 3 |
| Object size | Fixed 4 MiB |
| Clients | Four physical clients |
| Frontends | Four per client, 16 total |
| Load processes | 16 at c4, total concurrency 64 |
| Write | Fixed-count Ambry POST, no application retry |
| Read | One non-repeating cold-cache GET over successful PUTs |
| Metrics | IOPS over a common wall-clock phase; P99 over all request samples |
| Capacity target | Approximately 70% actual filesystem-used delta |

## Formal results

| Topology | PUT/GET objects | PUT IOPS | PUT MiB/s | PUT P99 | GET IOPS | GET MiB/s | GET P99 | Used delta | lambda |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 12 hosts, 48 disks, P144 | 210,045 / 210,045 | 438.394 | 1,753.575 | 1,008.318 ms | 372.215 | 1,488.858 | 1,954.107 ms | 69.8486% | 2.7970% |
| 16 hosts, 64 disks, P192 | 280,060 / 280,060 | 564.438 | 2,257.752 | 913.037 ms | 495.357 | 1,981.429 | 1,749.878 ms | 69.8522% | 2.2638% |

| Topology/operation | Mean | P50 | P95 | P99 | Max |
|---|---:|---:|---:|---:|---:|
| P144 PUT | 143.993 ms | 40.848 ms | 597.939 ms | 1,008.318 ms | 2,527.498 ms |
| P144 GET | 167.923 ms | 18.655 ms | 987.588 ms | 1,954.107 ms | 5,140.327 ms |
| P192 PUT | 111.794 ms | 31.387 ms | 489.722 ms | 913.037 ms | 2,626.378 ms |
| P192 GET | 127.032 ms | 19.039 ms | 754.341 ms | 1,749.878 ms | 5,111.425 ms |

| Capacity metric | 12/P144 | 16/P192 |
|---|---:|---:|
| Aggregate filesystem capacity | 5,044,284,555,264 B | 6,725,712,740,352 B |
| Actual used delta | 3,523,362,500,608 B | 4,698,061,291,520 B |
| Used-delta ratio | 69.8486% | 69.8522% |
| Per-disk data min/mean/max | 50.262 / 51.281 / 52.715 GiB | 50.188 / 51.281 / 52.441 GiB |
| lambda | 2.7970% | 2.2638% |
| CV | 0.9597% | 0.9850% |
| Zero-data disks | 0 | 0 |
| Highest per-disk filesystem use | 76.5658% | 77.6558% |
| Minimum per-disk free bytes | 19,241,320,448 B | 18,095,833,088 B |

Scaling from 12/P144 to 16/P192 while proportionally increasing objects and retaining concurrency 64 raises PUT IOPS by 28.75%, GET IOPS by 33.08%, lowers PUT P99 by 9.45%, GET P99 by 10.45%, and lambda by 19.06%. Multiple topology variables change, so this is not a partition-count-only causal comparison.

## Selector audit

| Audit item | 12/P144 | 16/P192 |
|---|---:|---:|
| Formal PUT + smoke PUT | 210,046 | 280,061 |
| Candidate/score total | 4,200,920 | 5,601,220 |
| Candidates per first mapping | 20 | 20 |
| Fallback | 0 | 0 |
| Invalid weight | 0 | 0 |
| Reselection excess | 0 | 0 |
| Weight SHA-256 | `e3e8d57d7824e77a039932397568d9db296fc2d2e5246d88c0da0e0ad3e93d3e` | `94a3d9a935993bd20cce3b8a91c76ecea7719c1e18e19a0990c4f4c6047fd8f7` |
| Layout fingerprint | `sha256:0414d6f8eec45dcc736d8549a86f4d8c6e032e76b3f9647790da37e47d634693` | `sha256:ed2fadfe557d51c9854c3a4bef14f66819e3f80628e083784d4a2f1bac270e00` |

Candidate counts equal mapping counts × 20. PUT retries reuse the mapping key, and GET uses the existing Blob ID without a new partition selection. PUT/GET/blob sets match, indices are unique, sizes are exactly 4 MiB, and status codes are 201/200.

## Reference comparison

Native/Full/D7 values below are same-parameter single rounds from a different execution time. They support trends, not randomized repeated-measure inference.

| Topology/mode | PUT IOPS | PUT P99 | GET IOPS | GET P99 | lambda |
|---|---:|---:|---:|---:|---:|
| P144 Native | 411.758 | 1,172.681 ms | 336.982 | 3,450.248 ms | 13.1034% |
| P144 Full | 441.141 | 1,001.640 ms | 372.883 | 2,030.710 ms | 1.7306% |
| P144 D7 | 440.234 | 1,009.920 ms | 370.266 | 2,232.066 ms | 3.2769% |
| **P144 D20** | **438.394** | **1,008.318 ms** | **372.215** | **1,954.107 ms** | **2.7970%** |
| P192 Native | 530.269 | 993.134 ms | 451.442 | 2,251.485 ms | 12.6463% |
| P192 Full | 569.028 | 885.843 ms | 496.252 | 1,702.993 ms | 1.6392% |
| P192 D7 | 569.037 | 900.142 ms | 491.893 | 1,896.028 ms | 3.6654% |
| **P192 D20** | **564.438** | **913.037 ms** | **495.357** | **1,749.878 ms** | **2.2638%** |

Relative to Native, P144 D20 improves PUT IOPS by 6.47%, GET IOPS by 10.46%, and reduces PUT P99, GET P99, and lambda by 14.02%, 43.36%, and 78.65%. P192 D20 improves PUT IOPS by 6.44%, GET IOPS by 9.73%, and reduces the same metrics by 8.07%, 22.28%, and 82.10%.

## Fault-domain limitation

The disk fault domain guarantees distinct logical disk DataNodes, not distinct physical hosts. P144 has 113 partitions across three hosts and 31 across two. P192 has 159 across three, 32 across two, and one partition whose replicas occupy three disks on one host. These results establish disk-level balance, not node-fault-domain durability.

Each D20 topology was measured once. Absolute performance, capacity, error count, and balance describe these rounds. Stable between-mode inference requires repeated rounds with rotated order and uncertainty reporting.
