# BLAST–Ambry Static Mapping-Layer Results

The independent 8/12/16-node scale experiment is documented in [`results/cluster_scale_sensitivity/CLUSTER_SCALE_RESULTS.md`](results/cluster_scale_sensitivity/CLUSTER_SCALE_RESULTS.md).

## Mapping-scale sensitivity: P=256/512/1024

This family uses 32 nodes, one disk per node, RF=3, and 1-GiB replicas. It studies mapping imbalance as the partition count changes; it is not a production capacity plan.

Across five layout seeds, Native/Uniform disk lambda decreases with partition count:

- P=256: 4.17%–8.33%, mean 5.83%.
- P=512: 2.08%–4.17%, mean 2.92%.
- P=1024: 1.04%–2.08%, mean 1.46%.

BLAST finds a numerically balanced solution on all 15 layouts: maximum target-load error is below `9.9934e-14` and maximum lambda below `1.0665e-10%`. Because each node has one disk, disk- and node-level matrices are identical in this family.

### Scope and reproducibility

- One datacenter, 32 nodes, one 1-TiB disk per node.
- RF=3, 1-GiB replica capacity.
- P=256, 512, and 1024.
- Layout seeds: 1, 7, 42, 2024, and 65537.
- Three replicas per partition on distinct nodes/disks.
- Offline mapping and multinomial sampling only; no Ambry blobs or live cluster.

The test generator uses `TestUtils.TestHardwareLayout`, `PartitionLayout.addNewPartition`, the production `StaticClusterManager` for validation, and public `PartitionId`/`ReplicaId` APIs for export. It implements a seeded, reproducible form of Ambry's two-choice placement rule.

```bash
BLAST_LAYOUT_OUTPUT_DIR="$PWD/blast_experiment/layouts" \
  ./gradlew :ambry-clustermap:test \
  --tests com.github.ambry.clustermap.BlastStaticLayoutGeneratorTest --no-daemon

python3 blast_experiment/analyze_layouts.py
uv run --with numpy==1.26.4 python blast_experiment/simulate_puts.py
```

### Optimization model

For disk-partition incidence matrix `A`:

```text
A[i,p] = 1 iff partition p has a replica on disk i
minimize ||A w - b||²
subject to sum(w) = 1 and w >= 0
b[i] = RF / D
```

Uniform uses `w[p]=1/P`. The deterministic LSQR solver starts from zero and converges to the minimum-norm least-squares solution, which is then projected onto the probability simplex. Bounded BLAST additionally enforces `0.5/P <= w[p] <= 1.5/P`; that box is inactive on every layout here, so the projection leaves the least-squares solution untouched.

Metrics are:

```text
load = A @ w
lambda = (max(load) / mean(load) - 1) * 100%
CV = population_std(load) / mean(load)
relative reduction = (Uniform - BLAST) / Uniform * 100%
```

### Mapping-scale aggregate results

| P | Uniform lambda mean (range) | Uniform CV mean (range) | Maximum BLAST lambda | BLAST weight range across seeds |
|---:|---:|---:|---:|---:|
| 256 | 5.8333% (4.1667%–8.3333%) | 0.034617 (0.027560–0.040344) | 1.0665e-10% | 0.00313099–0.00472885 |
| 512 | 2.9167% (2.0833%–4.1667%) | 0.017470 (0.014731–0.020172) | 1.0560e-10% | 0.00179033–0.00218811 |
| 1024 | 1.4583% (1.0417%–2.0833%) | 0.009872 (0.008637–0.012215) | 9.1416e-11% | 0.000930938–0.00106781 |

### One-million-object simulation

Each layout/method/object-seed combination samples:

```python
rng = numpy.random.default_rng(object_seed)
partition_counts = rng.multinomial(1_000_000, weights)
resource_loads = A @ partition_counts
```

Object seeds are 11, 29, 47, 83, and 101. Every object creates three replica writes, so each run has exactly 3,000,000 resource writes and mean load 93,750 over 32 resources.

