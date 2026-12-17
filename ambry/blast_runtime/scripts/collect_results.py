#!/usr/bin/env python3
"""Combine selection counts, layout mapping, filesystem deltas, and load summary."""

from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
from pathlib import Path


def metrics(values: list[float]) -> dict[str, float | None]:
  if not values:
    return {}
  mean = statistics.fmean(values)
  std = statistics.pstdev(values)
  ordered = sorted(values)
  position = (len(ordered) - 1) * 0.95
  lower = math.floor(position)
  upper = math.ceil(position)
  p95 = ordered[lower] if lower == upper else (
      ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)
  )
  return {
      "lambda_percent": (max(values) / mean - 1) * 100 if mean else None,
      "cv": std / mean if mean else None,
      "max_min_ratio": max(values) / min(values) if min(values) else None,
      "p95_mean_ratio": p95 / mean if mean else None,
      "min": min(values),
      "max": max(values),
      "mean": mean,
      "std": std,
  }


def read_selection(path: Path) -> tuple[dict[str, int], dict[str, int]]:
  counts: dict[str, int] = {}
  counters: dict[str, int] = {}
  with path.open(encoding="utf-8") as stream:
    header = next(stream)
    for line in stream:
      if line.startswith("#"):
        parts = line.strip().split(",")
        if len(parts) == 2:
          counters[parts[0][1:]] = int(parts[1])
        continue
      parts = line.rstrip("\n").split(",", 5)
      counts[parts[0]] = int(parts[2])
  return counts, counters


def read_store_delta(before_path: Path, after_path: Path) -> dict[str, dict[str, int]]:
  def keyed(path: Path) -> dict[str, dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as stream:
      return {row["path"]: row for row in csv.DictReader(stream)}

  before = keyed(before_path)
  after = keyed(after_path)
  result = {}
  for path, row in after.items():
    result[path] = {}
    for key, value in row.items():
      if key.endswith("_bytes") or key.endswith("_count"):
        result[path][key + "_delta"] = int(value) - int(before[path][key])
  return result


def main() -> None:
  parser = argparse.ArgumentParser()
  parser.add_argument("--cluster-dir", type=Path, required=True)
  parser.add_argument("--mode", required=True, choices=("uniform", "blast"))
  args = parser.parse_args()
  cluster = args.cluster_dir.resolve()
  mode_result = cluster / "results" / args.mode
  load_dir = mode_result / "load"
  mapping = json.loads((cluster / "config" / "runtime_mapping.json").read_text())
  manifest = json.loads((cluster / "config" / "manifest.json").read_text())
  load_summary = json.loads((load_dir / "load_summary.json").read_text())
  selection_path = mode_result / "partition_selection.csv"
  counts, counters = read_selection(selection_path)
  store_delta = read_store_delta(load_dir / "store_before.csv", load_dir / "store_after.csv")

  disk_paths = sorted(
      {
          replica["mountPath"]
          for partition in mapping["partitions"]
          for replica in partition["replicas"]
      }
  )
  disk_payload = {path: 0 for path in disk_paths}
  node_selection_payload: dict[str, int] = {}
  selection_rows = []
  weights_data = json.loads((cluster / "config" / "weights.json").read_text())
  total_selections = sum(counts.values())
  for partition in mapping["partitions"]:
    partition_id = str(partition["partition_id"])
    count = counts.get(partition_id, 0)
    target = (
        1.0 / manifest["partitionCount"]
        if args.mode == "uniform"
        else float(weights_data["weights"][partition_id])
    )
    observed = count / total_selections if total_selections else 0
    selection_rows.append(
        {
            "partition_id": partition_id,
            "target_weight": target,
            "observed_count": count,
            "observed_frequency": observed,
            "absolute_error": abs(observed - target),
            "relative_error": abs(observed - target) / target if target else "",
        }
    )
    for replica in partition["replicas"]:
      payload = count * load_summary["object_size_bytes"]
      disk_payload[replica["mountPath"]] += payload
      node = Path(replica["mountPath"]).parent.name
      node_selection_payload[node] = node_selection_payload.get(node, 0) + payload

  disk_rows = []
  for disk_path in disk_paths:
    path = Path(disk_path)
    delta = store_delta.get(disk_path, {})
    disk_rows.append(
        {
            "node": path.parent.name,
            "disk": path.name,
            "path": disk_path,
            # Selection-implied payload is useful for diagnosing selector behavior,
            # but the actual Ambry _log growth is the primary balance metric.
            "selection_implied_payload_bytes": disk_payload[disk_path],
            "logical_blob_data_bytes": delta.get("blob_log_apparent_bytes_delta", 0),
            "logical_total_directory_bytes": delta.get("total_apparent_bytes_delta", 0),
            **delta,
        }
    )
  node_rows = []
  for node in sorted(node_selection_payload):
    node_disks = [row for row in disk_rows if row["node"] == node]
    node_rows.append(
        {
            "node": node,
            "selection_implied_payload_bytes": node_selection_payload[node],
            "logical_blob_data_bytes": sum(int(row["logical_blob_data_bytes"]) for row in node_disks),
            "logical_total_directory_bytes": sum(
                int(row["logical_total_directory_bytes"]) for row in node_disks
            ),
        }
    )
  disk_metrics = metrics([float(row["logical_blob_data_bytes"]) for row in disk_rows])
  node_metrics = metrics([float(row["logical_blob_data_bytes"]) for row in node_rows])

  def write_csv(path: Path, rows: list[dict[str, object]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as stream:
      writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
      writer.writeheader()
      writer.writerows(rows)

  write_csv(mode_result / "disk_bytes.csv", disk_rows)
  write_csv(mode_result / "node_bytes.csv", node_rows)
  write_csv(mode_result / "partition_selection_enriched.csv", selection_rows)
  summary = {
      "node_count": manifest["nodeCount"],
      "logical_disk_count": manifest["logicalDiskCount"],
      "partition_count": manifest["partitionCount"],
      "replication_factor": manifest["replicationFactor"],
      "mode": args.mode,
      "layout_seed": manifest["layoutSeed"],
      **load_summary,
      "disk_lambda_percent": disk_metrics["lambda_percent"],
      "disk_cv": disk_metrics["cv"],
      "disk_max_min_ratio": disk_metrics["max_min_ratio"],
      "disk_p95_mean_ratio": disk_metrics["p95_mean_ratio"],
      "node_lambda_percent": node_metrics["lambda_percent"],
      "node_cv": node_metrics["cv"],
      "node_max_min_ratio": node_metrics["max_min_ratio"],
      "node_p95_mean_ratio": node_metrics["p95_mean_ratio"],
      "fallback_count": counters.get("uniform_fallback_count", 0),
      "weight_load_success_count": counters.get("load_success_count", 0),
      "weight_load_failure_count": counters.get("load_failure_count", 0),
      "invalid_candidate_weight_count": counters.get("invalid_candidate_weight_count", 0),
      "layout_fingerprint": manifest["layoutFingerprint"],
  }
  (mode_result / "runtime_summary.json").write_text(json.dumps(summary, indent=2) + "\n")
  print(json.dumps(summary))


if __name__ == "__main__":
  main()
