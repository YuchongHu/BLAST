"""Paired BLAST and baseline placement experiments, without a running Ceph cluster."""
import argparse
from array import array
import csv
from hashlib import sha256
import json
import math
from pathlib import Path
import statistics
import subprocess
import sys
import sysconfig

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SCALES = ((40, 1024), (80, 2048), (160, 4096), (320, 8192), (640, 16384),
          (1280, 32768), (2560, 65536), (5120, 131072), (7200, 262144))
FIELDS = ("profile axis method osds pgs pool d auto_d capacity_gib stop_pct objects "
          "peak_pct imbalance_pct ns_per_object iterations residual layout_sha256 "
          "old_objects post_remap_imbalance_pct").split()


def layout(m, n, pool, heterogeneous=False):
    # Host failure domain (4 OSDs/host) with Ceph pool PG hashing; independent of
    # NumPy, SciPy, and external solver dependencies.
    from crush import Crush, LibCrush
    # Failure rows have 62/63 active devices out of the original 64. Mark
    # the last OSD(s) out without renumbering any surviving disk or host.
    provisioned = ((m+3)//4)*4
    out = {str(i): 0.0 for i in range(m, provisioned)}
    hosts = [dict(type="host", name=f"host{h}", id=-2-h,
                  children=[dict(id=i, name=str(i), weight=1+i%4 if heterogeneous else 1)
                            for i in range(4*h, 4*h+4)])
             for h in range(provisioned//4)]
    c = Crush()
    c.parse(dict(types=[dict(type_id=2, name="root"), dict(type_id=1, name="host")],
                 trees=[dict(type="root", name="default", id=-1, children=hosts)],
                 rules={"rep": [["take", "default"],
                                ["chooseleaf", "firstn", 0, "type", "host"], ["emit"]]}))
    hashes = LibCrush().ceph_pool_pps(pool, n, n)
    rows = array("i")
    for pg in range(n):
        ids = c.map(rule="rep", value=hashes[f"{pool}.{pg:x}"], replication_count=3, weights=out)
        if (len(ids) != 3 or None in ids or len(set(i//4 for i in ids)) != 3
                or any(i < 0 or i >= m for i in ids)):
            raise ValueError(f"invalid CRUSH placement at PG {pg}")
        rows.extend(ids)
    if rows.itemsize != 4 or sys.byteorder != "little":
        raise RuntimeError("layout checksums require a little-endian host with 32-bit int")
    return rows


def settings(profile):
    if profile == "sweep":
        for m, n in SCALES:
            yield "osds", m, n, [("ceph", 0)]
        for m in (80, 160, 320):
            for power in (12, 14, 16):
                yield "pgs", m, 2**power, [("ceph", 0)]
    elif profile == "d":
        yield "d", 32, 1024, [("d", d) for d in (1, 2, 4, 7, 10, 20, 50, 100, 200, 500)]
    elif profile == "dynamic":
        for m in (36, 64):
            yield "expansion", m, 1024, [("static", 7), ("compensated", 7)]
    elif profile == "failure":
        for m in (63, 62):
            yield "failure", m, 2048, [("static", 7), ("compensated", 7)]
    elif profile == "heterogeneous":
        for m, n in ((32, 1024), (48, 1024), (64, 2048)):
            yield "heterogeneous", m, n, [("ceph", 0), ("full", n), ("d", 7)]
    elif profile == "cern":
        yield "osds", 7200, 262144, [("ceph", 0), ("d", 15)]
    else:
        yield "paired", 32, 1024, [("ceph", 0), ("full", 1024), ("d", 7)]


def imbalance(load):
    return 100 * (max(load) / statistics.mean(load) - 1)


def simulate(args):
    stop = 100 if args.profile in ("sweep", "cern") else 85
    cap = 256 * args.capacity_gib
    heterogeneous = args.profile == "heterogeneous"
    old_m = {"dynamic": 32, "failure": 64}.get(args.profile, 0)
    old_layout = layout(old_m, old_m*32, args.pool) if old_m else []
    with (args.out / "results.csv").open("x", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS)
        writer.writeheader()
        for axis, m, n, cases in settings(args.profile):
            rows = layout(m, n, args.pool, heterogeneous)
            caps = [cap*(1+i%4 if heterogeneous else 1) for i in range(m)]
            limits = [math.ceil(c*stop/100) for c in caps]
            data = " ".join(map(str, rows)) + "\n" + " ".join(map(str, old_layout))
            digest = sha256(rows).hexdigest()
            prior = None
            for method, d in cases:
                mode = 2 if heterogeneous else int(method == "compensated")
                params = f"{m} {n} {d} {stop} {args.capacity_gib} {old_m} {mode}"
                result = subprocess.run([args.build / "placement"], text=True, stdout=subprocess.PIPE,
                                        input=params + "\n" + data, check=True)
                lines = result.stdout.splitlines()
                count, ns, iterations, residual, auto_d, old = lines[0].split()
                load, pgs, before, old_pgs = [list(map(int, lines[i].split())) for i in (1, 2, 4, 5)]
                weights = list(map(float, lines[3].split()))
                if (len(load) != m or sum(load) != int(count)*3 or sum(pgs) != int(count)
                        or len(pgs) != n or max(x-y for x, y in zip(load, limits)) != 0
                        or len(weights) != (n if d else 0)):
                    raise ValueError("incorrect object, replica or peak accounting")
                check = [0]*m
                for i, osd in enumerate(rows):
                    check[osd] += pgs[i//3]
                if check != load:
                    raise ValueError("PG counts do not match OSD loads")
                if old_m:
                    if (sum(old_pgs) != int(old) or sum(before) != 3*int(old)
                            or any(a > b for a, b in zip(old_pgs, pgs))
                            or (prior is not None and prior != (old_pgs, before))):
                        raise ValueError("inconsistent prefill or remapped counts")
                    prior = old_pgs, before
                utilization = [x/y for x, y in zip(load, caps)]
                details = dict(load=load, pg_counts=pgs, weights=weights, capacity_in_replicas=caps,
                               old_pg_counts=old_pgs, post_remap_load=before if old_m else [],
                               old_layout_sha256=sha256(old_layout).hexdigest() if old_m else None)
                tag = f"{axis}-{m}-{n}-{method}-{d}"
                (args.out / f"{tag}.json").write_text(json.dumps(details) + "\n")
                writer.writerow(dict(profile=args.profile, axis=axis, method=method, osds=m, pgs=n,
                                     pool=args.pool, d=d, auto_d=auto_d, capacity_gib=args.capacity_gib,
                                     stop_pct=stop, objects=count, peak_pct=max(utilization)*100,
                                     imbalance_pct=imbalance(utilization), ns_per_object=ns,
                                     iterations=iterations, residual=residual, layout_sha256=digest,
                                     old_objects=old, post_remap_imbalance_pct=imbalance(before) if old_m else ""))
                stream.flush()
                print(f"{tag}  {count} objects  imbalance {imbalance(utilization):.3f}%  "
                      f"fill loop {float(ns):.1f} ns/new object", flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--build", type=Path, required=True, help="output of build.py for this Python")
    cli.add_argument("--out", type=Path, required=True, help="a new directory")
    cli.add_argument("--profile", choices=["paired", "sweep", "d", "dynamic", "failure",
                                           "heterogeneous", "cern"],
                     default="paired")
    cli.add_argument("--pool", type=int, default=3, help="pool id used in PG hashing")
    cli.add_argument("--capacity-gib", type=int, default=32, help="GiB per modeled OSD")
    args = cli.parse_args()
    if args.out.exists() or args.out.is_symlink():
        cli.error("choose a new --out directory to preserve previous results")
    if not 1 <= args.pool < 2**31 or not 1 <= args.capacity_gib <= 4096:
        cli.error("require pool in 1..2147483647 and capacity in 1..4096 GiB")
    args.build = args.build.resolve()
    suffix = sysconfig.get_config_var("EXT_SUFFIX")
    required = ["placement", "crush/__init__.py", "crush/libcrush" + suffix]
    if any(not (args.build / f).is_file() for f in required):
        cli.error("incomplete --build or Python ABI mismatch")
    sys.path.insert(0, str(args.build))
    sys.dont_write_bytecode = True
    args.out.mkdir(parents=True)
    simulate(args)
    print(f"Verified placement simulation in {args.out}")


if __name__ == "__main__":
    main()
