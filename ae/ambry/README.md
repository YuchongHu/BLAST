# Ambry evaluation

The Ambry port tests whether per-partition weights compensate for skewed disk membership. Use the first two sections to evaluate the current solver and Java mapping path on one Linux host. The [HTTP deployment protocol](http.md) covers the larger experiment archived in this repository.

**Scope of Figure 17, Exp. 12.** The September 16 manuscript lists fio for Ambry and describes ten runs in §6.1. The committed multi-host evidence is a single round per mode of Ambry HTTP POST/GET, with D20 collected separately. For 48 disks, the manuscript reports 1.1% imbalance and 470.4/402.3 write/read IOPS. The archive gives 1.731% and 441.141/372.883 for Full, or 2.797% and 438.394/372.215 for D20. The D20 p99 values of 1008.318/1954.107 ms agree at manuscript precision, which cannot establish that the measurements came from the same run. The matching fio driver, input configurations and ten original rounds are unresolved. Keep Figure 17 outside the reproduced results.

## 1. Quick check with Python only

Run from the repository root with Bash and Python 3.10 or 3.11. No service, network, Python package or administrator privilege is needed. The commands use new output paths. Running `ae/ambry/run.sh` alone creates and prints a temporary directory.

```bash
OUT=$(mktemp -d)
ae/ambry/run.sh "$OUT/quick"
python3 -B ae/ambry/archive.py "$OUT/archived-http.csv"
```

* **Static loads.** The first command exercises ten [solver tests](../../ambry/blast_experiment/test_analyze_layouts.py), independently checks all 100 D7 mapping keys, and computes expected replica loads on 30 shipped layouts with [analyze_layouts.py](../../ambry/blast_experiment/analyze_layouts.py). Expect 180 rows in `quick/summary.csv` covering nodes and disks for Uniform, BLAST-Unbounded and BLAST-Bounded. For these 30 layouts, the check requires both weighted disk imbalances to improve on uniform and stay within 10⁻⁹ percentage points of zero. This numerical allowance applies only to the static solver check. On the tested host, the uniform range was 1.0417–12.281% and both weighted ranges stayed below 4×10⁻¹²%. These are expectations over partition probabilities. A finite object sample has additional variance.
* **Historical summaries.** The second command validates all 12 scale/mode combinations from [six HTTP batches](../../ambry/blast-experiments/results/core-disk-domain). It recomputes disk imbalance and IOPS from aggregate measurements and copies p99 from the summaries. Per-request samples are absent. The CSV includes the source path and layout fingerprint. This command runs no storage workload.

## 2. Java checks and fresh layouts

Install a **JDK 11** with both `java` and `javac`. Set `JAVA_HOME` to the JDK and add its `bin` to `PATH`. Use the included Gradle 7.6.6 wrapper. The first build contacts the Gradle distribution service, Gradle Plugin Portal and Maven Central. Allow several GiB of free space for caches and build products. Use a writable, dedicated checkout. The wrapper reuses `GRADLE_USER_HOME` or `~/.gradle`, with `BLAST_GRADLE_USER_HOME` taking precedence. Keep the same cache across steps.

```bash
# Continue from the repository root.
cd ambry
S=./blast-experiments/scripts
"$S/test_critical.sh" --focused --max-workers=4
"$S/run_offline_simulation.sh" "$OUT/layouts" --max-workers=4
# Optional broader upstream Router coverage
"$S/test_critical.sh" --max-workers=4
```

The focused command runs the Murmur3, selector and static-layout tests (21 cases), then checks the logical PUT key lifecycle, slip PUT, and existing Blob ID routing for GET and DELETE (14 cases including parameterizations). Expect two layout tests with zero skips and `PASSED_FOCUSED_TESTS`. Omitting `--focused` runs all three targeted Router classes and reports `PASSED_CRITICAL_TESTS` on success. Some upstream parameter combinations have conditional skips. Neither command runs MySQL-backed Repair Requests. See `ambry-{clustermap,router}/build/test-results/test/` before another test task replaces those reports.

The second command forces fresh Java generation even with a warm cache. Check for 75 JSON layouts. The 30 mapping-scale and capacity layouts feed `$OUT/layouts/summary.csv`. The remaining 45 cluster-scale layouts feed the optional simulation below. The fixture uses literal hostnames in the **test configuration only**. No host file edits are needed.

### Independent D7 reference

The historical [D7 fixture](../../ambry/blast-experiments/fixtures/scale16-profile-a/d7_golden_vectors.json) belongs to the earlier SHA-256/mix64 selector. It predates the move to MurmurHash3 and LSQR. The [Python reference](../../ambry/blast-experiments/scripts/check_d7_vectors.py) uses the original keys, layout fingerprint and weights, implements MurmurHash3 x64_128 independently, checks reference digests, draws seven distinct candidates, and scores them by weighted rendezvous hashing. Java must match all 100 entries in the [current fixture](../../ambry/blast-experiments/fixtures/scale16-profile-a/d7_murmur3_vectors.json). The Java test fails if the fixture is absent. To inspect regenerated values without changing either fixture, run these commands from `ambry/`.

```bash
python3 -B "$S/check_d7_vectors.py" --emit | diff -u \
  blast-experiments/fixtures/scale16-profile-a/d7_murmur3_vectors.json -
```

### Optional cluster-scale simulation

Use Python 3.10 or 3.11 with `venv` support and NumPy 1.26.4. Continue in `ambry/`.

```bash
python3 -m venv "$OUT/venv"
"$OUT/venv/bin/python" -m pip install -r blast_experiment/requirements.txt
"$OUT/venv/bin/python" -B blast_experiment/cluster_scale_experiment.py \
  --layout-dir "$OUT/layouts/cluster_scale_sensitivity" --output-dir "$OUT/simulation"
```

This multinomial simulation uses 1,000,000 objects of 1,000 bytes per draw, five PUT seeds, three weighting schemes and two resource levels on 45 seeded layouts. Expect 270 theoretical and 1,350 simulated rows and successful built-in validation. It samples partition probabilities directly. It cannot establish Java mapping overhead, D7/D20 runtime performance, throughput or p99. The Java layout generator enforces distinct physical nodes for replicas. The archived multi-host profiles use a different disk fault domain.

## 3. Verification and troubleshooting

In an isolated source export on Ubuntu 22.04, Python 3.10.12 took about 4 seconds for the quick check. Temurin 11.0.31 with a partially populated Gradle cache took about one minute for fresh layout generation, 176 seconds for the focused checks (35 passed, no skips), and 94 seconds for a candidate JAR. Both fresh and bundled 30-layout summaries matched byte for byte under the current solver. The optional NumPy simulation validated all outputs. These observations are planning references and exclude provisioning and initial dependency downloads.

* If `--offline` reports missing dependencies such as `org.apache.commons:commons-math:2.2`, first run that task online. Add `--offline` to the test or layout commands after the wrapper and dependencies have been cached.
* A stale directory causes the output checks to fail. Choose a new directory and keep earlier results. Run the provided wrappers because standalone analysis scripts default to historical result paths.
* A D7 mismatch warrants checking the selected fixture, JDK, weights and fingerprint. Preserve the discrepancy. The [historical validation record](../../ambry/VALIDATION.md) predates the selector update.
* The [upstream commit and license](../../ambry/UPSTREAM.md), [NOTICE](../../ambry/NOTICE) and [Apache license](../../ambry/LICENSE) accompany the Ambry snapshot. The archived JAR and Gradle caches are excluded.
