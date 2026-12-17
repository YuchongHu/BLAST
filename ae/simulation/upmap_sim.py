"""Offline mgr-balancer upmap convergence simulation (Paper Fig. 4 proxy).

Uses this fork's compiled osdmaptool and crushtool to build 4-OSD/host CRUSH
maps at 32/48/64/128/256 OSDs (RF=3, host failure domain), run upmap
optimization at deviation=5 (Ceph default) and deviation=1, and report
initial/final PG-copy imbalance, upmap remapping count, and optimizer time.

Note: Offline osdmaptool measures PG-level planning and residual PG-count
imbalance, not live Ceph OSD data-migration wall time or foreground I/O impact.
"""
import argparse
import csv
import math
import os
from pathlib import Path
import re
import statistics
import subprocess
import tempfile
import time

SCALES = (
    (32, 1024),
    (48, 1536),
    (64, 2048),
    (128, 4096),
    (256, 8192),
)


def make_crush_text(osds: int) -> str:
    hosts = osds // 4
    lines = [
        "# begin crush map",
        "tunable choose_local_tries 0",
        "tunable choose_local_fallback_tries 0",
        "tunable choose_total_tries 50",
        "tunable chooseleaf_descend_once 1",
        "tunable chooseleaf_vary_r 1",
        "tunable chooseleaf_stable 1",
        "tunable straw_calc_version 1",
        "tunable allowed_bucket_algs 54",
        "",
        "# devices",
    ]
    for i in range(osds):
        lines.append(f"device {i} osd.{i}")
    lines += [
        "",
        "# types",
        "type 0 osd",
        "type 1 host",
        "type 2 root",
        "",
        "# buckets",
    ]
    for h in range(hosts):
        lines += [
            f"host host{h} {{",
            f"\tid {-2 - h}",
            "\talg straw2",
            "\thash 0",
        ]
        for j in range(4):
            lines.append(f"\titem osd.{4 * h + j} weight 1.000")
        lines.append("}")
    lines += [
        "root default {",
        "\tid -1",
        "\talg straw2",
        "\thash 0",
    ]
    for h in range(hosts):
        lines.append(f"\titem host{h} weight 4.000")
    lines += [
        "}",
        "",
        "# rules",
        "rule replicated_rule {",
        "\tid 0",
        "\ttype replicated",
        "\tstep take default",
        "\tstep chooseleaf firstn 0 type host",
        "\tstep emit",
        "}",
        "# end crush map",
    ]
    return "\n".join(lines) + "\n"


