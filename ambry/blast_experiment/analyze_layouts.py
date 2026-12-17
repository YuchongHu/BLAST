#!/usr/bin/env python3
"""Analyze deterministic Ambry static layouts with Uniform and BLAST weights.

This experiment operates only on expected load, ``A @ w``.  It does not create
objects, sample PUTs, or modify Ambry's runtime partition-selection path.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence


@dataclass(frozen=True)
class Layout:
  path: Path
  experiment_family: str
  seed: int
  partition_count: int
  replication_factor: int
  disks_per_node: int
  disk_capacity_bytes: int
  replica_capacity_bytes: int
  node_keys: list[str]
  disk_keys: list[str]
  node_matrix: list[bytearray]
  disk_matrix: list[bytearray]
  node_memberships: list[tuple[int, ...]]
  disk_memberships: list[tuple[int, ...]]


def parse_args() -> argparse.Namespace:
  experiment_dir = Path(__file__).resolve().parent
  parser = argparse.ArgumentParser(
      description="Compute expected Uniform and BLAST loads for exported Ambry layouts."
  )
  parser.add_argument(
      "--layout-dir",
      type=Path,
      default=experiment_dir / "layouts",
      help="directory containing exported layout JSON files",
  )
  parser.add_argument(
      "--output",
      type=Path,
      default=experiment_dir / "results" / "summary.csv",
      help="summary CSV path",
  )
  return parser.parse_args()


def load_layout(path: Path) -> Layout:
  with path.open("r", encoding="utf-8") as stream:
    data = json.load(stream)

  partitions = data["partitions"]
  partition_count = int(data["partition_count"])
  replication_factor = int(data["replication_factor"])
  if len(partitions) != partition_count:
    raise ValueError(f"{path}: expected {partition_count} partitions, found {len(partitions)}")

  node_keys = sorted({replica["node"] for partition in partitions for replica in partition["replicas"]})
  disk_keys = sorted(
      {
          f'{replica["node"]}::{replica["disk"]}'
          for partition in partitions
          for replica in partition["replicas"]
      }
  )
  if len(node_keys) != int(data["node_count"]):
    raise ValueError(f"{path}: exported node count does not match used nodes")
  if len(disk_keys) != int(data["disk_count"]):
    raise ValueError(f"{path}: exported disk count does not match used disks")

  node_index = {key: index for index, key in enumerate(node_keys)}
  disk_index = {key: index for index, key in enumerate(disk_keys)}
  # These are the requested 0/1 resource x partition matrices. bytearray keeps
  # their representation compact while preserving explicit matrix semantics.
  node_matrix = [bytearray(partition_count) for _ in node_keys]
  disk_matrix = [bytearray(partition_count) for _ in disk_keys]
  node_memberships: list[tuple[int, ...]] = []
  disk_memberships: list[tuple[int, ...]] = []
  partition_ids: set[str] = set()

  for partition_index, partition in enumerate(partitions):
    partition_id = str(partition["partition_id"])
    if partition_id in partition_ids:
      raise ValueError(f"{path}: duplicate partition id {partition_id}")
    partition_ids.add(partition_id)
    replicas = partition["replicas"]
    if len(replicas) != replication_factor:
      raise ValueError(f"{path}: partition {partition_id} has {len(replicas)} replicas")
    partition_node_indexes = tuple(node_index[replica["node"]] for replica in replicas)
    partition_disk_indexes = tuple(
        disk_index[f'{replica["node"]}::{replica["disk"]}'] for replica in replicas
    )
    if len(set(partition_node_indexes)) != replication_factor:
      raise ValueError(f"{path}: partition {partition_id} repeats a node")
    if len(set(partition_disk_indexes)) != replication_factor:
      raise ValueError(f"{path}: partition {partition_id} repeats a disk")
    node_memberships.append(partition_node_indexes)
    disk_memberships.append(partition_disk_indexes)
    for node in partition_node_indexes:
      node_matrix[node][partition_index] = 1
    for disk in partition_disk_indexes:
      disk_matrix[disk][partition_index] = 1

  return Layout(
      path=path,
      experiment_family=str(data.get("experiment_family", "mapping-scale-sensitivity")),
      seed=int(data["seed"]),
      partition_count=partition_count,
      replication_factor=replication_factor,
      disks_per_node=int(data["disks_per_node"]),
      disk_capacity_bytes=int(data["disk_capacity_bytes"]),
      replica_capacity_bytes=int(data["replica_capacity_bytes"]),
      node_keys=node_keys,
      disk_keys=disk_keys,
      node_matrix=node_matrix,
      disk_matrix=disk_matrix,
      node_memberships=node_memberships,
      disk_memberships=disk_memberships,
  )


def resource_loads(
    weights: Sequence[float], memberships: Sequence[Sequence[int]], resource_count: int
) -> list[float]:
  loads = [0.0] * resource_count
  for partition_index, resources in enumerate(memberships):
    weight = weights[partition_index]
    for resource in resources:
      loads[resource] += weight
  return loads


def partition_sums(
    resource_values: Sequence[float], memberships: Sequence[Sequence[int]]
) -> list[float]:
  """Return A.T @ u, the per-partition sum over the resources it lives on."""
  return [sum(resource_values[resource] for resource in resources) for resources in memberships]


def matrix_vector_product(matrix: Sequence[Sequence[int]], weights: Sequence[float]) -> list[float]:
  """Return A @ w from the explicit 0/1 matrix representation."""
  return [
      sum(weights[partition_index] for partition_index, present in enumerate(row) if present)
      for row in matrix
  ]


def project_to_simplex(values: Sequence[float]) -> list[float]:
  """Euclidean projection onto {w: sum(w)=1, w>=0}."""
  ordered = sorted(values, reverse=True)
  cumulative = 0.0
  rho = 0
  theta = 0.0
  for rank, value in enumerate(ordered, start=1):
    cumulative += value
    candidate_theta = (cumulative - 1.0) / rank
    if value > candidate_theta:
      rho = rank
      theta = candidate_theta
  if rho == 0:
    raise ArithmeticError("simplex projection failed")
  projected = [max(value - theta, 0.0) for value in values]
  total = sum(projected)
  return [value / total for value in projected]


def project_to_bounded_simplex(
    values: Sequence[float], lower_bound: float, upper_bound: float
) -> list[float]:
  """Euclidean projection onto {w: sum(w)=1, lower_bound<=w<=upper_bound}."""
  count = len(values)
  if count == 0 or lower_bound < 0 or lower_bound > upper_bound:
    raise ValueError("invalid bounded-simplex arguments")
  if count * lower_bound > 1.0 + 1e-15 or count * upper_bound < 1.0 - 1e-15:
    raise ValueError("bounded simplex is infeasible")

  # For a fixed Lagrange multiplier theta, the projection is
  # clip(value - theta, lower_bound, upper_bound). The sum is monotone in theta.
  low_theta = min(value - upper_bound for value in values)
  high_theta = max(value - lower_bound for value in values)
  for _ in range(100):
    theta = (low_theta + high_theta) / 2.0
    projected_sum = sum(min(max(value - theta, lower_bound), upper_bound) for value in values)
    if projected_sum > 1.0:
      low_theta = theta
    else:
      high_theta = theta
  theta = (low_theta + high_theta) / 2.0
  projected = [min(max(value - theta, lower_bound), upper_bound) for value in values]

  # Correct the last few floating-point ulps without moving any element outside
  # the box. This makes the probabilities safe for strict multinomial APIs.
  residual = 1.0 - sum(projected)
  if residual > 0:
    for index, value in enumerate(projected):
      adjustment = min(residual, upper_bound - value)
      projected[index] += adjustment
      residual -= adjustment
      if residual <= 1e-16:
        break
  elif residual < 0:
    for index, value in enumerate(projected):
      adjustment = min(-residual, value - lower_bound)
      projected[index] -= adjustment
      residual += adjustment
      if residual >= -1e-16:
        break
  if abs(sum(projected) - 1.0) > 1e-12:
    raise ArithmeticError("bounded-simplex projection failed")
  return projected


def residual_objective(loads: Sequence[float], target: float) -> float:
  return sum((load - target) ** 2 for load in loads)


def blast_weights(
    memberships: Sequence[Sequence[int]],
    resource_count: int,
    replication_factor: int,
    lower_bound: float = 0.0,
    upper_bound: float | None = None,
    damp: float = 1e-6,
) -> tuple[list[float], int, float]:
  """Solve min ||A w - b||^2 + damp^2 ||w||^2 on a possibly bounded simplex.

  Solved by LSQR (Paige & Saunders, ACM TOMS 8(1), 1982), the same method the
  Ceph prototype uses. LSQR only ever needs the products A @ v and A.T @ u,
  each a walk over the membership lists, so nothing of size |resources| x
  |partitions| is ever built and the working set is a few length-P vectors.

  Because the partition count far exceeds the resource count, A w = b is badly
  underdetermined and has exact solutions; started from zero, LSQR converges to
  the minimum-norm one, which is the flattest weighting that balances the
  cluster. Its feasibility is then enforced by projection - a no-op whenever
  the weights already lie in the box, which is the case for every layout here.
  """
  partition_count = len(memberships)
  if partition_count == 0 or resource_count <= 0:
    raise ValueError("layout has no partitions or no resources")

  target = replication_factor / resource_count
  # A is binary, so its Frobenius norm is exactly sqrt(nnz). LSQR normally has
  # to estimate this; here it is free, and the stopping rule measures
  # least-squares optimality against it.
  nonzero_count = sum(len(resources) for resources in memberships)
  if nonzero_count == 0:
    raise ValueError("layout has no replicas")
  matrix_norm = math.sqrt(nonzero_count)
  tolerance = 1e-14

  # Golub-Kahan bidiagonalization, step 0.
  weights = [0.0] * partition_count
  resource_vector = [target] * resource_count
  target_norm = math.sqrt(sum(value * value for value in resource_vector))
  if target_norm == 0.0:
    raise ValueError("target load is zero")
  resource_vector = [value / target_norm for value in resource_vector]
  partition_vector = partition_sums(resource_vector, memberships)
  alpha = math.sqrt(sum(value * value for value in partition_vector))
  if alpha == 0.0:
    raise ValueError("A.T @ b is zero")
  partition_vector = [value / alpha for value in partition_vector]
  search_direction = list(partition_vector)

  phi_bar = target_norm
  rho_bar = alpha
  beta = 0.0
  cosine = 1.0
  # The reachable rank is bounded by the resource count; the cap only guards
  # against stagnation, since the stopping rule fires long before it.
  iteration_limit = 4 * resource_count + 50
  iteration = 0

  for iteration in range(1, iteration_limit + 1):
    loads = resource_loads(partition_vector, memberships, resource_count)
    resource_vector = [
        loads[index] - alpha * resource_vector[index] for index in range(resource_count)
    ]
    beta = math.sqrt(sum(value * value for value in resource_vector))
    if beta > 0.0:
      resource_vector = [value / beta for value in resource_vector]
      sums = partition_sums(resource_vector, memberships)
      partition_vector = [
          sums[index] - beta * partition_vector[index] for index in range(partition_count)
      ]
      alpha = math.sqrt(sum(value * value for value in partition_vector))
      if alpha > 0.0:
        partition_vector = [value / alpha for value in partition_vector]

    # Fold the damping term in with an extra plane rotation.
    damped_rho = math.hypot(rho_bar, damp)
    phi_bar *= (rho_bar / damped_rho) if damped_rho else 1.0
    rho_bar = damped_rho

    # Plane rotation eliminating the subdiagonal entry beta.
    rho = math.hypot(rho_bar, beta)
    cosine = rho_bar / rho
    sine = beta / rho
    theta = sine * alpha
    rho_bar = -cosine * alpha
    phi = cosine * phi_bar
    phi_bar = sine * phi_bar

    step = phi / rho
    decay = theta / rho
    for index in range(partition_count):
      weights[index] += step * search_direction[index]
      search_direction[index] = partition_vector[index] - decay * search_direction[index]

    # |phi_bar| estimates ||A w - b||, and |phi_bar| * alpha * |cosine|
    # estimates ||A.T @ r||. phi_bar carries a sign, which the damping rotation
    # flips whenever rho_bar is negative, so take the magnitude.
    residual_norm = abs(phi_bar)
    gradient_norm = residual_norm * alpha * abs(cosine)
    if (
        residual_norm <= tolerance * target_norm
        or gradient_norm <= tolerance * matrix_norm * residual_norm
        or beta == 0.0
    ):
      break

  if lower_bound == 0.0 and upper_bound is None:
    weights = project_to_simplex(weights)
  else:
    weights = project_to_bounded_simplex(
        weights, lower_bound, 1.0 if upper_bound is None else upper_bound
    )

  loads = resource_loads(weights, memberships, resource_count)
  return weights, iteration, residual_objective(loads, target)


def bounded_blast_weights(
    memberships: Sequence[Sequence[int]],
    resource_count: int,
    replication_factor: int,
    lower_factor: float = 0.5,
    upper_factor: float = 1.5,
) -> tuple[list[float], int, float]:
  """Solve BLAST with lower_factor/P <= w[p] <= upper_factor/P."""
  partition_count = len(memberships)
  return blast_weights(
      memberships,
      resource_count,
      replication_factor,
      lower_bound=lower_factor / partition_count,
      upper_bound=upper_factor / partition_count,
  )


def metrics(loads: Sequence[float]) -> dict[str, float]:
  mean_load = sum(loads) / len(loads)
  variance = sum((load - mean_load) ** 2 for load in loads) / len(loads)
  return {
      "lambda_pct": (max(loads) / mean_load - 1.0) * 100.0,
      "cv": math.sqrt(variance) / mean_load,
      "max_load": max(loads),
      "mean_load": mean_load,
      "min_load": min(loads),
  }


def format_value(value: object) -> object:
  if isinstance(value, float):
    return format(value, ".15g")
  return value


def count_histogram(values: Sequence[int]) -> str:
  return ";".join(f"{value}:{values.count(value)}" for value in sorted(set(values)))


def analyze(layout: Layout) -> list[dict[str, object]]:
  uniform_weights = [1.0 / layout.partition_count] * layout.partition_count
  blast_disk_weights, iterations, objective = blast_weights(
      layout.disk_memberships, len(layout.disk_keys), layout.replication_factor
  )
  bounded_weights, bounded_iterations, bounded_objective = bounded_blast_weights(
      layout.disk_memberships, len(layout.disk_keys), layout.replication_factor
  )
  if min(blast_disk_weights) < 0 or abs(sum(blast_disk_weights) - 1.0) > 1e-12:
    raise ArithmeticError(f"{layout.path}: BLAST result violates simplex constraints")
  lower_bound = 0.5 / layout.partition_count
  upper_bound = 1.5 / layout.partition_count
  if min(bounded_weights) < lower_bound - 1e-15 or max(bounded_weights) > upper_bound + 1e-15:
    raise ArithmeticError(f"{layout.path}: bounded BLAST result violates box constraints")
  disk_replica_counts = [sum(row) for row in layout.disk_matrix]
  node_replica_counts = [sum(row) for row in layout.node_matrix]
  max_disk_allocated_bytes = max(disk_replica_counts) * layout.replica_capacity_bytes
  capacity_satisfied = max_disk_allocated_bytes <= layout.disk_capacity_bytes
  if not capacity_satisfied:
    raise ValueError(f"{layout.path}: disk capacity exceeded")
  rows: list[dict[str, object]] = []
  for resource_level, resource_keys, matrix, memberships in (
      ("disk", layout.disk_keys, layout.disk_matrix, layout.disk_memberships),
      ("node", layout.node_keys, layout.node_matrix, layout.node_memberships),
  ):
    # Assert the explicit A matrix and sparse membership representation agree.
    if any(sum(matrix[row]) == 0 for row in range(len(resource_keys))):
      raise ValueError(f"{layout.path}: {resource_level} with no replicas")
    if any(
        sum(matrix[resource][partition] for resource in range(len(resource_keys)))
        != layout.replication_factor
        for partition in range(layout.partition_count)
    ):
      raise ValueError(f"{layout.path}: invalid {resource_level} matrix column")
    method_data = (
        ("Uniform", uniform_weights, 0, None),
        ("BLAST-Unbounded", blast_disk_weights, iterations, objective),
        ("BLAST-Bounded", bounded_weights, bounded_iterations, bounded_objective),
    )
    method_loads = {
        method: matrix_vector_product(matrix, weights) for method, weights, _, _ in method_data
    }
    sparse_blast_loads = resource_loads(blast_disk_weights, memberships, len(resource_keys))
    if max(
        abs(left - right)
        for left, right in zip(method_loads["BLAST-Unbounded"], sparse_blast_loads)
    ) > 1e-15:
      raise ArithmeticError(f"{layout.path}: explicit and sparse A @ w disagree")
    method_metrics = {method: metrics(loads) for method, loads in method_loads.items()}
    uniform_metrics = method_metrics["Uniform"]
    level_replica_counts = disk_replica_counts if resource_level == "disk" else node_replica_counts
    common = {
        "layout_file": layout.path.name,
        "experiment_family": layout.experiment_family,
        "partition_count": layout.partition_count,
        "seed": layout.seed,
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
        "max_disk_capacity_utilization_pct": max_disk_allocated_bytes / layout.disk_capacity_bytes * 100.0,
        "capacity_constraint_satisfied": capacity_satisfied,
        "resource_level": resource_level,
        "resource_count": len(resource_keys),
    }
    for method, weights, method_iterations, method_objective in method_data:
      loads = method_loads[method]
      current_metrics = method_metrics[method]
      is_uniform = method == "Uniform"
      relative_weight_factors = [layout.partition_count * weight for weight in weights]
      rows.append(
          {
              **common,
              "method": method,
              **current_metrics,
              "lambda_reduction_pct": "" if is_uniform or uniform_metrics["lambda_pct"] <= 0 else (
                  (uniform_metrics["lambda_pct"] - current_metrics["lambda_pct"])
                  / uniform_metrics["lambda_pct"]
                  * 100.0
              ),
              "cv_reduction_pct": "" if is_uniform or uniform_metrics["cv"] <= 0 else (
                  (uniform_metrics["cv"] - current_metrics["cv"]) / uniform_metrics["cv"] * 100.0
              ),
              "lambda_reduction_points": "" if is_uniform else (
                  uniform_metrics["lambda_pct"] - current_metrics["lambda_pct"]
              ),
              "weight_min": min(weights),
              "weight_max": max(weights),
              "weight_factor_min_vs_uniform": min(relative_weight_factors),
              "weight_factor_max_vs_uniform": max(relative_weight_factors),
              "weight_mean_abs_relative_deviation_from_uniform": sum(
                  abs(factor - 1.0) for factor in relative_weight_factors
              ) / layout.partition_count,
              "weight_max_abs_relative_deviation_from_uniform": max(
                  abs(factor - 1.0) for factor in relative_weight_factors
              ),
              "objective_l2_sq": residual_objective(
                  loads, layout.replication_factor / len(resource_keys)
              ) if resource_level != "disk" or method_objective is None else method_objective,
              "solver_iterations": method_iterations,
              "max_target_abs_error": max(
                  abs(load - layout.replication_factor / len(resource_keys)) for load in loads
              ),
              "weight_lower_bound": lower_bound if method == "BLAST-Bounded" else "",
              "weight_upper_bound": upper_bound if method == "BLAST-Bounded" else "",
          }
      )
  return rows


def write_csv(path: Path, rows: Iterable[dict[str, object]]) -> None:
  materialized = list(rows)
  if not materialized:
    raise ValueError("no result rows")
  path.parent.mkdir(parents=True, exist_ok=True)
  fieldnames = list(materialized[0])
  with path.open("w", encoding="utf-8", newline="") as stream:
    writer = csv.DictWriter(stream, fieldnames=fieldnames)
    writer.writeheader()
    for row in materialized:
      writer.writerow({key: format_value(value) for key, value in row.items()})


def main() -> None:
  args = parse_args()
  layout_paths = sorted(args.layout_dir.rglob("p*_seed*.json"))
  if not layout_paths:
    raise SystemExit(f"no layout JSON files found under {args.layout_dir}")
  result_rows: list[dict[str, object]] = []
  configurations: set[tuple[str, int, int]] = set()
  for layout_path in layout_paths:
    layout = load_layout(layout_path)
    configuration = (layout.experiment_family, layout.partition_count, layout.seed)
    if configuration in configurations:
      raise ValueError(f"duplicate configuration {configuration}")
    configurations.add(configuration)
    result_rows.extend(analyze(layout))
  write_csv(args.output, result_rows)
  print(f"analyzed {len(configurations)} layouts; wrote {len(result_rows)} rows to {args.output}")


if __name__ == "__main__":
  main()
