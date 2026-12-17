#!/usr/bin/env python3
"""Deterministic HTTP smoke/load client for the single-host Ambry experiment."""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import http.client
import json
import math
import statistics
import time
from pathlib import Path
from urllib.parse import urlparse


def parse_args() -> argparse.Namespace:
  parser = argparse.ArgumentParser()
  subparsers = parser.add_subparsers(dest="command", required=True)
  smoke = subparsers.add_parser("smoke")
  load = subparsers.add_parser("load")
  for subparser in (smoke, load):
    subparser.add_argument("--url", default="http://127.0.0.1:1174")
    subparser.add_argument("--output-dir", type=Path, required=True)
    subparser.add_argument("--seed", type=int, default=12345)
    subparser.add_argument("--object-size", type=int, default=1024)
  load.add_argument("--put-count", type=int, required=True)
  load.add_argument("--concurrency", type=int, default=8)
  return parser.parse_args()


def object_bytes(seed: int, index: int, size: int) -> bytes:
  block = hashlib.sha256(f"{seed}:{index}".encode()).digest()
  return (block * math.ceil(size / len(block)))[:size]


def request(base_url: str, method: str, path: str, body: bytes | None = None) -> tuple[int, dict[str, str], bytes]:
  parsed = urlparse(base_url)
  connection = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=30)
  headers = {}
  if method == "POST":
    headers = {
        "x-ambry-service-id": "BlastRuntime",
        "x-ambry-owner-id": "CodexExperiment",
        "x-ambry-content-type": "application/octet-stream",
        "Content-Length": str(len(body or b"")),
    }
  connection.request(method, path, body=body, headers=headers)
  response = connection.getresponse()
  response_body = response.read()
  response_headers = {key.lower(): value for key, value in response.getheaders()}
  status = response.status
  connection.close()
  return status, response_headers, response_body


def put_one(base_url: str, seed: int, index: int, size: int) -> dict[str, object]:
  content = object_bytes(seed, index, size)
  start = time.perf_counter()
  try:
    status, headers, _ = request(base_url, "POST", "/", content)
    elapsed_ms = (time.perf_counter() - start) * 1000
    location = headers.get("location", "")
    success = status == 201 and bool(location)
    return {
        "index": index,
        "success": success,
        "status": status,
        "blob_id": location,
        "latency_ms": elapsed_ms,
        "sha256": hashlib.sha256(content).hexdigest(),
        "error": "" if success else f"unexpected status/location: {status}/{location}",
    }
  except Exception as exception:
    return {
        "index": index,
        "success": False,
        "status": 0,
        "blob_id": "",
        "latency_ms": (time.perf_counter() - start) * 1000,
        "sha256": hashlib.sha256(content).hexdigest(),
        "error": repr(exception),
    }


def percentile(values: list[float], percentage: float) -> float:
  ordered = sorted(values)
  if not ordered:
    return 0
  position = (len(ordered) - 1) * percentage / 100
  lower = math.floor(position)
  upper = math.ceil(position)
  if lower == upper:
    return ordered[lower]
  return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


def run_load(args: argparse.Namespace) -> None:
  args.output_dir.mkdir(parents=True, exist_ok=True)
  start = time.perf_counter()
  with concurrent.futures.ThreadPoolExecutor(max_workers=args.concurrency) as executor:
    rows = list(
        executor.map(
            lambda index: put_one(args.url, args.seed, index, args.object_size),
            range(args.put_count),
        )
    )
  duration = time.perf_counter() - start
  successes = [row for row in rows if row["success"]]
  latencies = [float(row["latency_ms"]) for row in rows]
  summary = {
      "put_count": args.put_count,
      "put_success_count": len(successes),
      "put_failure_count": args.put_count - len(successes),
      "object_size_bytes": args.object_size,
      "client_concurrency": args.concurrency,
      "object_seed": args.seed,
      "duration_seconds": duration,
      "throughput_ops_per_sec": len(successes) / duration,
      "latency_p50_ms": percentile(latencies, 50),
      "latency_p95_ms": percentile(latencies, 95),
      "latency_p99_ms": percentile(latencies, 99),
      "latency_mean_ms": statistics.fmean(latencies),
  }
  (args.output_dir / "load_summary.json").write_text(json.dumps(summary, indent=2) + "\n")
  with (args.output_dir / "blob_ids.csv").open("w", encoding="utf-8") as stream:
    stream.write("index,status,success,latency_ms,blob_id,sha256,error\n")
    for row in rows:
      error = str(row["error"]).replace('"', '""')
      stream.write(
          f'{row["index"]},{row["status"]},{str(row["success"]).lower()},{row["latency_ms"]},'
          f'{row["blob_id"]},{row["sha256"]},"{error}"\n'
      )
  print(json.dumps(summary))
  if len(successes) != args.put_count:
    raise SystemExit(1)


def run_smoke(args: argparse.Namespace) -> None:
  args.output_dir.mkdir(parents=True, exist_ok=True)
  content = object_bytes(args.seed, 0, args.object_size)
  events = []
  start = time.perf_counter()
  put_status, headers, _ = request(args.url, "POST", "/", content)
  blob_id = headers.get("location", "")
  events.append({"operation": "PUT", "status": put_status, "blob_id": blob_id})
  if put_status != 201 or not blob_id:
    raise RuntimeError(f"PUT failed: {put_status}, {headers}")
  get_status, _, downloaded = request(args.url, "GET", "/" + blob_id.lstrip("/"))
  events.append({"operation": "GET", "status": get_status})
  if get_status != 200 or downloaded != content:
    raise RuntimeError("GET content mismatch")
  delete_status, _, _ = request(args.url, "DELETE", "/" + blob_id.lstrip("/"))
  events.append({"operation": "DELETE", "status": delete_status})
  if delete_status != 202:
    raise RuntimeError(f"DELETE failed: {delete_status}")
  deleted_get_status, _, _ = request(args.url, "GET", "/" + blob_id.lstrip("/"))
  events.append({"operation": "GET_AFTER_DELETE", "status": deleted_get_status})
  if deleted_get_status != 410:
    raise RuntimeError(f"deleted GET expected 410, got {deleted_get_status}")
  result = {
      "success": True,
      "blob_id": blob_id,
      "object_size_bytes": len(content),
      "object_sha256": hashlib.sha256(content).hexdigest(),
      "duration_ms": (time.perf_counter() - start) * 1000,
      "events": events,
  }
  (args.output_dir / "smoke_result.json").write_text(json.dumps(result, indent=2) + "\n")
  print(json.dumps(result))


def main() -> None:
  args = parse_args()
  if args.command == "smoke":
    run_smoke(args)
  else:
    run_load(args)


if __name__ == "__main__":
  main()
