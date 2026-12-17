"""EC(4,2) (Fig. 6) and IBM variable-sized object (Fig. 16) placement simulations.

Uses the fork's unmodified C++ solver, sampler, scoring hash, and python-crush.
"""
import argparse
from array import array
import csv
from hashlib import sha256
import json
import math
from pathlib import Path
import random
import statistics
import subprocess
import sys
import sysconfig

HERE = Path(__file__).resolve().parent
FIELDS = (
    "profile method osds pgs r k pool d auto_d capacity_gib stop_pct objects "
    "logical_bytes peak_pct imbalance_pct ns_per_object iterations residual layout_sha256 size_source"
).split()


def make_layout(m: int, n: int, r: int, pool: int, ec: bool):
    from crush import Crush, LibCrush
    hosts = [
        dict(type="host", name=f"host{h}", id=-2 - h,
             children=[dict(id=i, name=str(i), weight=1) for i in range(4 * h, 4 * h + 4)])
        for h in range(m // 4)
    ]
    rule_step = ["chooseleaf", "indep" if ec else "firstn", 0, "type", "host"]
    c = Crush()
    c.parse(dict(
        types=[dict(type_id=2, name="root"), dict(type_id=1, name="host")],
        trees=[dict(type="root", name="default", id=-1, children=hosts)],
        rules={"rule": [["take", "default"], rule_step, ["emit"]]},
    ))
    hashes = LibCrush().ceph_pool_pps(pool, n, n)
    rows = array("i")
    for pg in range(n):
        ids = c.map(rule="rule", value=hashes[f"{pool}.{pg:x}"], replication_count=r)
        if len(ids) != r or None in ids or len(set(i // 4 for i in ids)) != r:
            raise ValueError(f"invalid CRUSH placement at PG {pg}: {ids}")
        rows.extend(ids)
    return rows


def load_sizes(ibm_csv: Path = None):
    if ibm_csv is not None:
        sizes = []
        with ibm_csv.open(newline="", encoding="utf-8") as fp:
            for row in csv.DictReader(fp):
                s = int(row["size_bytes"])
                if not 0 < s <= (4 << 20):
                    raise ValueError(f"bad size_bytes: {s}")
                sizes.append(s)
        if not sizes:
            raise ValueError("empty IBM CSV")
        return sizes, f"ibm-csv:{ibm_csv.name}:{len(sizes)}"
    # Deterministic synthetic variable-size fallback matching IBM Docker Registry 4.4% <4 MiB tail byte share.
    rng = random.Random(20260916)
    sizes = []
    for _ in range(10000):
        if rng.random() < 0.16:
            sizes.append(rng.randint(4096, (4 << 20) - 4096))
        else:
            sizes.append(4 << 20)
    return sizes, "synthetic-ibm-4.4pct-tail"


def imbalance(vals):
    return 100.0 * (max(vals) / statistics.mean(vals) - 1.0)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--build", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--profile", choices=["ec42", "variable"], required=True)
    cli.add_argument("--pool", type=int, default=3)
    cli.add_argument("--capacity-gib", type=int, default=32)
    cli.add_argument("--ibm", type=Path, help="Optional IBM backend_objects.csv for variable profile")
    args = cli.parse_args()
    if args.out.exists():
        cli.error(f"output directory already exists: {args.out}")
    build = args.build.resolve()
    suffix = sysconfig.get_config_var("EXT_SUFFIX")
    if any(not (build / f).is_file() for f in ("placement_ext", "crush/__init__.py", "crush/libcrush" + suffix)):
        cli.error("incomplete simulation build; re-run ./ae/run.sh build-sim")
    sys.path.insert(0, str(build))

    ec = args.profile == "ec42"
    r, k = (6, 4) if ec else (3, 1)
    sizes, size_source = ([], "fixed-4MiB") if ec else load_sizes(args.ibm)
    sizes_line = " ".join(map(str, sizes)) if sizes else ""
    scales = ((32, 1024), (48, 1024), (64, 2048))
    stop = 85
    cap_bytes = args.capacity_gib << 30

    args.out.mkdir(parents=True)
    with (args.out / "results.csv").open("x", newline="", encoding="utf-8") as fp:
        writer = csv.DictWriter(fp, fieldnames=FIELDS)
        writer.writeheader()
        for m, n in scales:
            rows = make_layout(m, n, r, args.pool, ec=ec)
            digest = sha256(rows).hexdigest()
            layout_line = " ".join(map(str, rows))
            for method, d in (("ceph", 0), ("full", n), ("d", 7)):
                header = f"{m} {n} {r} {k} {d} {stop} {args.capacity_gib} {len(sizes)}"
                payload = f"{header}\n{layout_line}\n{sizes_line}\n"
                proc = subprocess.run([build / "placement_ext"], input=payload, text=True,
                                      stdout=subprocess.PIPE, check=True)
                lines = proc.stdout.splitlines()
                objects, logical_bytes, ns_obj, iters, residual, auto_d = lines[0].split()
                load_bytes = [int(x) for x in lines[1].split()]
                pg_counts = [int(x) for x in lines[2].split()]
                weights = [float(x) for x in lines[3].split()] if d else []
                if len(load_bytes) != m or sum(pg_counts) != int(objects):
                    raise ValueError("accounting mismatch")
                utils = [100.0 * b / cap_bytes for b in load_bytes]
                imbal = imbalance(utils)
                peak = max(utils)
                tag = f"{args.profile}-{m}-{n}-{method}-{d}"
                (args.out / f"{tag}.json").write_text(
                    json.dumps(dict(load_bytes=load_bytes, pg_counts=pg_counts,
                                    weights=weights, layout_sha256=digest)) + "\n",
                    encoding="utf-8",
                )
                writer.writerow(dict(
                    profile=args.profile, method=method, osds=m, pgs=n, r=r, k=k,
                    pool=args.pool, d=d, auto_d=auto_d, capacity_gib=args.capacity_gib,
                    stop_pct=stop, objects=objects, logical_bytes=logical_bytes,
                    peak_pct=peak, imbalance_pct=imbal, ns_per_object=ns_obj,
                    iterations=iters, residual=residual, layout_sha256=digest,
                    size_source=size_source,
                ))
                fp.flush()
                print(f"{tag}  {objects} objects  imbalance {imbal:.3f}%  peak {peak:.2f}%  "
                      f"fill {float(ns_obj):.1f} ns/obj", flush=True)
    print(f"Verified {args.profile} simulation in {args.out}")


if __name__ == "__main__":
    main()