| P | Method | Simulated lambda mean (range) | Simulated CV mean (range) | lambda reduction mean (range) |
|---:|---|---:|---:|---:|
| 256 | Uniform | 6.0687% (4.4544%–8.8256%) | 0.034763 (0.026152–0.040813) | — |
| 256 | BLAST | 0.6735% (0.4960%–1.0741%) | 0.003171 (0.002575–0.003788) | 88.20% (80.84%–93.10%) |
| 512 | Uniform | 3.2520% (2.1056%–4.6133%) | 0.017896 (0.014413–0.021382) | — |
| 512 | BLAST | 0.6848% (0.4544%–0.9003%) | 0.003121 (0.002185–0.003950) | 77.66% (64.41%–87.45%) |
| 1024 | Uniform | 1.7164% (1.3045%–2.5355%) | 0.010319 (0.008466–0.013521) | — |
| 1024 | BLAST | 0.6880% (0.4608%–1.0496%) | 0.003171 (0.002419–0.003894) | 58.30% (34.00%–78.50%) |

Across 75 disk-level samples, BLAST lambda averages 0.6821% versus 3.6790% for Uniform. Every layout/object-seed combination improves both lambda and CV. Bounded and Unbounded coincide because every unconstrained optimum already lies inside the bounds.

## Capacity-realistic family: P=95/96/97

This family uses eight nodes, four 1-TiB disks per node, RF=3, 100,000,000,000-byte replica capacity, five layout seeds, and one million 1,000-byte objects for each object seed. The generator follows Ambry's hierarchy: sample nodes by two-choice, select the disk with the most remaining capacity inside a node, and require replicas on three distinct nodes.

All 15 layouts satisfy capacity constraints. The maximum is ten replicas on a disk, corresponding to 1,000,000,000,000 allocated bytes and 90.95% of 1 TiB.

### Disk-level theory and simulation

| P | Method | Theoretical lambda mean (range) | Simulated lambda mean (range) | Simulated CV mean (range) |
|---:|---|---:|---:|---:|
| 95 | Uniform | 3.2982% (1.0526%–12.2807%) | 3.7863% (1.5616%–12.5504%) | 0.035085 (0.031972–0.043598) |
| 95 | BLAST | `<9.8e-11%` | 0.6738% (0.4384%–0.9824%) | 0.003328 (0.002164–0.004461) |
| 96 | Uniform | 11.1111% (all seeds) | 11.1411% (10.6667%–11.8261%) | 0.034144 (0.027322–0.048708) |
| 96 | BLAST | `<2.8e-10%` | 0.6903% (0.4565%–0.9739%) | 0.003290 (0.002125–0.004385) |
| 97 | Uniform | 9.9656% (all seeds) | 10.2394% (9.8229%–10.7051%) | 0.039382 (0.031079–0.051431) |
| 97 | BLAST | `<1.1e-10%` | 0.7000% (0.4533%–0.9771%) | 0.003267 (0.002240–0.004312) |

### Node-level theory and simulation

| P | Method | Theoretical lambda mean (range) | Simulated lambda mean (range) | Simulated CV mean (range) |
|---:|---|---:|---:|---:|
| 95 | Uniform | 1.6140% (1.0526%–3.8596%) | 1.7369% (1.1024%–3.8941%) | 0.018794 (0.013062–0.028566) |
| 95 | BLAST | `<4.1e-11%` | 0.2058% (0.0768%–0.3232%) | 0.001330 (0.000671–0.002301) |
| 96 | Uniform | 2.7778% (all seeds) | 2.7934% (2.4891%–2.9707%) | 0.017762 (0.012712–0.028585) |
| 96 | BLAST | `<1.7e-10%` | 0.2046% (0.0771%–0.3480%) | 0.001290 (0.000658–0.002003) |
| 97 | Uniform | 2.8179% (1.7182%–4.4674%) | 2.8682% (1.6568%–4.5341%) | 0.019547 (0.012546–0.031511) |
| 97 | BLAST | `<7.4e-11%` | 0.2012% (0.0848%–0.3419%) | 0.001311 (0.000695–0.002022) |

The multi-disk topology separates resource levels: Native disk lambda is substantially higher than node lambda, especially for P=96/97. Node totals are relatively balanced while integer placement within each node leaves larger device-level skew. BLAST weights simultaneously balance both levels in the theoretical model.

For P=96, Uniform weight is `1/96`. BLAST weights span 0.7067–1.2432 times Uniform, with a mean absolute relative deviation of approximately 5.45% across layouts. Every unconstrained weight remains within `[0.5/P, 1.5/P]`, so Bounded and Unbounded again coincide.

These offline results motivate a production selector but do not by themselves establish live-cluster throughput or tail-latency gains. Complete seed-level results remain in the CSV files.
