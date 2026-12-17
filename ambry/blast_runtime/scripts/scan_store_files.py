#!/usr/bin/env python3
"""Record per-logical-disk file sizes by Ambry store file category."""

from __future__ import annotations

import argparse
import csv
from pathlib import Path


def main() -> None:
  parser = argparse.ArgumentParser()
  parser.add_argument("--cluster-dir", type=Path, required=True)
  parser.add_argument("--output", type=Path, required=True)
  args = parser.parse_args()
  rows = []
  for disk in sorted(args.cluster_dir.glob("data/node*/disk*")):
    categories = {
        "blob_log": [0, 0, 0],
        "index": [0, 0, 0],
        "bloom": [0, 0, 0],
        "metadata": [0, 0, 0],
        "total": [0, 0, 0],
    }
    for path in disk.rglob("*"):
      if not path.is_file():
        continue
      name = path.name
      category = (
          "blob_log"
          if name.endswith("_log")
          else "index"
          if name.endswith("index")
          else "bloom"
          if name.endswith("bloom")
          else "metadata"
      )
      stat = path.stat()
      apparent = stat.st_size
      allocated = stat.st_blocks * 512
      for key in (category, "total"):
        categories[key][0] += apparent
        categories[key][1] += allocated
        categories[key][2] += 1
    node_name = disk.parent.name
    disk_name = disk.name
    row = {"node": node_name, "disk": disk_name, "path": str(disk)}
    for category, (apparent, allocated, count) in categories.items():
      row[f"{category}_apparent_bytes"] = apparent
      row[f"{category}_allocated_bytes"] = allocated
      row[f"{category}_file_count"] = count
    rows.append(row)
  args.output.parent.mkdir(parents=True, exist_ok=True)
  with args.output.open("w", encoding="utf-8", newline="") as stream:
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]) if rows else ["node", "disk", "path"])
    writer.writeheader()
    writer.writerows(rows)
  print(f"scanned {len(rows)} logical disks into {args.output}")


if __name__ == "__main__":
  main()
