#!/usr/bin/env python3
from __future__ import annotations

import argparse
import base64
import concurrent.futures
import csv
import hashlib
import json
import math
import random
import signal
import statistics
import struct
import threading
import time
from datetime import datetime
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter

OBJECT_SIZE = 4 * 1024 * 1024
URL_DEFAULT = "http://127.0.0.1:1274"
stop_event = threading.Event()


def now() -> str:
    return datetime.now().astimezone().isoformat()


def deterministic_payload(seed: int, object_index: int) -> bytes:
    block = hashlib.sha256(struct.pack(">QQ", seed, object_index)).digest()
    return block * (OBJECT_SIZE // len(block))


def percentile(values: list[float], quantile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * quantile
    low = math.floor(position)
    high = math.ceil(position)
    if low == high:
        return ordered[low]
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def latency_summary(values: list[float]) -> dict[str, float | int | None]:
    return {
        "count": len(values),
        "meanMilliseconds": statistics.mean(values) * 1000 if values else None,
        "p50Milliseconds": percentile(values, 0.50) * 1000 if values else None,
        "p90Milliseconds": percentile(values, 0.90) * 1000 if values else None,
        "p95Milliseconds": percentile(values, 0.95) * 1000 if values else None,
        "p99Milliseconds": percentile(values, 0.99) * 1000 if values else None,
        "p999Milliseconds": percentile(values, 0.999) * 1000 if values else None,
        "maxMilliseconds": max(values) * 1000 if values else None,
    }


def splitmix64(value: int) -> int:
    value = (value + 0x9E3779B97F4A7C15) & ((1 << 64) - 1)
    value = ((value ^ (value >> 30)) * 0xBF58476D1CE4E5B9) & ((1 << 64) - 1)
    value = ((value ^ (value >> 27)) * 0x94D049BB133111EB) & ((1 << 64) - 1)
    return value ^ (value >> 31)


def parse_partition(blob_id: str) -> int:
    encoded = blob_id.lstrip("/")
    raw = base64.b64decode(
        encoded + "=" * ((4 - len(encoded) % 4) % 4),
        altchars=b"-_", validate=True)
    if len(raw) < 18 or int.from_bytes(raw[8:10], "big") != 1:
        raise ValueError("Unsupported BlobId partition serialization")
    return int.from_bytes(raw[10:18], "big")


def load_manifest(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    if not rows:
        raise RuntimeError("Blob manifest is empty")
    return rows


def run_load(args: argparse.Namespace) -> None:
    args.result_dir.mkdir(parents=True, exist_ok=True)
    records_path = args.result_dir / "requests.csv"
    blobs_path = args.result_dir / "blobs.csv"
    pool = load_manifest(args.blob_pool) if args.operation == "get" else []
    get_orders: dict[int, list[int]] = {}

    def get_permutation(cycle: int) -> list[int]:
        with lock:
            if cycle not in get_orders:
                order = list(range(len(pool)))
                random.Random(args.request_seed + cycle).shuffle(order)
                get_orders[cycle] = order
            return get_orders[cycle]
    lock = threading.Lock()
    start_event = threading.Event()
    next_index = 0
    attempted = successful = failed = byte_count = 0
    latencies: list[float] = []
    latency_nanoseconds: list[int] = []
    start_wall = now()
    start_mono = 0.0
    deadline = 0.0

    request_fields = [
        "request_index", "object_index", "mapping_key", "operation",
        "start_offset_seconds", "completion_offset_seconds", "latency_nanoseconds",
        "http_status", "success", "bytes", "blob_id", "partition_id", "error",
    ]
    blob_fields = [
        "object_index", "mapping_key", "payload_seed", "payload_sha256",
        "blob_id", "partition_id", "write_phase",
    ]
    request_stream = records_path.open("w", newline="", encoding="utf-8")
    blob_stream = blobs_path.open("w", newline="", encoding="utf-8")
    request_writer = csv.DictWriter(request_stream, fieldnames=request_fields)
    blob_writer = csv.DictWriter(blob_stream, fieldnames=blob_fields)
    request_writer.writeheader()
    blob_writer.writeheader()

    def claim() -> int | None:
        nonlocal next_index
        with lock:
            if stop_event.is_set():
                return None
            if args.count is not None and next_index >= args.count:
                return None
            if args.duration is not None and time.perf_counter() >= deadline:
                return None
            value = next_index
            next_index += 1
            return value

    def record(row: dict[str, object], blob: dict[str, object] | None,
               elapsed: float, ok: bool, transferred: int) -> None:
        nonlocal attempted, successful, failed, byte_count
        with lock:
            attempted += 1
            if ok:
                successful += 1
                latencies.append(elapsed)
                latency_nanoseconds.append(int(row["latency_nanoseconds"]))
                byte_count += transferred
            else:
                failed += 1
            request_writer.writerow(row)
            if blob:
                blob_writer.writerow(blob)
            if attempted % 1000 == 0:
                request_stream.flush()
                blob_stream.flush()
            if not ok and args.stop_on_failure:
                stop_event.set()

    def worker(worker_id: int) -> None:
        session = requests.Session()
        session.trust_env = False
        session.mount("http://", HTTPAdapter(
            pool_connections=1, pool_maxsize=1, max_retries=0))
        start_event.wait()
        while True:
            request_index = claim()
            if request_index is None:
                break
            request_start = time.perf_counter()
            request_start_ns = time.perf_counter_ns()
            status = 0
            error = ""
            blob_id = ""
            partition: int | str = ""
            mapping_key = ""
            transferred = 0
            blob_row = None
            if args.operation == "put":
                object_index = args.object_index_offset + request_index
            else:
                if args.get_order == "permutation":
                    cycle, offset = divmod(request_index, len(pool))
                    pool_index = get_permutation(cycle)[offset]
                else:
                    pool_index = splitmix64(
                        args.request_seed ^ request_index) % len(pool)
                selected = pool[pool_index]
                object_index = int(selected["object_index"])
                blob_id = selected["blob_id"]
            try:
                if args.operation == "put":
                    mapping_scope = args.mapping_scope or args.corpus_name
                    mapping_key = (
                        f"ambry-blast:{mapping_scope}:"
                        f"{args.payload_seed}:{object_index}")
                    payload = deterministic_payload(args.payload_seed, object_index)
                    payload_sha256 = hashlib.sha256(payload).hexdigest()
                    headers = {
                        "x-ambry-service-id": args.service_id,
                        "x-ambry-owner-id": args.owner_id,
                        "x-ambry-content-type": "application/octet-stream",
                        "x-ambry-partition-mapping-key": mapping_key,
                        "Content-Length": str(OBJECT_SIZE),
                    }
                    response = session.post(
                        args.url + "/", headers=headers, data=payload,
                        timeout=180)
                    status = response.status_code
                    blob_id = response.headers.get("Location", "")
                    ok = status == 201 and bool(blob_id)
                    if ok:
                        partition = parse_partition(blob_id)
                        transferred = OBJECT_SIZE
                        blob_row = {
                            "object_index": object_index, "blob_id": blob_id,
                            "partition_id": partition,
                            "payload_seed": args.payload_seed,
                            "mapping_key": mapping_key,
                            "payload_sha256": payload_sha256,
                            "write_phase": args.corpus_name,
                        }
                else:
                    response = session.get(
                        f"{args.url}/{blob_id.lstrip('/')}", timeout=180)
                    status = response.status_code
                    content = response.content
                    ok = status == 200 and len(content) == OBJECT_SIZE
                    transferred = len(content) if ok else 0
                    partition = int(selected["partition_id"])
                if not ok:
                    error = f"HTTP={status}"
            except Exception as exception:
                ok = False
                error = f"{type(exception).__name__}: {exception}"
            end_ns = time.perf_counter_ns()
            elapsed = (end_ns - request_start_ns) / 1_000_000_000
            row = {
                "request_index": request_index,
                "object_index": object_index,
                "mapping_key": mapping_key,
                "operation": args.operation.upper(),
                "start_offset_seconds": request_start - start_mono,
                "completion_offset_seconds": time.perf_counter() - start_mono,
                "latency_nanoseconds": end_ns - request_start_ns,
                "http_status": status, "success": str(ok).lower(),
                "bytes": transferred, "blob_id": blob_id,
                "partition_id": partition, "error": error,
            }
            record(row, blob_row, elapsed, ok, transferred)
        session.close()

    def handle_signal(_signum: int, _frame: object) -> None:
        stop_event.set()

    signal.signal(signal.SIGINT, handle_signal)
    signal.signal(signal.SIGTERM, handle_signal)
    stop_event.clear()
    with concurrent.futures.ThreadPoolExecutor(
            max_workers=args.concurrency) as executor:
        futures = [
            executor.submit(worker, worker_id)
            for worker_id in range(args.concurrency)
        ]
        start_mono = time.perf_counter()
        deadline = start_mono + args.duration if args.duration else 0.0
        start_event.set()
        for future in futures:
            future.result()
    elapsed_total = time.perf_counter() - start_mono
    request_stream.close()
    blob_stream.close()
    (args.result_dir / "latencies-nanoseconds.txt").write_text(
        "\n".join(str(value) for value in latency_nanoseconds) + "\n")
    summary = {
        "startedAt": start_wall, "endedAt": now(),
        "operation": args.operation, "concurrency": args.concurrency,
        "durationRequestedSeconds": args.duration,
        "countRequested": args.count, "actualElapsedSeconds": elapsed_total,
        "payloadSeed": args.payload_seed, "requestSeed": args.request_seed,
        "corpusName": args.corpus_name, "attemptedRequests": attempted,
        "successfulRequests": successful, "failedRequests": failed,
        "successRate": successful / attempted if attempted else 0,
        "requestsPerSecond": successful / elapsed_total,
        "logicalMiBPerSecond": byte_count / 1048576 / elapsed_total,
        "bytesTransferred": byte_count,
        "latency": latency_summary(latencies),
        "rawLatencyFormat": "integer nanoseconds per request in requests.csv",
        "stopSignalObserved": stop_event.is_set(),
        "stopOnFailure": args.stop_on_failure,
        "singlePhysicalClient": True,
    }
    (args.result_dir / "summary.json").write_text(
        json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary), flush=True)
    if failed and not args.allow_failures:
        raise SystemExit(f"{failed} requests failed")


def verify(args: argparse.Namespace) -> None:
    rows = load_manifest(args.blob_pool)
    count = min(args.sample_count, len(rows))
    selected_indexes: set[int] = set()
    cursor = 0
    while len(selected_indexes) < count:
        selected_indexes.add(splitmix64(args.sample_seed ^ cursor) % len(rows))
        cursor += 1
    selected = [rows[index] for index in sorted(selected_indexes)]
    layout = json.loads(args.partition_layout.read_text())
    partitions = {int(item["id"]): item for item in layout["partitions"]}
    output = []
    with requests.Session() as session:
        session.trust_env = False
        for sequence, row in enumerate(selected):
            blob_id = row["blob_id"]
            object_index = int(row["object_index"])
            payload_seed = int(row["payload_seed"])
            response = session.get(
                f"{args.url}/{blob_id.lstrip('/')}", timeout=180)
            expected = deterministic_payload(payload_seed, object_index)
            actual_partition = parse_partition(blob_id)
            partition = partitions[actual_partition]
            disks = {
                (replica["hostname"], int(replica["port"]))
                for replica in partition["replicas"]
            }
            ok = (
                response.status_code == 200
                and len(response.content) == OBJECT_SIZE
                and hashlib.sha256(response.content).digest()
                == hashlib.sha256(expected).digest()
                and len(partition["replicas"]) == 3
                and len(disks) == 3
            )
            output.append({
                "sample_sequence": sequence, "object_index": object_index,
                "blob_id": blob_id, "partition_id": actual_partition,
                "http_status": response.status_code,
                "expected_sha256": hashlib.sha256(expected).hexdigest(),
                "actual_sha256": hashlib.sha256(response.content).hexdigest(),
                "replica_count": len(partition["replicas"]),
                "distinct_disk_count": len(disks),
                "success": str(ok).lower(),
            })
            if not ok:
                raise RuntimeError(
                    f"Correctness failure at sample {sequence}: {output[-1]}")
    args.result_dir.mkdir(parents=True, exist_ok=True)
    with (args.result_dir / "correctness-samples.csv").open(
            "w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=output[0].keys())
        writer.writeheader()
        writer.writerows(output)
    result = {
        "status": "PASS", "sampleCount": len(output),
        "contentSha256Failures": 0, "replicaFailures": 0,
        "distinctDiskFailures": 0, "completedAt": now(),
    }
    (args.result_dir / "correctness-summary.json").write_text(
        json.dumps(result, indent=2) + "\n")
    print(json.dumps(result))


def main() -> None:
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command", required=True)
    load = subparsers.add_parser("load")
    load.add_argument("--operation", choices=("put", "get"), required=True)
    load.add_argument("--url", default=URL_DEFAULT)
    load.add_argument("--concurrency", type=int, default=16)
    group = load.add_mutually_exclusive_group(required=True)
    group.add_argument("--duration", type=int)
    group.add_argument("--count", type=int)
    group.add_argument("--until-signal", action="store_true")
    load.add_argument("--payload-seed", type=int, required=True)
    load.add_argument("--request-seed", type=int, default=0)
    load.add_argument("--corpus-name", required=True)
    load.add_argument("--mapping-scope")
    load.add_argument("--service-id", default="ambry-blast-experiment")
    load.add_argument("--owner-id", default="ambry-blast-workload")
    load.add_argument("--object-index-offset", type=int, default=0)
    load.add_argument("--blob-pool", type=Path)
    load.add_argument("--result-dir", type=Path, required=True)
    load.add_argument("--allow-failures", action="store_true")
    load.add_argument("--stop-on-failure", action="store_true")
    load.add_argument(
        "--get-order", choices=("hash-repeat", "permutation"),
        default="hash-repeat")
    verify_parser = subparsers.add_parser("verify")
    verify_parser.add_argument("--url", default=URL_DEFAULT)
    verify_parser.add_argument("--blob-pool", type=Path, required=True)
    verify_parser.add_argument("--sample-count", type=int, required=True)
    verify_parser.add_argument("--sample-seed", type=int, required=True)
    verify_parser.add_argument(
        "--partition-layout", type=Path,
        default=Path("/opt/ambry-blast/config/PartitionLayout.json"))
    verify_parser.add_argument("--result-dir", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "load":
        if args.operation == "get" and args.blob_pool is None:
            parser.error("GET requires --blob-pool")
        run_load(args)
    else:
        verify(args)


if __name__ == "__main__":
    main()
