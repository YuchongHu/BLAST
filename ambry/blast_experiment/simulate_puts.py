#!/usr/bin/env python3
"""Object-level static PUT simulation for exported Ambry layouts.

For each selection scheme, all objects are sampled in one multinomial draw.
Loads count fixed-size replica writes, so they are also proportional to bytes.
"""

from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

try:
  import numpy as np
except ImportError as exc:
  raise SystemExit(
      "NumPy is required; install blast_experiment/requirements.txt in an isolated environment"
  ) from exc

from analyze_layouts import (
    Layout,
    blast_weights,
    bounded_blast_weights,
    count_histogram,
    load_layout,
    matrix_vector_product,
    metrics,
    residual_objective,
)


DEFAULT_OBJECT_SEEDS = (11, 29, 47, 83, 101)


@dataclass(frozen=True)
class Scheme:
  name: str
  weights: list[float]
  solver_iterations: int
  solver_objective_l2_sq: float
  lower_bound: float | None
  upper_bound: float | None


def parse_seed_list(value: str) -> tuple[int, ...]:
  seeds = tuple(int(item.strip()) for item in value.split(",") if item.strip())
  if not seeds:
    raise argparse.ArgumentTypeError("at least one object seed is required")
  if len(set(seeds)) != len(seeds):
    raise argparse.ArgumentTypeError("object seeds must be unique")
  return seeds


def parse_args() -> argparse.Namespace:
  experiment_dir = Path(__file__).resolve().parent
  parser = argparse.ArgumentParser(description="Run multinomial PUT simulations on static Ambry layouts.")
  parser.add_argument(
      "--layout-dir", type=Path, default=experiment_dir / "layouts", help="layout JSON directory"
  )
  parser.add_argument(
      "--output",
      type=Path,
      default=experiment_dir / "results" / "put_simulation_summary.csv",
      help="output CSV path",
  )
  parser.add_argument("--num-objects", type=int, default=1_000_000)
  parser.add_argument("--object-size-bytes", type=int, default=1_000)
  parser.add_argument(
      "--object-seeds",
      type=parse_seed_list,
      default=DEFAULT_OBJECT_SEEDS,
      help="comma-separated deterministic NumPy RNG seeds",
  )
  args = parser.parse_args()
  if args.num_objects <= 0:
    parser.error("--num-objects must be positive")
  if args.object_size_bytes <= 0:
    parser.error("--object-size-bytes must be positive")
  if len(args.object_seeds) < 5:
    parser.error("at least five object seeds are required")
  return args


def make_schemes(layout: Layout) -> list[Scheme]:
  partition_count = layout.partition_count
  resource_count = len(layout.disk_keys)
  target = layout.replication_factor / resource_count
  uniform_weights = [1.0 / partition_count] * partition_count
  uniform_loads = matrix_vector_product(layout.disk_matrix, uniform_weights)
  unbounded_weights, unbounded_iterations, unbounded_objective = blast_weights(
      layout.disk_memberships, resource_count, layout.replication_factor
  )
  bounded_weights, bounded_iterations, bounded_objective = bounded_blast_weights(
      layout.disk_memberships, resource_count, layout.replication_factor
  )
  lower_bound = 0.5 / partition_count
  upper_bound = 1.5 / partition_count
  if min(bounded_weights) < lower_bound - 1e-15 or max(bounded_weights) > upper_bound + 1e-15:
    raise ArithmeticError(f"{layout.path}: bounded BLAST result violates box constraints")

  schemes = [
      Scheme(
          name="Uniform",
          weights=uniform_weights,
          solver_iterations=0,
          solver_objective_l2_sq=residual_objective(uniform_loads, target),
          lower_bound=None,
          upper_bound=None,
      ),
      Scheme(
          name="BLAST-Unbounded",
          weights=unbounded_weights,
          solver_iterations=unbounded_iterations,
          solver_objective_l2_sq=unbounded_objective,
          lower_bound=0.0,
          upper_bound=1.0,
      ),
      Scheme(
          name="BLAST-Bounded",
          weights=bounded_weights,
          solver_iterations=bounded_iterations,
          solver_objective_l2_sq=bounded_objective,
          lower_bound=lower_bound,
          upper_bound=upper_bound,
      ),
  ]
  for scheme in schemes:
    if min(scheme.weights) < -1e-15 or abs(sum(scheme.weights) - 1.0) > 1e-12:
      raise ArithmeticError(f"{layout.path}: {scheme.name} weights violate probability constraints")
  return schemes


