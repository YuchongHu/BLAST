#!/usr/bin/env python3
"""Generate a single-host Static Ambry cluster from a BLAST experiment layout."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import sys

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "blast_experiment"))

from analyze_layouts import bounded_blast_weights  # noqa: E402


DATACENTER = "DC0"
PARTITION_CLASS = "blast-default"
DISK_CAPACITY = 10 * 1024 * 1024 * 1024
REPLICA_CAPACITY = 1024 * 1024 * 1024


def parse_args() -> argparse.Namespace:
  parser = argparse.ArgumentParser()
  parser.add_argument("--nodes", type=int, required=True, choices=(3, 8, 12, 16))
  parser.add_argument("--partitions", type=int, required=True)
  parser.add_argument("--layout-seed", type=int, default=1)
  parser.add_argument("--output", type=Path, required=True)
  args = parser.parse_args()
  expected = {3: 12, 8: 96, 12: 144, 16: 192}
  if args.partitions != expected[args.nodes]:
    parser.error(f"{args.nodes} nodes requires {expected[args.nodes]} partitions")
  return args


def source_partitions(nodes: int, partition_count: int, seed: int) -> list[dict[str, object]]:
  if nodes == 3:
    partitions = []
    for partition_id in range(partition_count):
      replicas = [
          {"source_node_index": node_index, "source_disk_index": (partition_id + node_index) % 4}
          for node_index in range(3)
      ]
      partitions.append({"partition_id": str(partition_id), "replicas": replicas})
    return partitions

  source = (
      REPO_ROOT
      / "blast_experiment"
      / "layouts"
      / "cluster_scale_sensitivity"
      / f"nodes{nodes:02d}_disks04_partitions{partition_count:03d}_seed{seed:05d}.json"
  )
  if not source.is_file():
    raise FileNotFoundError(f"offline layout not found: {source}")
  data = json.loads(source.read_text(encoding="utf-8"))
  source_nodes = sorted(
      {replica["node"] for partition in data["partitions"] for replica in partition["replicas"]}
  )
  node_index = {node: index for index, node in enumerate(source_nodes)}
  disk_names_by_node: dict[str, list[str]] = {}
  for node in source_nodes:
    disk_names_by_node[node] = sorted(
        {
            replica["disk"]
            for partition in data["partitions"]
            for replica in partition["replicas"]
            if replica["node"] == node
        }
    )
  result = []
  for partition in data["partitions"]:
    replicas = []
    for replica in partition["replicas"]:
      replicas.append(
          {
              "source_node_index": node_index[replica["node"]],
              "source_disk_index": disk_names_by_node[replica["node"]].index(replica["disk"]),
          }
      )
    result.append({"partition_id": str(partition["partition_id"]), "replicas": replicas})
  return result


def fingerprint(partitions: list[dict[str, object]]) -> str:
  lines = []
  for partition in sorted(partitions, key=lambda item: str(item["partition_id"])):
    locations = sorted(
        f'{replica["hostname"]}:{replica["port"]}:{replica["mountPath"]}'
        for replica in partition["replicas"]
    )
    lines.append(f'{partition["partition_id"]}|{",".join(locations)}\n')
  digest = hashlib.sha256("".join(lines).encode("utf-8")).hexdigest()
  return f"sha256:{digest}"


def properties_text(values: dict[str, object]) -> str:
  return "".join(f"{key}={value}\n" for key, value in values.items())


def main() -> None:
  args = parse_args()
  output = args.output.resolve()
  output.mkdir(parents=True, exist_ok=True)
  data_root = output / "data"
  logs_root = output / "logs"
  pids_root = output / "pids"
  config_root = output / "config"
  results_root = output / "results"
  for path in (data_root, logs_root, pids_root, config_root, results_root):
    path.mkdir(parents=True, exist_ok=True)

  cluster_name = f"ambry-local-nodes-{args.nodes:02d}"
  runtime_nodes = []
  for node_index in range(args.nodes):
    port = 6701 + node_index
    disks = []
    for disk_index in range(4):
      mount = data_root / f"node{node_index + 1:02d}" / f"disk{disk_index + 1}"
      mount.mkdir(parents=True, exist_ok=True)
      disks.append(
          {
              "capacityInBytes": DISK_CAPACITY,
              "hardwareState": "AVAILABLE",
              "mountPath": str(mount),
          }
      )
    runtime_nodes.append(
        {
            "disks": disks,
            "hardwareState": "AVAILABLE",
            "hostname": "localhost",
            "port": port,
        }
    )

  simplified = source_partitions(args.nodes, args.partitions, args.layout_seed)
  standard_partitions = []
  disk_key_to_index: dict[tuple[int, int], int] = {}
  for node_index in range(args.nodes):
    for disk_index in range(4):
      disk_key_to_index[(node_index, disk_index)] = len(disk_key_to_index)
  disk_memberships = []
  runtime_mapping = []
  for partition in simplified:
    replicas = []
    disk_indexes = []
    runtime_replicas = []
    seen_nodes = set()
    for replica in partition["replicas"]:
      node_index = int(replica["source_node_index"])
      disk_index = int(replica["source_disk_index"])
      if node_index in seen_nodes:
        raise ValueError(f'partition {partition["partition_id"]} repeats node {node_index}')
      seen_nodes.add(node_index)
      node = runtime_nodes[node_index]
      mount_path = node["disks"][disk_index]["mountPath"]
      replicas.append({"hostname": "localhost", "port": node["port"], "mountPath": mount_path})
      runtime_replicas.append(
          {"hostname": "localhost", "port": node["port"], "mountPath": mount_path}
      )
      disk_indexes.append(disk_key_to_index[(node_index, disk_index)])
    if len(replicas) != 3:
      raise ValueError(f'partition {partition["partition_id"]} does not have RF=3')
    standard_partitions.append(
        {
            "id": int(partition["partition_id"]),
            "partitionClass": PARTITION_CLASS,
            "partitionState": "READ_WRITE",
            "replicaCapacityInBytes": REPLICA_CAPACITY,
            "replicas": replicas,
        }
    )
    runtime_mapping.append({"partition_id": partition["partition_id"], "replicas": runtime_replicas})
    disk_memberships.append(tuple(disk_indexes))

  hardware_layout = {
      "clusterName": cluster_name,
      "version": 1,
      "datacenters": [{"dataNodes": runtime_nodes, "name": DATACENTER, "id": "1"}],
  }
  partition_layout = {
      "clusterName": cluster_name,
      "version": 1,
      "partitions": standard_partitions,
  }
  mapping_fingerprint = fingerprint(runtime_mapping)
  weights, iterations, objective = bounded_blast_weights(disk_memberships, args.nodes * 4, 3)
  weight_file = {
      "schemaVersion": 1,
      "clusterName": cluster_name,
      "nodeCount": args.nodes,
      "partitionCount": args.partitions,
      "replicationFactor": 3,
      "layoutFingerprint": mapping_fingerprint,
      "weightType": "BLAST-Bounded",
      "lowerBoundMultiplier": 0.5,
      "upperBoundMultiplier": 1.5,
      "solverIterations": iterations,
      "solverObjectiveL2Sq": objective,
      "weights": {
          str(partition["partition_id"]): weights[index]
          for index, partition in enumerate(simplified)
      },
  }

  (config_root / "HardwareLayout.json").write_text(
      json.dumps(hardware_layout, indent=2) + "\n", encoding="utf-8"
  )
  (config_root / "PartitionLayout.json").write_text(
      json.dumps(partition_layout, indent=2) + "\n", encoding="utf-8"
  )
  (config_root / "weights.json").write_text(
      json.dumps(weight_file, indent=2, sort_keys=True) + "\n", encoding="utf-8"
  )
  (config_root / "runtime_mapping.json").write_text(
      json.dumps(
          {
              "experiment_family": "single-host-multi-process",
              "cluster_name": cluster_name,
              "node_count": args.nodes,
              "partition_count": args.partitions,
              "layout_seed": args.layout_seed,
              "layout_fingerprint": mapping_fingerprint,
              "partitions": runtime_mapping,
          },
          indent=2,
      )
      + "\n",
      encoding="utf-8",
  )

  common = {
      "clustermap.cluster.name": cluster_name,
      "clustermap.datacenter.name": DATACENTER,
      "clustermap.host.name": "localhost",
      "clustermap.resolve.hostnames": "false",
      "clustermap.default.partition.class": PARTITION_CLASS,
      "clustermap.writable.partition.min.replica.count": 3,
      "clustermap.default.replica.capacity.in.bytes": REPLICA_CAPACITY,
      "clustermap.max.disk.capacity.in.bytes": DISK_CAPACITY,
  }
  for node_index, node in enumerate(runtime_nodes):
    server = {
        "host.name": "localhost",
        "port": node["port"],
        **common,
        "clustermap.port": node["port"],
        "server.request.handler.num.of.threads": 2,
        "server.scheduler.num.of.threads": 2,
        "server.request.handler.num.socket.server.threads": 1,
        "num.io.threads": 1,
        "selector.executor.pool.size": 1,
        "replication.no.of.intra.dc.replica.threads": 1,
        "replication.no.of.inter.dc.replica.threads": 0,
        "store.index.max.memory.size.bytes": 1048576,
        "store.segment.size.in.bytes": 16777216,
        "store.enable.hard.delete": "false",
        "rest.server.rest.request.service.factory":
            "com.github.ambry.server.StorageRestRequestService",
        "rest.server.nio.server.factory": "com.github.ambry.rest.StorageServerNettyFactory",
        "ssl.client.authentication": "none",
        "blast.partition.selector.enabled": "false",
    }
    (config_root / f"server-node{node_index + 1:02d}.properties").write_text(
        properties_text(server), encoding="utf-8"
    )

  frontend_base = {
      "rest.server.rest.request.service.factory":
          "com.github.ambry.frontend.FrontendRestRequestServiceFactory",
      "frontend.named.blob.db.factory": "com.github.ambry.commons.InMemNamedBlobDbFactory",
      "router.hostname": "localhost",
      "router.datacenter.name": DATACENTER,
      "router.put.success.target": 2,
      "router.delete.success.target": 2,
      "router.ttl.update.success.target": 2,
      "router.request.handler.num.of.threads": 2,
      "netty.server.port": 1174,
      "netty.server.boss.thread.count": 1,
      "netty.server.worker.thread.count": 2,
      **common,
      "kms.default.container.key":
          "B374A26A71490437AA024E4FADD5B497FDFF1A8EA6FF12F6FB65AF2720B59CCF",
      "blast.partition.weights.file": str(config_root / "weights.json"),
      "blast.partition.selector.fallback.to.uniform": "true",
      "blast.partition.weights.reload.enabled": "false",
  }
  for mode, enabled in (("uniform", "false"), ("blast", "true")):
    values = dict(frontend_base)
    values["blast.partition.selector.enabled"] = enabled
    values["blast.partition.selection.stats.file"] = str(results_root / mode / "partition_selection.csv")
    (config_root / f"frontend-{mode}.properties").write_text(
        properties_text(values), encoding="utf-8"
    )

  manifest = {
      "clusterName": cluster_name,
      "nodeCount": args.nodes,
      "logicalDiskCount": args.nodes * 4,
      "partitionCount": args.partitions,
      "replicationFactor": 3,
      "layoutSeed": args.layout_seed,
      "layoutFingerprint": mapping_fingerprint,
      "serverPorts": [node["port"] for node in runtime_nodes],
      "frontendPort": 1174,
      "hardwareLayout": str(config_root / "HardwareLayout.json"),
      "partitionLayout": str(config_root / "PartitionLayout.json"),
      "weightsFile": str(config_root / "weights.json"),
  }
  (config_root / "manifest.json").write_text(
      json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
  )
  print(f"generated {args.nodes}-node cluster at {output}; fingerprint={mapping_fingerprint}")


if __name__ == "__main__":
  main()
