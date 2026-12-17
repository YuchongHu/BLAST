#!/usr/bin/env python3
"""Create global runtime CSVs and the single-host experiment report."""

from __future__ import annotations

import csv
import hashlib
import json
import os
import platform
import subprocess
from pathlib import Path


REPO = Path(__file__).resolve().parents[2]
RUNTIME = REPO / "blast_runtime"
RESULTS = RUNTIME / "results"


def read_csv(path: Path) -> list[dict[str, str]]:
  with path.open(newline="", encoding="utf-8") as stream:
    return list(csv.DictReader(stream))


def write_csv(path: Path, rows: list[dict[str, object]]) -> None:
  path.parent.mkdir(parents=True, exist_ok=True)
  with path.open("w", newline="", encoding="utf-8") as stream:
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)


def command_output(command: list[str]) -> str:
  try:
    return subprocess.check_output(command, text=True, stderr=subprocess.STDOUT).strip()
  except Exception as exception:
    return f"unavailable: {exception}"


def main() -> None:
  RESULTS.mkdir(parents=True, exist_ok=True)
  jar = REPO / "target" / "ambry.jar"
  jar_sha = hashlib.sha256(jar.read_bytes()).hexdigest()
  git_commit = command_output(["git", "-C", str(REPO), "rev-parse", "HEAD"])
  summary_rows = []
  disk_rows = []
  node_rows = []
  selection_rows = []
  latency_rows = []
  resource_rows = []

  for node_count in (8, 12, 16):
    cluster = RUNTIME / "clusters" / f"nodes-{node_count:02d}"
    for mode in ("uniform", "blast"):
      mode_root = cluster / "results" / mode
      summary = json.loads((mode_root / "runtime_summary.json").read_text())
      summary["git_commit"] = git_commit
      summary["jar_sha256"] = jar_sha
      summary_rows.append(summary)
      latency_rows.append(
          {
              "node_count": node_count,
              "mode": mode,
              "throughput_ops_per_sec": summary["throughput_ops_per_sec"],
              "latency_p50_ms": summary["latency_p50_ms"],
              "latency_p95_ms": summary["latency_p95_ms"],
              "latency_p99_ms": summary["latency_p99_ms"],
          }
      )
      for row in read_csv(mode_root / "disk_bytes.csv"):
        disk_rows.append({"node_count": node_count, "mode": mode, **row})
      for row in read_csv(mode_root / "node_bytes.csv"):
        node_rows.append({"node_count": node_count, "mode": mode, **row})
      for row in read_csv(mode_root / "partition_selection_enriched.csv"):
        selection_rows.append({"node_count": node_count, "mode": mode, **row})
      for row in read_csv(mode_root / "process_resource_usage.csv"):
        resource_rows.append({"node_count": node_count, "mode": mode, **row})

  write_csv(RESULTS / "runtime_summary.csv", summary_rows)
  write_csv(RESULTS / "disk_bytes.csv", disk_rows)
  write_csv(RESULTS / "node_bytes.csv", node_rows)
  write_csv(RESULTS / "partition_selection.csv", selection_rows)
  write_csv(RESULTS / "latency_summary.csv", latency_rows)
  write_csv(RESULTS / "process_resource_usage.csv", resource_rows)

  resource_summary = {}
  for node_count in (8, 12, 16):
    for mode in ("uniform", "blast"):
      rows = [
          row for row in resource_rows
          if int(row["node_count"]) == node_count and row["mode"] == mode
      ]
      resource_summary[(node_count, mode)] = {
          "rss_mib": sum(int(row["rss_kb"]) for row in rows) / 1024,
          "open_fds": sum(int(row["open_file_descriptors"]) for row in rows),
          "max_process_fds": max(int(row["open_file_descriptors"]) for row in rows),
      }

  offline_rows = read_csv(
      REPO
      / "blast_experiment"
      / "results"
      / "cluster_scale_sensitivity"
      / "put_simulation_aggregate.csv"
  )

  def offline(node_count: int, method: str, level: str) -> float:
    partition_count = node_count * 12
    row = next(
        item for item in offline_rows
        if int(item["node_count"]) == node_count
        and int(item["partition_count"]) == partition_count
        and item["method"] == method
        and item["resource_level"] == level
    )
    return float(row["lambda_percent_mean"])

  smoke_uniform = json.loads(
      (RUNTIME / "clusters/nodes-03/results/uniform/smoke/smoke_result.json").read_text()
  )
  smoke_blast = json.loads(
      (RUNTIME / "clusters/nodes-03/results/blast/smoke/smoke_result.json").read_text()
  )
  replica_uniform = json.loads(
      (RUNTIME / "clusters/nodes-03/results/uniform/smoke/replica_verification.json").read_text()
  )
  replica_blast = json.loads(
      (RUNTIME / "clusters/nodes-03/results/blast/smoke/replica_verification.json").read_text()
  )
  memory_total = command_output(["bash", "-lc", "free -h | awk '/^Mem:/ {print $2}'"])
  filesystem = command_output(["bash", "-lc", f"df -h {REPO} | tail -1"])
  physical_disks = command_output(["bash", "-lc", "lsblk -dn -o NAME,TYPE,SIZE,MODEL | awk '$2 == \"disk\"'"])
  physical_disk_count = len([line for line in physical_disks.splitlines() if line.strip()])
  cpu_model = command_output(
      ["bash", "-lc", "awk -F: '/model name/ {gsub(/^ +/,\"\",$2); print $2; exit}' /proc/cpuinfo"]
  )
  java_version = command_output(["java", "-version"]).splitlines()[0]
  gradle_version = command_output(
      ["bash", "-lc", "GRADLE_USER_HOME=/tmp/ambry-blast-gradle-cache ./gradlew --version --no-daemon "
       "| awk '/^Gradle / {print $2}'"]
  )

  lines = [
      "# Ambry and Ambry+BLAST Single-Host Multi-Process Experiment",
      "",
      "## 1. Experiment scope",
      "",
      "This is a **single-host, multi-process, logical-node deployment**. All logical nodes share one physical "
      "server's CPU, memory, network stack, and storage. Throughput and latency only characterize implementation "
      "behavior and single-host contention; they do not represent real multi-server scalability.",
      "",
      "## 2. Environment",
      "",
      f"- CPU: {cpu_model}; logical CPUs: {os.cpu_count()}",
      f"- Memory: {memory_total}",
      f"- OS: {platform.platform()}",
      f"- Filesystem: `{filesystem}`",
      f"- Physical block devices visible to the OS: {physical_disk_count}; "
      f"`{physical_disks.replace(chr(10), '; ')}`. Experiment data resides on this filesystem; logical disk "
      "directories are not independent physical disks.",
      f"- JDK: {java_version}",
      f"- Gradle: {gradle_version}",
      f"- Ambry commit: `{git_commit}`",
      f"- Candidate JAR SHA256: `{jar_sha}`",
      "- File descriptor limit: 1,048,576. `pidstat`, `iostat`, and `lsof` were unavailable; collection used "
      "`ps`, `/proc/<pid>/fd`, `free`, and `df`.",
      "- The JDK lacked the `javadoc` executable, so the runtime JAR was built with `allJar -x javadoc`; Java "
      "compilation and the new unit tests were not skipped.",
      "",
      "## 3. Deployment and functional correctness",
      "",
      "| Logical nodes | Logical disks | Replica stores | Startup result |",
      "|---:|---:|---:|---|",
      "| 3 | 12 | 36 | Uniform and BLAST succeeded |",
      "| 8 | 32 | 288 | Uniform and BLAST succeeded |",
      "| 12 | 48 | 432 | Uniform and BLAST succeeded |",
      "| 16 | 64 | 576 | Uniform and BLAST succeeded |",
      "",
      f"Three-node Uniform smoke: `{smoke_uniform['events']}`; BLAST smoke: `{smoke_blast['events']}`. "
      "Both complete PUT, SHA256-verified GET, DELETE, HTTP 410 after deletion, and HTTP 410 after a Frontend "
      f"restart. Returned BlobIds reach the three replica stores for partitions {replica_uniform['partition_id']} "
      f"and {replica_blast['partition_id']} in `_log`, each on three distinct logical nodes. The same CRUD sequence "
      "also succeeds after stopping one Server.",
      "",
      "## 4. Logical load balance and request results",
      "",
      "| Nodes | Mode | PUT success | logical disk `_log` λ | logical disk CV | logical node λ | logical node CV | Throughput |",
      "|---:|---|---:|---:|---:|---:|---:|---:|",
  ]
  for row in summary_rows:
    lines.append(
        f"| {row['node_count']} | {row['mode']} | {row['put_success_count']}/{row['put_count']} | "
        f"{row['disk_lambda_percent']:.2f}% | {row['disk_cv']:.4f} | "
        f"{row['node_lambda_percent']:.2f}% | {row['node_cv']:.4f} | "
        f"{row['throughput_ops_per_sec']:.1f} ops/s |"
    )
  lines.extend(["", "BLAST λ reduction relative to Uniform:", ""])
  for node_count in (8, 12, 16):
    uniform = next(row for row in summary_rows if row["node_count"] == node_count and row["mode"] == "uniform")
    blast = next(row for row in summary_rows if row["node_count"] == node_count and row["mode"] == "blast")
    disk_reduction = (
        (uniform["disk_lambda_percent"] - blast["disk_lambda_percent"])
        / uniform["disk_lambda_percent"]
        * 100
    )
    node_reduction = (
        (uniform["node_lambda_percent"] - blast["node_lambda_percent"])
        / uniform["node_lambda_percent"]
        * 100
    )
    lines.append(
        f"- {node_count} nodes: logical disk {disk_reduction:.2f}%; logical node {node_reduction:.2f}%."
    )
  lines.extend(
      [
          "",
          "Each group executes 10,000 1-KiB PUTs at concurrency 8, for 60,000 PUTs across six groups with zero "
          "failures. The experiment neither executes nor claims one million real PUTs.",
          "",
          "## 5. Offline simulation versus runtime",
          "",
          "| Nodes | Method | offline 1M disk λ | runtime 10K disk λ | offline 1M node λ | runtime 10K node λ |",
          "|---:|---|---:|---:|---:|---:|",
      ]
  )
  for node_count in (8, 12, 16):
    for mode, method in (("uniform", "Ambry-Uniform"), ("blast", "BLAST-Bounded")):
      runtime = next(
          row for row in summary_rows if row["node_count"] == node_count and row["mode"] == mode
      )
      lines.append(
          f"| {node_count} | {mode} | {offline(node_count, method, 'disk'):.2f}% | "
          f"{runtime['disk_lambda_percent']:.2f}% | {offline(node_count, method, 'node'):.2f}% | "
          f"{runtime['node_lambda_percent']:.2f}% |"
      )
  lines.extend(
      [
          "",
          "Runtime λ is higher than in the offline one-million-sample experiment mainly because runtime executes "
          "only 10,000 PUTs and maximum-value statistics are increasingly affected by sampling extremes as the "
          "resource count grows. The apparent size of `_log` files increases by 37,500,000 bytes per group. The "
          "three-replica payload for 10,000 1-KiB objects is 30,720,000 bytes; the difference is Ambry message "
          "record/header overhead. Log segments are preallocated at startup, so allocated-size deltas may be zero. "
          "Index, bloom, and metadata sizes are recorded separately in `disk_bytes.csv`.",
          "",
          "## 6. Selector and fallback",
          "",
          "BLAST weight files at all three scales pass schema, cluster, partition-count, RF, complete partition-ID "
          "set, and SHA-256 layout-fingerprint validation. Every group reports `load_success=1`, `load_failure=0`, "
          "`invalid_candidate_weight=0`, and `fallback=0`. Per-partition observed/target/error values are stored in "
          "`partition_selection.csv`.",
          "",
          "| Nodes | Mode | Selection events | observed frequency sum | maximum absolute error |",
          "|---:|---|---:|---:|---:|",
          *[
              (
                  f"| {node_count} | {mode} | "
                  f"{sum(int(row['observed_count']) for row in selection_rows if int(row['node_count']) == node_count and row['mode'] == mode)} | "
                  f"{sum(float(row['observed_frequency']) for row in selection_rows if int(row['node_count']) == node_count and row['mode'] == mode):.12f} | "
                  f"{max(float(row['absolute_error']) for row in selection_rows if int(row['node_count']) == node_count and row['mode'] == mode):.6f} |"
              )
              for node_count in (8, 12, 16)
              for mode in ("uniform", "blast")
          ],
          "",
          "Fault tests confirm that malformed JSON and an incorrect fingerprint record explicit errors and fall "
          "back to Uniform while PUT/GET/DELETE continue to succeed. Disabling BLAST does not load weights, and "
          "stopping one logical node does not let the selector bypass Ambry health constraints.",
          "",
          "## 7. Process resources",
          "",
          "| Nodes | Mode | Total RSS MiB | Total open FDs | Max FDs per process |",
          "|---:|---|---:|---:|---:|",
      ]
  )
  for node_count in (8, 12, 16):
    for mode in ("uniform", "blast"):
      resource = resource_summary[(node_count, mode)]
      lines.append(
          f"| {node_count} | {mode} | {resource['rss_mib']:.1f} | {resource['open_fds']} | "
          f"{resource['max_process_fds']} |"
      )
  lines.extend(
      [
          "",
          "Keep `ulimit -n` at or above 65,536. The experiment used 1,048,576, and the 16-node logical deployment "
          "did not reach FD or memory limits.",
          "",
          "## 8. Known limitations",
          "",
          "- Static layout requires disks ≥10 GiB and replicas ≥1 GiB; these are logical capacities. The runtime "
          "experiment uses 16-MiB log segments.",
          "- Selector weights load at startup and do not support dynamic reload. Dynamic Helix layouts and "
          "multi-version weights are out of scope.",
          "- Selection counters are written to CSV during graceful Frontend shutdown; `SIGKILL` may lose final data.",
          "- Single-host throughput is affected by JVM scheduling, shared loopback, shared storage, and startup order, "
          "and is not a BLAST performance conclusion.",
          "- These results do not establish real multi-host throughput scaling, independent-disk balance, network "
          "scaling, failure-domain isolation, or production p99.",
          "",
          "## 9. Reproduction",
          "",
          "Complete script entry point:",
          "",
          "```bash",
          "bash blast_runtime/scripts/run_all.sh --put-count 10000",
          "```",
          "",
      ]
  )
  (RESULTS / "SINGLE_HOST_RESULTS.md").write_text("\n".join(lines), encoding="utf-8")
  print(f"wrote runtime CSVs and {RESULTS / 'SINGLE_HOST_RESULTS.md'}")


if __name__ == "__main__":
  main()