def parse_pg_dump(text: str, osds: int):
    counts = [0] * osds
    pgs = 0
    for line in text.splitlines():
        m = re.match(r"^\s*\d+\.[0-9a-f]+\s+\[([0-9,]+)\]", line)
        if not m:
            continue
        acting = [int(x) for x in m.group(1).split(",")]
        if len(acting) != 3 or len(set(x // 4 for x in acting)) != 3:
            raise ValueError(f"host failure domain violation: {line}")
        for o in acting:
            counts[o] += 1
        pgs += 1
    if pgs == 0:
        raise ValueError("no PGs parsed from osdmaptool dump")
    mean_c = statistics.mean(counts)
    imbal = 100.0 * (max(counts) / mean_c - 1.0)
    max_dev = max(abs(c - mean_c) for c in counts)
    return pgs, counts, imbal, max_dev


def run_one(build: Path, osds: int, pgs: int, deviation: int):
    env = dict(os.environ, LD_LIBRARY_PATH=f"{build / 'lib'}:{os.environ.get('LD_LIBRARY_PATH', '')}")
    osdmaptool = str(build / "bin/osdmaptool")
    crushtool = str(build / "bin/crushtool")
    # Default pool pg_num with --createsimple is osds * 2^pg_bits when pg_num is power-of-2;
    # for 48 OSDs / 1024 PGs use --pool + --pg_num via --test-map-pgs, or create pool explicitly.
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        crush_txt = tmp / "crush.txt"
        crush_bin = tmp / "crush.bin"
        omap = tmp / "osdmap"
        upmap_out = tmp / "upmap.cmds"
        crush_txt.write_text(make_crush_text(osds), encoding="utf-8")
        subprocess.run([crushtool, "-c", str(crush_txt), "-o", str(crush_bin)],
                       env=env, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        pg_bits = 5  # osds * 32 PGs (96 PG copies/OSD)
        subprocess.run(
            [osdmaptool, "--createsimple", str(osds), "--with-default-pool",
             "--pg-bits", str(pg_bits), "--pgp-bits", str(pg_bits),
             "--clobber", str(omap)],
            env=env, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        subprocess.run(
            [osdmaptool, "--import-crush", str(crush_bin), str(omap)],
            env=env, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        before_txt = subprocess.check_output(
            [osdmaptool, "--mark-up-in", "--test-map-pgs-dump", "--pool", "1", str(omap)],
            env=env, text=True, stderr=subprocess.DEVNULL,
        )
        actual_pgs, before_cnt, before_imbal, before_dev = parse_pg_dump(before_txt, osds)
        if actual_pgs != pgs:
            raise ValueError(f"expected {pgs} PGs for {osds} OSDs, got {actual_pgs}")

        t0 = time.monotonic()
        proc = subprocess.run(
            [osdmaptool, "--mark-up-in", "--upmap", str(upmap_out), "--upmap-active",
             "--upmap-deviation", str(deviation), "--upmap-max", "100000",
             "--upmap-pool", "rbd", "--save", str(omap)],
            env=env, text=True, capture_output=True, check=True,
        )
        elapsed_s = time.monotonic() - t0
        plan_lines = [l for l in upmap_out.read_text(encoding="utf-8").splitlines()
                      if l.strip().startswith("ceph osd pg-upmap-items")]
        # Parse optimization iterations reported by --upmap-active
        rounds = len(re.findall(r"total upmap items", proc.stdout + proc.stderr)) or 1

        after_txt = subprocess.check_output(
            [osdmaptool, "--mark-up-in", "--test-map-pgs-dump", "--pool", "1", str(omap)],
            env=env, text=True, stderr=subprocess.DEVNULL,
        )
        after_pgs, after_cnt, after_imbal, after_dev = parse_pg_dump(after_txt, osds)
        if after_pgs != pgs:
            raise ValueError("PG count changed after upmap")
        return dict(
            osds=osds,
            pgs=pgs,
            deviation=deviation,
            initial_pg_imbalance_pct=before_imbal,
            final_pg_imbalance_pct=after_imbal,
            initial_max_dev=before_dev,
            final_max_dev=after_dev,
            upmap_entries=len(plan_lines),
            plan_rounds=rounds,
            plan_seconds=elapsed_s,
            min_pgs_after=min(after_cnt),
            max_pgs_after=max(after_cnt),
        )


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--build", type=Path, required=True, help="Ceph build directory with osdmaptool and crushtool")
    cli.add_argument("--out", type=Path, required=True, help="New output directory")
    cli.add_argument("--deviations", type=int, nargs="+", default=[5, 1])
    args = cli.parse_args()
    if args.out.exists():
        cli.error(f"output directory already exists: {args.out}")
    args.out.mkdir(parents=True)
    rows = []
    for dev in args.deviations:
        for osds, pgs in SCALES:
            row = run_one(args.build.resolve(), osds, pgs, dev)
            rows.append(row)
            print(
                f"dev={dev} {osds:3d} OSDs / {pgs:4d} PGs: "
                f"PG imbal {row['initial_pg_imbalance_pct']:.2f}% -> {row['final_pg_imbalance_pct']:.2f}% "
                f"(entries={row['upmap_entries']}, plan={row['plan_seconds']:.3f}s)",
                flush=True,
            )
    with (args.out / "upmap.csv").open("x", newline="", encoding="utf-8") as fp:
        w = csv.DictWriter(fp, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(f"Wrote {args.out / 'upmap.csv'}")


if __name__ == "__main__":
    main()
