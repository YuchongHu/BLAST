#!/usr/bin/env python3
"""Plan one HTTP phase on one of the four clients. Only --execute starts local requests."""

import argparse
import csv
import json
from pathlib import Path
import shlex
import socket
import subprocess
import sys

TOOLS = Path(__file__).resolve().parents[2] / "ambry/blast-experiments"
DEPLOY = Path("/opt/ambry-blast")


def phase(args):
    profile = json.loads(args.profile.read_text())
    if (profile["clientCount"], profile["clientProcesses"], profile["frontendsPerClient"],
            profile["concurrencyPerProcess"], profile["objectBytes"]) != (4, 16, 4, 4, 4194304):
        raise ValueError("Expected four clients with four frontends each and 4 MiB payloads")
    if profile["putCount"] != profile["getCount"] or profile["putCount"] < 16:
        raise ValueError("Expected a fixed, equal PUT and GET count")
    name = f"client{args.client:02d}"
    prefix = args.output / profile["profileId"] / args.mode / name
    destination = prefix / args.op
    if args.execute:
        if socket.gethostname().split(".")[0] != name:
            raise ValueError(f"Run this phase on {name}")
        if (DEPLOY / "run/current-mode").read_text().strip() != args.mode:
            raise ValueError("Check the deployed selector mode")
        if json.loads((DEPLOY / "config/manifest.json").read_text())["profile"] != profile:
            raise ValueError("The deployed profile differs from the local profile")
        destination.mkdir(parents=True, exist_ok=False)

    commands = []
    base, remainder = divmod(profile["putCount"], 16)
    for local in range(4):
        index = (args.client - 1) * 4 + local
        count = base + (index < remainder)
        start = base * index + min(index, remainder)
        command = [
            sys.executable, str(TOOLS / "workload/formal_client.py"), "load", "--operation", args.op,
            "--url", f"http://127.0.0.1:{1274 + local}", "--concurrency", "4", "--count", str(count),
            "--payload-seed", str(10_000_000 + index), "--request-seed", str(20_000_000 + index),
            "--corpus-name", f'{profile["profileId"]}-{args.mode}', "--stop-on-failure",
            "--result-dir", str(destination / str(index)),
        ]
        if args.op == "put":
            command.extend(["--mapping-scope", profile["profileId"], "--object-index-offset", str(start)])
        else:
            shard = destination / f"pool-{index}.csv"
            if args.execute:
                # Normalize completion order before the client applies a seeded permutation.
                with (prefix / "put" / str(index) / "blobs.csv").open(newline="") as source:
                    manifest = sorted(csv.DictReader(source), key=lambda row: int(row["object_index"]))
                if ([int(row["object_index"]) for row in manifest] != list(range(start, start + count))
                        or len({row["blob_id"] for row in manifest}) != count):
                    raise ValueError(f"Invalid PUT corpus for process {index}")
                with shard.open("x", newline="") as output:
                    writer = csv.DictWriter(output, fieldnames=list(manifest[0]))
                    writer.writeheader()
                    writer.writerows(manifest)
            command.extend(["--get-order", "permutation", "--blob-pool", str(shard)])
        commands.append(command)

    for command in commands:
        print(shlex.join(command), flush=True)
    if args.execute:
        processes = [subprocess.Popen(command) for command in commands]
        codes = [process.wait() for process in processes]
        if any(codes):
            raise SystemExit(f"Invalid phase, client process exit codes {codes}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", type=Path)
    parser.add_argument("mode", choices=["native", "blast-full", "blast-d7", "blast-d20"])
    parser.add_argument("client", type=int, choices=range(1, 5))
    parser.add_argument("op", choices=["put", "get"])
    parser.add_argument("output", type=Path)
    parser.add_argument("--execute", action="store_true", help="issue requests against local test Frontends")
    phase(parser.parse_args())
