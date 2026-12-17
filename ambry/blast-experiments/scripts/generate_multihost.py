#!/usr/bin/env python3
"""Generate deterministic disk-domain Ambry layouts and Native/BLAST frontend profiles."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import statistics
import sys
from collections import Counter
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "blast_experiment"))
from analyze_layouts import bounded_blast_weights, resource_loads  # noqa: E402


def parse_args() -> argparse.Namespace:
  parser = argparse.ArgumentParser()
  parser.add_argument("--profile", required=True, type=Path)
  parser.add_argument("--output", required=True, type=Path)
  return parser.parse_args()


def write_json(path: Path, value: object) -> None:
  path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def sha256(path: Path) -> str:
  return hashlib.sha256(path.read_bytes()).hexdigest()


def metric(values: list[float]) -> dict[str, float]:
  mean = statistics.mean(values)
  return {
      "minimum": min(values),
      "mean": mean,
      "maximum": max(values),
      "coefficientOfVariation": statistics.pstdev(values) / mean if mean else 0,
      "lambdaPercent": (max(values) - mean) / mean * 100 if mean else 0,
  }


def fingerprint(partitions: list[dict]) -> str:
  lines = []
  for partition in sorted(partitions, key=lambda item: str(item["id"])):
    replicas = sorted(
        f'{replica["hostname"]}:{replica["port"]}:{replica["mountPath"]}'
        for replica in partition["replicas"]
    )
    lines.append(f'{partition["id"]}|{",".join(replicas)}\n')
  return "sha256:" + hashlib.sha256("".join(lines).encode()).hexdigest()


def validate_profile(profile: dict) -> None:
  required = {
      "profileId", "storageNodeCount", "disksPerNode", "partitionCount",
      "replicationFactor", "faultDomain", "objectBytes", "putCount", "getCount",
      "targetFilesystemUsedDeltaPercent", "clientCount", "frontendsPerClient",
      "clientProcesses", "concurrencyPerProcess", "layoutSeed", "datacenter",
      "replicaCapacityBytes", "declaredDiskCapacityBytes",
  }
  missing = required - profile.keys()
  if missing:
    raise ValueError(f"profile is missing keys: {sorted(missing)}")
  if profile["faultDomain"] != "disk":
    raise ValueError("this generator intentionally supports only disk fault-domain profiles")
  if profile["disksPerNode"] != 4 or profile["replicationFactor"] != 3:
    raise ValueError("archived paper profiles require four disks per node and RF=3")
  disk_count = profile["storageNodeCount"] * profile["disksPerNode"]
  if profile["partitionCount"] * profile["replicationFactor"] != disk_count * 9:
    raise ValueError("paper layouts require exactly nine mean replica memberships per disk")
  if profile["putCount"] != profile["getCount"]:
    raise ValueError("the fixed-object protocol requires equal PUT and GET counts")


def disk_layout(profile: dict) -> tuple[list[dict], list[dict], list[int], list[list[int]]]:
  node_count = profile["storageNodeCount"]
  disks_per_node = profile["disksPerNode"]
  disk_count = node_count * disks_per_node
  partition_count = profile["partitionCount"]
  rf = profile["replicationFactor"]
  data_name = f'ambry-{profile["profileId"]}'

  targets = [8] * (disk_count // 2) + [10] * (disk_count // 2)
  random.Random(profile["layoutSeed"]).shuffle(targets)
  selected_partitions = None
  for attempt in range(1000):
    rng = random.Random(profile["layoutSeed"] + 1 + attempt)
    remaining = targets.copy()
    candidate: list[list[int]] = []
    valid = True
    for _ in range(partition_count):
      selected: list[int] = []
      for _ in range(rf):
        available = [disk for disk, count in enumerate(remaining) if count > 0 and disk not in selected]
        if not available:
          valid = False
          break
        chosen = rng.choices(available, weights=[remaining[disk] for disk in available], k=1)[0]
        selected.append(chosen)
        remaining[chosen] -= 1
      if not valid:
        break
      candidate.append(selected)
    if valid and not any(remaining):
      selected_partitions = candidate
      break
  if selected_partitions is None:
    raise RuntimeError("could not construct the bounded disk membership layout")

  counts = [0] * disk_count
  partitions = []
  for partition_id, selected in enumerate(selected_partitions):
    replicas = []
    for global_disk in selected:
      host_index, disk_index = divmod(global_disk, disks_per_node)
      counts[global_disk] += 1
      replicas.append({
          "hostname": f"storage{host_index + 1:02d}",
          "port": 6767 + disk_index,
          "mountPath": f"/mnt/ambry-disk{disk_index + 1}/{data_name}",
      })
    partitions.append({
        "id": partition_id,
        "partitionClass": "default",
        "partitionState": "READ_WRITE",
        "replicaCapacityInBytes": profile["replicaCapacityBytes"],
        "replicas": replicas,
    })

  nodes = []
  for global_disk in range(disk_count):
    host_index, disk_index = divmod(global_disk, disks_per_node)
    nodes.append({
        "hostname": f"storage{host_index + 1:02d}",
        "port": 6767 + disk_index,
        "hardwareState": "AVAILABLE",
        "disks": [{
            "mountPath": f"/mnt/ambry-disk{disk_index + 1}/{data_name}",
            "hardwareState": "AVAILABLE",
            "capacityInBytes": profile["declaredDiskCapacityBytes"],
        }],
    })
  return nodes, partitions, counts, selected_partitions


def common_properties(profile: dict, hostname: str) -> list[str]:
  return [
      f'clustermap.cluster.name=ambry-{profile["profileId"]}',
      f'clustermap.datacenter.name={profile["datacenter"]}',
      "clustermap.resolve.hostnames=false",
      "clustermap.default.partition.class=default",
      "clustermap.writable.partition.min.replica.count=3",
      f'clustermap.default.replica.capacity.in.bytes={profile["replicaCapacityBytes"]}',
      f'clustermap.max.disk.capacity.in.bytes={profile["declaredDiskCapacityBytes"]}',
      f"clustermap.host.name={hostname}",
  ]


def server_properties(profile: dict, host: str, port: int) -> str:
  lines = [
      f"host.name={host}", f"port={port}", *common_properties(profile, host),
      f"clustermap.port={port}", "partition.selector.mode=native",
      "server.request.handler.num.of.threads=4",
      "server.scheduler.num.of.threads=1",
      "server.request.handler.num.socket.server.threads=1",
      "num.io.threads=2", "selector.executor.pool.size=1",
      "replication.no.of.intra.dc.replica.threads=1",
      "replication.no.of.inter.dc.replica.threads=0",
      "store.index.max.memory.size.bytes=1048576",
      "store.segment.size.in.bytes=16777216",
      "store.enable.hard.delete=false",
      "rest.server.rest.request.service.factory=com.github.ambry.server.StorageRestRequestService",
      "rest.server.nio.server.factory=com.github.ambry.rest.StorageServerNettyFactory",
      "ssl.client.authentication=none",
  ]
  return "\n".join(lines) + "\n"


def frontend_properties(profile: dict, mode: str) -> str:
  remote_root = "/opt/ambry-blast"
  lines = [
      "rest.server.rest.request.service.factory=com.github.ambry.frontend.FrontendRestRequestServiceFactory",
      "frontend.named.blob.db.factory=com.github.ambry.commons.InMemNamedBlobDbFactory",
      "router.hostname=HOSTNAME", f'router.datacenter.name={profile["datacenter"]}',
      "router.put.success.target=2", "router.delete.success.target=2",
      "router.ttl.update.success.target=2", "router.request.handler.num.of.threads=16",
      "netty.server.port=FRONTEND_PORT", "netty.server.boss.thread.count=2",
      "netty.server.worker.thread.count=16", "rest.server.request.handler.scaling.unit.count=32",
      'quota.request.enforcer.source.pair.info.json={"quotaEnforcerSourcePairInfo":[]}',
      "router.scaling.unit.max.connections.per.port.plain.text=64",
      "router.connection.checkout.timeout.ms=5000", "router.request.timeout.ms=60000",
      "router.request.network.timeout.ms=30000", *common_properties(profile, "HOSTNAME"),
      "kms.default.container.key=B374A26A71490437AA024E4FADD5B497FDFF1A8EA6FF12F6FB65AF2720B59CCF",
  ]
  if mode == "native":
    lines.append("partition.selector.mode=native")
  else:
    selector_mode = "blast-full" if mode == "blast-full" else "blast-d"
    lines.extend([
        f"partition.selector.mode={selector_mode}",
        f"blast.partition.selector.weights.file={remote_root}/config/weights.json",
        f"blast.partition.selection.stats.file={remote_root}/stats/{mode}/STATS_FILE.csv",
    ])
    if mode == "blast-d7":
      lines.append("blast.partition.selector.d=7")
    elif mode == "blast-d20":
      lines.append("blast.partition.selector.d=20")
  return "\n".join(lines) + "\n"


def main() -> None:
  args = parse_args()
  profile = json.loads(args.profile.read_text(encoding="utf-8"))
  validate_profile(profile)
  output = args.output.resolve()
  if output.exists() and any(output.iterdir()):
    raise SystemExit(f"refusing to overwrite non-empty output directory: {output}")
  output.mkdir(parents=True, exist_ok=True)

  nodes, partitions, counts, memberships = disk_layout(profile)
  cluster_name = f'ambry-{profile["profileId"]}'
  hardware = {"clusterName": cluster_name, "version": 1,
              "datacenters": [{"name": profile["datacenter"], "id": "1", "dataNodes": nodes}]}
  partition_layout = {"clusterName": cluster_name, "version": 1, "partitions": partitions}
  layout_fingerprint = fingerprint(partitions)
  weights, iterations, objective = bounded_blast_weights(
      memberships, len(nodes), profile["replicationFactor"], 0.5, 1.5)
  if len(weights) != profile["partitionCount"] or any(not math.isfinite(x) or x <= 0 for x in weights):
    raise RuntimeError("weight solver returned an invalid vector")
  native_loads = resource_loads([1 / len(partitions)] * len(partitions), memberships, len(nodes))
  blast_loads = resource_loads(weights, memberships, len(nodes))
  weight_document = {
      "schemaVersion": 1, "clusterName": cluster_name,
      "diskCount": len(nodes), "nodeCount": profile["storageNodeCount"],
      "partitionCount": len(partitions), "replicationFactor": profile["replicationFactor"],
      "layoutSeed": profile["layoutSeed"], "layoutFingerprint": layout_fingerprint,
      "weightType": "BLAST-Bounded", "lowerBoundMultiplier": 0.5,
      "upperBoundMultiplier": 1.5, "solverIterations": iterations,
      "solverObjectiveL2Sq": objective, "weightMin": min(weights),
      "weightMax": max(weights), "weightSum": sum(weights),
      "weights": {str(index): value for index, value in enumerate(weights)},
  }
  write_json(output / "HardwareLayout.json", hardware)
  write_json(output / "PartitionLayout.json", partition_layout)
  write_json(output / "weights.json", weight_document)

  for host_index in range(profile["storageNodeCount"]):
    host = f"storage{host_index + 1:02d}"
    for disk_index in range(profile["disksPerNode"]):
      port = 6767 + disk_index
      (output / f"server-{host}-{port}.properties").write_text(
          server_properties(profile, host, port), encoding="utf-8")
  for mode in ("native", "blast-full", "blast-d7", "blast-d20"):
    (output / f"frontend-{mode}.properties").write_text(
        frontend_properties(profile, mode), encoding="utf-8")

  physical_diversity = Counter(
      len({replica["hostname"] for replica in partition["replicas"]}) for partition in partitions)
  validation = {
      "status": "PASS", "profileId": profile["profileId"], "faultDomain": "disk",
      "physicalNodeCount": profile["storageNodeCount"], "logicalDataNodeCount": len(nodes),
      "diskCount": len(nodes), "partitionCount": len(partitions),
      "replicationFactor": profile["replicationFactor"], "zeroReplicaDiskCount": sum(x == 0 for x in counts),
      "replicaCountMetric": metric(counts),
      "physicalHostDiversity": {str(key): value for key, value in sorted(physical_diversity.items())},
      "allReplicasCrossDiskFaultDomain": all(
          len({(r["hostname"], r["port"]) for r in p["replicas"]}) == profile["replicationFactor"]
          for p in partitions),
      "layoutFingerprint": layout_fingerprint, "weightsSha256": sha256(output / "weights.json"),
      "nativeDiskLoad": metric(native_loads), "blastFullDiskLoad": metric(blast_loads),
      "expectedD7CandidatesPerNewPut": 7, "expectedD20CandidatesPerNewPut": 20,
  }
  if not validation["allReplicasCrossDiskFaultDomain"] or validation["zeroReplicaDiskCount"]:
    raise RuntimeError(f"layout validation failed: {validation}")
  write_json(output / "validation.json", validation)

  manifest = {
      "profile": profile, "generatedFiles": {},
      "dataDirectoryName": f'ambry-{profile["profileId"]}',
      "remoteRoot": "/opt/ambry-blast", "validation": validation,
  }
  for path in sorted(output.iterdir()):
    if path.is_file():
      manifest["generatedFiles"][path.name] = sha256(path)
      if "mysql" in path.read_text(encoding="utf-8", errors="ignore").lower() or \
          "repair.requests" in path.read_text(encoding="utf-8", errors="ignore").lower():
        raise RuntimeError(f"forbidden MySQL/Repair Requests setting in {path}")
  write_json(output / "manifest.json", manifest)
  (output / "profile.sha256").write_text(
      "".join(f"{sha256(path)}  {path.name}\n" for path in sorted(output.iterdir()) if path.is_file()),
      encoding="utf-8")
  print(json.dumps({
      "status": "PASS", "output": str(output), "profile": profile["profileId"],
      "layoutFingerprint": layout_fingerprint, "weightsSha256": validation["weightsSha256"],
      "nativeLambdaPercent": validation["nativeDiskLoad"]["lambdaPercent"],
      "blastFullLambdaPercent": validation["blastFullDiskLoad"]["lambdaPercent"],
      "physicalHostDiversity": validation["physicalHostDiversity"],
  }, indent=2))


if __name__ == "__main__":
  main()