def prefixed_metrics(prefix: str, values: dict[str, float]) -> dict[str, float]:
  return {
      f"{prefix}_lambda_pct": values["lambda_pct"],
      f"{prefix}_cv": values["cv"],
      f"{prefix}_max_load": values["max_load"],
      f"{prefix}_mean_load": values["mean_load"],
      f"{prefix}_min_load": values["min_load"],
  }


def simulate_layout(
    layout: Layout, num_objects: int, object_size_bytes: int, object_seeds: Sequence[int]
) -> list[dict[str, object]]:
  schemes = make_schemes(layout)
  level_data = (
      ("disk", layout.disk_keys, layout.disk_matrix),
      ("node", layout.node_keys, layout.node_matrix),
  )
  numpy_matrices = {
      level: np.asarray(matrix, dtype=np.int64) for level, _, matrix in level_data
  }
  disk_replica_counts = [sum(row) for row in layout.disk_matrix]
  node_replica_counts = [sum(row) for row in layout.node_matrix]
  max_disk_allocated_bytes = max(disk_replica_counts) * layout.replica_capacity_bytes
  if max_disk_allocated_bytes > layout.disk_capacity_bytes:
    raise ValueError(f"{layout.path}: disk capacity exceeded")
  all_rows: list[dict[str, object]] = []

  for object_seed in object_seeds:
    seed_rows: list[dict[str, object]] = []
    for scheme in schemes:
      probabilities = np.asarray(scheme.weights, dtype=np.float64)
      probabilities /= probabilities.sum()
      relative_weight_factors = probabilities * layout.partition_count
      rng = np.random.default_rng(object_seed)
      partition_counts = rng.multinomial(num_objects, probabilities)
      if int(partition_counts.sum()) != num_objects:
        raise ArithmeticError("multinomial sample does not sum to the object count")
      max_partition_written_bytes = int(partition_counts.max()) * object_size_bytes
      if max_partition_written_bytes >= layout.replica_capacity_bytes:
        raise ValueError(f"{layout.path}: simulated writes would seal a partition")

      for resource_level, resource_keys, matrix in level_data:
        theoretical_loads = matrix_vector_product(matrix, probabilities)
        simulated_loads = numpy_matrices[resource_level] @ partition_counts
        if int(simulated_loads.sum()) != num_objects * layout.replication_factor:
          raise ArithmeticError(f"{layout.path}: simulated replica load sum is invalid")
        theoretical_metrics = metrics(theoretical_loads)
        simulated_metrics = metrics(simulated_loads)
        level_replica_counts = disk_replica_counts if resource_level == "disk" else node_replica_counts
        seed_rows.append(
            {
                "layout_file": layout.path.name,
                "experiment_family": layout.experiment_family,
                "partition_count": layout.partition_count,
                "layout_seed": layout.seed,
                "object_seed": object_seed,
                "num_objects": num_objects,
                "object_size_bytes": object_size_bytes,
                "max_partition_written_bytes": max_partition_written_bytes,
                "max_partition_write_capacity_utilization_pct": (
                    max_partition_written_bytes / layout.replica_capacity_bytes * 100.0
                ),
                "all_partitions_writable": True,
                "node_count": len(layout.node_keys),
                "disk_count": len(layout.disk_keys),
                "disks_per_node": layout.disks_per_node,
                "replication_factor": layout.replication_factor,
                "disk_capacity_bytes": layout.disk_capacity_bytes,
                "replica_capacity_bytes": layout.replica_capacity_bytes,
                "replicas_per_resource_min": min(level_replica_counts),
                "replicas_per_resource_mean": sum(level_replica_counts) / len(level_replica_counts),
                "replicas_per_resource_max": max(level_replica_counts),
                "replicas_per_resource_histogram": count_histogram(level_replica_counts),
                "max_disk_allocated_bytes": max_disk_allocated_bytes,
                "max_disk_capacity_utilization_pct": (
                    max_disk_allocated_bytes / layout.disk_capacity_bytes * 100.0
                ),
                "capacity_constraint_satisfied": True,
                "resource_level": resource_level,
                "resource_count": len(resource_keys),
                "method": scheme.name,
                **prefixed_metrics("theoretical", theoretical_metrics),
                **prefixed_metrics("simulated", simulated_metrics),
                "simulated_lambda_minus_theoretical_points": (
                    simulated_metrics["lambda_pct"] - theoretical_metrics["lambda_pct"]
                ),
                "simulated_lambda_abs_error_points": abs(
                    simulated_metrics["lambda_pct"] - theoretical_metrics["lambda_pct"]
                ),
                "weight_min": float(probabilities.min()),
                "weight_max": float(probabilities.max()),
                "weight_factor_min_vs_uniform": float(relative_weight_factors.min()),
                "weight_factor_max_vs_uniform": float(relative_weight_factors.max()),
                "weight_mean_abs_relative_deviation_from_uniform": float(
                    np.mean(np.abs(relative_weight_factors - 1.0))
                ),
                "weight_max_abs_relative_deviation_from_uniform": float(
                    np.max(np.abs(relative_weight_factors - 1.0))
                ),
                "simulated_lambda_reduction_vs_uniform_pct": "",
                "simulated_cv_reduction_vs_uniform_pct": "",
                "simulated_lambda_reduction_points": "",
                "theoretical_lambda_reduction_vs_uniform_pct": "",
                "solver_iterations": scheme.solver_iterations,
                "solver_objective_l2_sq": scheme.solver_objective_l2_sq,
                "weight_lower_bound": "" if scheme.lower_bound is None else scheme.lower_bound,
                "weight_upper_bound": "" if scheme.upper_bound is None else scheme.upper_bound,
                "rng": "numpy.random.default_rng(PCG64)",
            }
        )

    for resource_level in ("disk", "node"):
      level_rows = [row for row in seed_rows if row["resource_level"] == resource_level]
      uniform = next(row for row in level_rows if row["method"] == "Uniform")
      for row in level_rows:
        if row["method"] != "Uniform":
          row["simulated_lambda_reduction_vs_uniform_pct"] = (
              (uniform["simulated_lambda_pct"] - row["simulated_lambda_pct"])
              / uniform["simulated_lambda_pct"]
              * 100.0
          )
          row["simulated_cv_reduction_vs_uniform_pct"] = (
              (uniform["simulated_cv"] - row["simulated_cv"])
              / uniform["simulated_cv"]
              * 100.0
          )
          row["simulated_lambda_reduction_points"] = (
              uniform["simulated_lambda_pct"] - row["simulated_lambda_pct"]
          )
          row["theoretical_lambda_reduction_vs_uniform_pct"] = "" if (
              uniform["theoretical_lambda_pct"] <= 0
          ) else (
              (uniform["theoretical_lambda_pct"] - row["theoretical_lambda_pct"])
              / uniform["theoretical_lambda_pct"]
              * 100.0
          )
    all_rows.extend(seed_rows)
  return all_rows


