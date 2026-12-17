#!/usr/bin/env python3
"""Verify that a returned BlobId is present in all replicas of one partition."""

from __future__ import annotations

import argparse
import base64
import json
from pathlib import Path


def contains(path: Path, needle: bytes) -> bool:
  overlap = b""
  with path.open("rb") as stream:
    while chunk := stream.read(1024 * 1024):
      data = overlap + chunk
      if needle in data:
        return True
      overlap = data[-(len(needle) - 1):]
  return False


def main() -> None:
  parser = argparse.ArgumentParser()
  parser.add_argument("--cluster-dir", type=Path, required=True)
  parser.add_argument("--smoke-result", type=Path, required=True)
  parser.add_argument("--output", type=Path, required=True)
  args = parser.parse_args()
  cluster_dir = args.cluster_dir.resolve()

  smoke = json.loads(args.smoke_result.read_text())
  encoded = smoke["blob_id"].lstrip("/")
  blob_id = base64.urlsafe_b64decode(encoded + "=" * ((4 - len(encoded) % 4) % 4))
  layout = json.loads((cluster_dir / "config/PartitionLayout.json").read_text())

  matching_stores = []
  for store in sorted(cluster_dir.glob("data/node*/disk*/*")):
    if not store.is_dir():
      continue
    if any(contains(log_file, blob_id) for log_file in store.glob("*_log")):
      matching_stores.append(str(store))

  matching_set = set(matching_stores)
  matching_partition = next(
      (
          partition
          for partition in layout["partitions"]
          if {replica["mountPath"] + "/" + str(partition["id"]) for replica in partition["replicas"]}
          == matching_set
      ),
      None,
  )
  distinct_nodes = {Path(store).parents[1].name for store in matching_stores}
  success = matching_partition is not None and len(matching_stores) == 3 and len(distinct_nodes) == 3
  result = {
      "success": success,
      "blob_id": smoke["blob_id"],
      "partition_id": matching_partition["id"] if matching_partition else None,
      "replica_count": len(matching_stores),
      "distinct_logical_node_count": len(distinct_nodes),
      "replica_stores": matching_stores,
  }
  args.output.write_text(json.dumps(result, indent=2) + "\n")
  print(json.dumps(result))
  if not success:
    raise SystemExit("BlobId was not found in exactly three expected replica stores on distinct nodes")


if __name__ == "__main__":
  main()
