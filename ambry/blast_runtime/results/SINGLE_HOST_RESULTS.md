# Ambry and Ambry+BLAST Single-Host Multi-Process Experiment

## Scope

This is a single-host, multi-process, logical-node deployment. Logical nodes share one physical server's CPU, memory, network stack, and storage. Throughput and latency characterize implementation behavior and local contention, not real multi-server scalability.

## Environment

- CPU: Intel Xeon Silver 4214, 48 logical CPUs.
- Memory: 251 GiB.
- OS: Linux 5.15 x86-64 with glibc 2.35.
- JDK: OpenJDK 11.0.27; Gradle 7.6.6.
- Ambry commit: `2ff84c464bdf935197c0de19fa77ccc1ecc44c8d`.
- Candidate JAR SHA-256: `7015b020a7dee33189ff7f17bfe2c39d7f5cbed76a4075e34678a17bac005b48`.
- File descriptor limit: 1,048,576.

Logical disk directories were located on a shared filesystem and are not independent physical disks.

## Deployment and correctness

| Logical nodes | Logical disks | Replica stores | Startup result |
|---:|---:|---:|---|
| 3 | 12 | 36 | Uniform and BLAST succeeded |
| 8 | 32 | 288 | Uniform and BLAST succeeded |
| 12 | 48 | 432 | Uniform and BLAST succeeded |
| 16 | 64 | 576 | Uniform and BLAST succeeded |

Three-node smoke tests completed PUT, SHA256-verified GET, DELETE, HTTP 410 after deletion, and HTTP 410 after Frontend restart. Blob IDs mapped to three replica stores on three distinct logical nodes. CRUD also succeeded after stopping one Server.

## Logical balance and request results

| Nodes | Mode | PUT success | logical disk `_log` λ | logical disk CV | logical node λ | logical node CV | Throughput |
|---:|---|---:|---:|---:|---:|---:|---:|
| 8 | uniform | 10000/10000 | 10.72% | 0.0428 | 3.20% | 0.0173 | 978.4 ops/s |
| 8 | blast | 10000/10000 | 4.85% | 0.0251 | 1.89% | 0.0107 | 917.5 ops/s |
| 12 | uniform | 10000/10000 | 16.00% | 0.0467 | 5.32% | 0.0245 | 898.5 ops/s |
| 12 | blast | 10000/10000 | 6.72% | 0.0364 | 1.48% | 0.0110 | 812.2 ops/s |
| 16 | uniform | 10000/10000 | 11.15% | 0.0548 | 6.19% | 0.0324 | 785.2 ops/s |
| 16 | blast | 10000/10000 | 9.44% | 0.0449 | 2.51% | 0.0164 | 670.4 ops/s |

BLAST reduces logical disk/node λ by 54.73%/40.83% at 8 nodes, 58.00%/72.18% at 12 nodes, and 15.31%/59.48% at 16 nodes. Each group executes 10,000 1-KiB PUTs at concurrency 8, totaling 60,000 PUTs with zero failures.

## Offline versus runtime

| Nodes | Method | offline 1M disk λ | runtime 10K disk λ | offline 1M node λ | runtime 10K node λ |
|---:|---|---:|---:|---:|---:|
| 8 | uniform | 11.14% | 10.72% | 2.79% | 3.20% |
| 8 | blast | 0.69% | 4.85% | 0.20% | 1.89% |
| 12 | uniform | 11.34% | 16.00% | 2.91% | 5.32% |
| 12 | blast | 0.84% | 6.72% | 0.31% | 1.48% |
| 16 | uniform | 11.64% | 11.15% | 2.99% | 6.19% |
| 16 | blast | 1.06% | 9.44% | 0.37% | 2.51% |

Runtime λ is larger because only 10,000 PUTs are issued and maximum-value statistics are sensitive to sampling extremes. Ambry message-record/header overhead explains the difference between logical payload bytes and `_log` apparent-size growth.

## Selector and fallback

All BLAST weights pass schema, cluster, partition-count, RF, partition-ID-set, and SHA-256 fingerprint checks. Every scale reports `load_success=1`, `load_failure=0`, `invalid_candidate_weight=0`, and `fallback=0`.

| Nodes | Mode | Selection events | observed frequency sum | maximum absolute error |
|---:|---|---:|---:|---:|
| 8 | uniform | 20000 | 1.000000000000 | 0.001717 |
| 8 | blast | 20000 | 1.000000000000 | 0.001715 |
| 12 | uniform | 20000 | 1.000000000000 | 0.001556 |
| 12 | blast | 20000 | 1.000000000000 | 0.001565 |
| 16 | uniform | 20000 | 1.000000000000 | 0.001442 |
| 16 | blast | 20000 | 1.000000000000 | 0.001570 |

Malformed JSON and wrong-fingerprint tests record explicit errors and fall back to Uniform while CRUD continues. Disabling BLAST does not load weights, and the selector does not bypass Ambry health constraints when one logical node stops.

## Process resources

| Nodes | Mode | Total RSS MiB | Total open FDs | Max FDs per process |
|---:|---|---:|---:|---:|
| 8 | uniform | 2462.4 | 866 | 111 |
| 8 | blast | 2487.6 | 866 | 111 |
| 12 | uniform | 3703.7 | 1334 | 115 |
| 12 | blast | 3630.4 | 1334 | 115 |
| 16 | uniform | 4984.9 | 1820 | 113 |
| 16 | blast | 4888.6 | 1820 | 113 |

## Limitations and reproduction

Weights load only at startup; dynamic reload and multi-version layouts are out of scope. Selection counters are flushed on graceful Frontend shutdown. Shared-host scheduling, loopback, storage, and startup order prevent these throughput results from supporting production performance claims.

```bash
bash blast_runtime/scripts/run_all.sh --put-count 10000
```
