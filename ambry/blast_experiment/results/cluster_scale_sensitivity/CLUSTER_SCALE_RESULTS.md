# Ambry Cluster-Scale Sensitivity Experiment

## Configuration

The experiment compares 8, 12, and 16 nodes with four equal-capacity disks per node and RF=3. Center partition counts are P=96, P=144, and P=192, giving a mean of nine replicas per disk. Each scale also tests P±1 to expose integer-placement effects.

Each configuration uses layout seeds `[1, 7, 42, 2024, 65537]`. Every layout uses PUT seeds `[11, 29, 47, 83, 101]` to sample 1,000,000 fixed 1,000-byte objects. Confidence intervals use `mean ± 1.96 × sample_std / sqrt(n)`; n=5 for theory and n=25 for PUT sampling.

Methods are `Ambry-Uniform`, `BLAST-Unbounded`, and `BLAST-Bounded`. Bounded weights are restricted to 0.5–1.5 times Uniform. All methods use identical layouts.

## Center configurations: theoretical load

| nodes / P | Method | disk λ (%) | disk CV | node λ (%) | node CV | disk λ reduction (%) |
|---:|---|---:|---:|---:|---:|---:|
| 8 / 96 | Ambry-Uniform | 11.1111 | 0.034146 | 2.7778 | 0.017817 | — |
| 8 / 96 | BLAST-Bounded | 0.0000 | 0.000000 | 0.0000 | 0.000000 | 100.0000 |
| 8 / 96 | BLAST-Unbounded | 0.0000 | 0.000000 | 0.0000 | 0.000000 | 100.0000 |
| 12 / 144 | Ambry-Uniform | 11.1111 | 0.034295 | 2.7778 | 0.017683 | — |
| 12 / 144 | BLAST-Bounded | 0.0000 | 0.000000 | 0.0000 | 0.000000 | 100.0000 |
| 12 / 144 | BLAST-Unbounded | 0.0000 | 0.000000 | 0.0000 | 0.000000 | 100.0000 |
| 16 / 192 | Ambry-Uniform | 11.1111 | 0.040710 | 2.7778 | 0.022116 | — |
| 16 / 192 | BLAST-Bounded | 0.0000 | 0.000000 | 0.0000 | 0.000000 | 100.0000 |
| 16 / 192 | BLAST-Unbounded | 0.0000 | 0.000000 | 0.0000 | 0.000000 | 100.0000 |

## Center configurations: one-million-PUT sampling

| nodes / P | Method | disk λ (%) | disk CV | node λ (%) | node CV | disk λ reduction (%) |
|---:|---|---:|---:|---:|---:|---:|
| 8 / 96 | Ambry-Uniform | 11.1411 | 0.034144 | 2.7934 | 0.017762 | — |
| 8 / 96 | BLAST-Bounded | 0.6903 | 0.003290 | 0.2046 | 0.001290 | 93.7904 |
| 8 / 96 | BLAST-Unbounded | 0.6903 | 0.003290 | 0.2046 | 0.001290 | 93.7904 |
| 12 / 144 | Ambry-Uniform | 11.3400 | 0.034618 | 2.9113 | 0.017886 | — |
| 12 / 144 | BLAST-Bounded | 0.8385 | 0.003901 | 0.3081 | 0.001758 | 92.6008 |
| 12 / 144 | BLAST-Unbounded | 0.8385 | 0.003901 | 0.3081 | 0.001758 | 92.6008 |
| 16 / 192 | Ambry-Uniform | 11.6373 | 0.040842 | 2.9883 | 0.022172 | — |
| 16 / 192 | BLAST-Bounded | 1.0637 | 0.004476 | 0.3740 | 0.001980 | 90.8957 |
| 16 / 192 | BLAST-Unbounded | 1.0637 | 0.004476 | 0.3740 | 0.001980 | 90.8957 |

## P±1 sensitivity

| Nodes | P | replicas/disk | Uniform disk λ (%) | Bounded disk λ (%) | Unbounded disk λ (%) | Bounded reduction (%) |
|---:|---:|---:|---:|---:|---:|---:|
| 8 | 95 | 8.90625 | 3.2982 | 0.0000 | 0.0000 | 100.0000 |
| 8 | 96 | 9.00000 | 11.1111 | 0.0000 | 0.0000 | 100.0000 |
| 8 | 97 | 9.09375 | 9.9656 | 0.0000 | 0.0000 | 100.0000 |
| 12 | 143 | 8.93750 | 11.8881 | 0.0000 | 0.0000 | 100.0000 |
| 12 | 144 | 9.00000 | 11.1111 | 0.0000 | 0.0000 | 100.0000 |
| 12 | 145 | 9.06250 | 10.3448 | 0.0000 | 0.0000 | 100.0000 |
| 16 | 191 | 8.95312 | 11.6928 | 0.0000 | 0.0000 | 100.0000 |
| 16 | 192 | 9.00000 | 11.1111 | 0.0000 | 0.0000 | 100.0000 |
| 16 | 193 | 9.04688 | 10.5354 | 0.0000 | 0.0000 | 100.0000 |

Divisibility means an integer-balanced placement exists; it does not guarantee that the seeded two-choice allocator finds it. P±1 configurations cannot divide replicas evenly, and seeds introduce additional discrete distributions. All seed-level data remain in the CSV files.

For center configurations, theoretical Uniform disk λ stays at 11.1111% across scales, while BLAST reaches numerical zero. Sampled Bounded disk λ is 0.6903%, 0.8385%, and 1.0637%; increasing residuals reflect finite-sample extreme-value effects over more resources.

## Theory versus simulation

- Ambry-Uniform: mean absolute disk-λ error 0.4178 percentage points; maximum 1.8401.
- BLAST-Bounded: mean 0.8802; maximum 1.8475.
- BLAST-Unbounded: mean 0.8802; maximum 1.8475.

Every run verifies `object_count × object_size × RF`. When theoretical BLAST λ is near zero, residual sampled λ is primarily finite random noise.

## Weight cost

| Method | max weight / Uniform | min weight / Uniform | minimum effective P/P | near-zero weights |
|---|---:|---:|---:|---:|
| Ambry-Uniform | 1.0000 | 1.0000 | 1.0000 | 0 |
| BLAST-Bounded | 1.4358 | 0.6562 | 0.9901 | 0 |
| BLAST-Unbounded | 1.4358 | 0.6562 | 0.9901 | 0 |

All 45 Unbounded solutions fall naturally within the 0.5–1.5× bounds, so Bounded and Unbounded coincide in this dataset. This is an observed property, not an implementation equivalence. No partition weight falls below `1e-12`.

## Scope and reproduction

This static experiment establishes load-balancing potential for fixed, fully writable layouts and fixed-size objects. It does not establish real throughput, latency, capacity, dynamic-layout, exclusion/fallback, or queueing behavior.

```bash
bash blast_experiment/run_cluster_scale_experiment.sh
```