def format_value(value: object) -> object:
  if isinstance(value, (float, np.floating)):
    return format(float(value), ".15g")
  if isinstance(value, np.integer):
    return int(value)
  return value


def write_csv(path: Path, rows: Iterable[dict[str, object]]) -> None:
  materialized = list(rows)
  if not materialized:
    raise ValueError("no simulation rows")
  path.parent.mkdir(parents=True, exist_ok=True)
  with path.open("w", encoding="utf-8", newline="") as stream:
    writer = csv.DictWriter(stream, fieldnames=list(materialized[0]))
    writer.writeheader()
    for row in materialized:
      writer.writerow({key: format_value(value) for key, value in row.items()})


def main() -> None:
  args = parse_args()
  layout_paths = sorted(args.layout_dir.rglob("p*_seed*.json"))
  if not layout_paths:
    raise SystemExit(f"no layout JSON files found under {args.layout_dir}")
  rows: list[dict[str, object]] = []
  configurations: set[tuple[str, int, int]] = set()
  for layout_path in layout_paths:
    layout = load_layout(layout_path)
    configuration = (layout.experiment_family, layout.partition_count, layout.seed)
    if configuration in configurations:
      raise ValueError(f"duplicate layout configuration {configuration}")
    configurations.add(configuration)
    rows.extend(simulate_layout(layout, args.num_objects, args.object_size_bytes, args.object_seeds))
  write_csv(args.output, rows)
  print(
      f"simulated {args.num_objects} objects for {len(configurations)} layouts, "
      f"{len(args.object_seeds)} object seeds, and 3 methods; wrote {len(rows)} rows to {args.output}"
  )


if __name__ == "__main__":
  main()
