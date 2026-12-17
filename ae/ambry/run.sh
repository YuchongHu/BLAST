#!/usr/bin/env bash
# Analyze the archived static layouts with the current solver. No Gradle or network.
set -euo pipefail
repo="$(cd "$(dirname "$0")/../../ambry" && pwd)"
if (( $# > 1 )); then echo "usage: $0 [NEW_OUTPUT_DIR]" >&2; exit 2; fi
if (( $# )); then
  mkdir -- "$1"
  output="$(cd "$1" && pwd)"
else
  output="$(mktemp -d "${TMPDIR:-/tmp}/blast-ambry.XXXXXX")"
fi
echo "Output directory: $output"
cd "$repo"
python3 -B -m unittest discover -s blast_experiment
python3 -B blast-experiments/scripts/check_d7_vectors.py
python3 -B blast_experiment/analyze_layouts.py \
  --layout-dir blast_experiment/layouts --output "$output/summary.csv"
python3 -B - "$output/summary.csv" <<'PY'
import csv
import math
import sys
from collections import defaultdict

with open(sys.argv[1], newline="") as stream:
    rows = list(csv.DictReader(stream))
layouts = defaultdict(dict)
for row in rows:
    if row["resource_level"] == "disk":
        key = row["experiment_family"], row["partition_count"], row["seed"]
        layouts[key][row["method"]] = float(row["lambda_pct"])
if len(rows) != 180 or len(layouts) != 30:
    raise SystemExit("Expected 30 layouts, two resource levels and three methods")
for key, methods in layouts.items():
    uniform = methods["Uniform"]
    if not (math.isfinite(uniform) and uniform > 0):
        raise SystemExit(f"Unexpected uniform disk imbalance for {key}: {uniform}")
    for scheme in ("BLAST-Unbounded", "BLAST-Bounded"):
        value = methods[scheme]
        if not (0 <= value <= 1e-9 and value < uniform):
            raise SystemExit(f"Unexpected disk imbalance for {key}: {methods}")
for scheme in ("Uniform", "BLAST-Unbounded", "BLAST-Bounded"):
    values = [m[scheme] for m in layouts.values()]
    print(f"{scheme}: expected disk imbalance range {min(values):.5g}% to {max(values):.5g}%")
print("PASS: static expected loads only. No Ambry I/O.")
PY
