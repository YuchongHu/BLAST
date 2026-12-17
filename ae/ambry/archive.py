#!/usr/bin/env python3
"""Check and tabulate the archived single-round HTTP summaries, without running I/O."""

import argparse
import csv
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "ambry/blast-experiments/results/core-disk-domain"
MODES = ("native", "blast-full", "blast-d7", "blast-d20")


def records():
    rows = {}
    for path in sorted(ROOT.glob("*/*/result.json")):
        batch = json.loads(path.read_text())
        audit = json.loads(path.with_name("CONTROL_VARIABLE_AUDIT.json").read_text())
        if batch["status"] != "COMPLETE_VALID" or audit["status"] != "PASS":
            raise ValueError(f"Unvalidated archive: {path}")
        for cell in batch["results"].values():
            mode = cell["selectorMode"]
            placement = cell["placement"]
            disks = placement["diskCount"]
            key = (disks, mode)
            if key in rows or cell["status"] != "VALID":
                raise ValueError(f"Unexpected or duplicate cell: {key}")
            imbalance = (placement["maximumBytes"] / placement["meanBytes"] - 1) * 100
            if not math.isclose(imbalance, placement["lambdaPercent"], abs_tol=1e-9):
                raise ValueError(f"Disk imbalance mismatch: {key}")
            row = dict(source=path.relative_to(ROOT), disks=disks, mode=mode,
                       layout_fingerprint=audit["layoutFingerprints"][0], lambda_percent=imbalance)
            for op in ("put", "get"):
                phase = cell[op]
                iops = phase["successful"] / phase["actualWallSeconds"]
                if (phase["failed"] or phase["successful"] != batch[op + "CountPerCell"]
                        or not math.isclose(iops, phase["iops"], rel_tol=1e-9)):
                    raise ValueError(f"Request count or IOPS mismatch: {key}, {op}")
                row[op + "_iops"] = iops
                row[op + "_p99_ms"] = phase["latency"]["p99Milliseconds"]
            rows[key] = row
    expected = [(n, mode) for n in (32, 48, 64) for mode in MODES]
    if set(rows) != set(expected):
        raise ValueError("Expected all twelve scale/mode cells")
    return [rows[key] for key in expected]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new CSV file")
    args = parser.parse_args()
    data = records()
    with args.output.open("x", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(data[0]))
        writer.writeheader()
        writer.writerows(data)
    print(f"Checked 12 archived HTTP cells. Copied aggregate p99. No new I/O run. See {args.output}")
