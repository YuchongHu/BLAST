"""Cloud experiment runners for Exp #1 (balance), #5 (EBS trace), #8 (failure), #9 (expansion).

Dry-run by default. Live execution requires --execute, pinned cluster FSID,
pinned librados/librbd SHA-256 digests, and --write-scratch <exact-inventory-tag>.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shlex
import statistics
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ae.cloud.deploy import SSH_BASE
from ae.cloud.ops import balance_snapshot
from ae.cloud.run import collect as run_io_collect, plan as build_plan, remote, require, save


def balance_plan(p, target_peak_pct=85.0, batch_gib=8):
    require(10.0 <= target_peak_pct <= 95.0, "target_peak_pct out of range")
    require(1 <= batch_gib <= 256, "batch_gib out of range")
    c = p["config"]
    base = p["base"]
    clients = c["clients"]
    batch_bytes = batch_gib << 30
    return dict(
        experiment="exp01-balance",
        mode=c["mode"],
        layout=c["layout"],
        osds=p["osds"],
        pgs=c["pgs"],
        pool=base["data"],
        meta=base["meta"],
        target_peak_pct=target_peak_pct,
        batch_gib_per_client=batch_gib,
        batch_bytes_per_client=batch_bytes,
        clients=clients,
        images={h: p["jobs"][h]["image"] for h in clients},
    )


def run_balance(p, out_dir, target_peak_pct, batch_gib):
    c = p["config"]
    require(bool(c["fsid"]) and all(c["libraries"].values()), "pin FSID and library digests")
    bp = balance_plan(p, target_peak_pct, batch_gib)
    out_dir.mkdir(mode=0o700, parents=True)
    save(out_dir / "plan.json", bp)

    # Verify client fio library pinning before writing
    for h in c["clients"]:
        chk = remote(h, dict(p["jobs"][h], op="check"))
        save(out_dir / f"check-{h}.json", chk)

    batch_idx = 0
    history = []
    offset_bytes = 0
    while True:
        snap = balance_snapshot(p, out_dir / f"snap-{batch_idx:04d}")
        history.append(dict(batch=batch_idx, offset_bytes=offset_bytes, **snap))
        if snap["peak_util_pct"] >= target_peak_pct:
            break
        batch_bytes = batch_gib << 30
        def write_batch(h):
            job = p["jobs"][h]
            argv = [
                "fio", "--name=fill", "--ioengine=rbd",
                f"--pool={job['meta']}", f"--rbdname={job['image']}",
                "--rw=write", "--bs=4M", "--iodepth=64", "--numjobs=1",
                f"--offset={offset_bytes}", f"--size={batch_bytes}",
                "--output-format=json",
            ]
            res = remote(h, dict(job, op="io", argv=argv, seconds=600, at=int(time.time()) + 10))
            save(out_dir / f"batch-{batch_idx:04d}-{h}.json", res)
            return res
        with ThreadPoolExecutor(max_workers=len(c["clients"])) as pool:
            list(pool.map(write_batch, c["clients"]))
        offset_bytes += batch_bytes
        batch_idx += 1

    final = history[-1]
    summary = dict(
        experiment="exp01-balance",
        batches=batch_idx,
        target_peak_pct=target_peak_pct,
        final_peak_pct=final["peak_util_pct"],
        overshoot_pct=final["peak_util_pct"] - target_peak_pct,
        final_imbalance_pct=final["imbalance_pct"],
        active_d=final["active_d"],
        weight_versions=final["weight_versions"],
        history=history,
    )
    save(out_dir / "summary.json", summary)
    return summary


def failure_plan(p, victims):
    require(1 <= len(victims) <= 2 and len(set(victims)) == len(victims)
            and all(0 <= v < p["osds"] for v in victims),
            "supply 1 or 2 valid distinct OSD IDs")
    prefix = p['config']['prefix']
    ceph = f"{prefix}/bin/ceph"
    fsid = p["config"]["fsid"] or "<PINNED_FSID>"
    cmds = [
        f"export PATH={shlex.quote(prefix + '/bin')}:/usr/sbin:/usr/bin:/sbin:/bin",
        f"export LD_LIBRARY_PATH={shlex.quote(prefix + '/lib')}",
        f"export PYTHONPATH={shlex.quote(prefix + '/python')}",
        "export CEPH_CONF=/etc/ceph/ceph.conf PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1",
        f"test \"$({ceph} fsid)\" = {shlex.quote(fsid)}",
        *[f"{ceph} osd out {v}" for v in victims],
        f"# Verify MON published new weight version and record recovery telemetry via ae/cloud/run.py io",
        f"{ceph} osd dump -f json | jq --arg p {shlex.quote(p['base']['data'])} '.pools[] | select(.pool_name==$p) | .pg_weight_versions'",
    ]
    return dict(experiment="exp08-failure", coordinator=p["coordinator"],
                victims=victims, pool=p["base"]["data"], commands=cmds)


def expansion_plan(p, add_hosts, devices):
    require(len(add_hosts) >= 1 and len(devices) == 4,
            "supply >=1 new storage host and 4 blank devices per host")
    coord = p["coordinator"]
    prefix = p["config"]["prefix"]
    start_id = p["osds"]
    items = []
    cur = start_id
    for h in add_hosts:
        for dev in devices:
            items.append(dict(host=h, osd_id=cur, device=dev))
            cur += 1
    return dict(
        experiment="exp09-expansion",
        coordinator=coord,
        old_osds=start_id,
        new_osds=cur,
        pool=p["base"]["data"],
        prefix=prefix,
        add_osds=items,
        verify_cmd=(
            f"{prefix}/bin/ceph osd dump -f json | "
            f"jq --arg p {shlex.quote(p['base']['data'])} "
            "'.pools[] | select(.pool_name==$p) | .pg_weight_versions'"
        ),
    )


def trace_plan(p, handoff_dir: Path):
    c = p["config"]
    base = p["base"]
    prefix = c["prefix"]
    clients = c["clients"]
    manifest = handoff_dir / "data/scaled/scaled24/manifest.json"
    images = [f"{base['data']}-ebs-{i:02d}" for i in range(24)]
    shards = {h: [images[i] for i in range(idx, 24, len(clients))]
              for idx, h in enumerate(clients)}
    return dict(
        experiment="exp05-alibaba-ebs",
        pool=base["data"],
        meta=base["meta"],
        manifest=str(manifest),
        replay_bin=f"{prefix}/bin/blast-ceph-replay",
        merge_bin=f"{prefix}/bin/blast-latency-merge",
        image_count=24,
        client_shards=shards,
        steps=[
            f"1. Verify manifest via ./ae/run.sh trace --ebs {handoff_dir}",
            f"2. Create 24 RBD images (4 MiB objects, --data-pool {base['data']}) in {base['meta']}",
            f"3. Run {prefix}/bin/blast-ceph-replay prefill on each client shard",
            f"4. Synchronize and run {prefix}/bin/blast-ceph-replay replay across all {len(clients)} clients while sampling ceph osd df",
            f"5. Merge raw latency histograms with {prefix}/bin/blast-latency-merge",
        ],
    )


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="cmd", required=True)

    p_bal = sub.add_parser("balance", help="Exp #1: fill to 85% peak OSD utilization and measure imbalance")
    p_bal.add_argument("inventory", type=Path)
    p_bal.add_argument("--out", type=Path)
    p_bal.add_argument("--target-peak", type=float, default=85.0)
    p_bal.add_argument("--batch-gib", type=int, default=8)
    p_bal.add_argument("--execute", action="store_true")
    p_bal.add_argument("--write-scratch", help="Must match inventory tag")

    p_fail = sub.add_parser("failure", help="Exp #8: controlled 1- or 2-OSD failure workflow")
    p_fail.add_argument("inventory", type=Path)
    p_fail.add_argument("--victims", type=int, nargs="+", required=True)
    p_fail.add_argument("--out", type=Path)
    p_fail.add_argument("--execute", action="store_true")
    p_fail.add_argument("--write-scratch", help="Must match inventory tag")

    p_exp = sub.add_parser("expansion", help="Exp #9: controlled cluster expansion workflow")
    p_exp.add_argument("inventory", type=Path)
    p_exp.add_argument("--add-hosts", nargs="+", required=True)
    p_exp.add_argument("--devices", nargs=4, required=True)

    p_tr = sub.add_parser("trace", help="Exp #5: Alibaba EBS scaled24 replay workflow")
    p_tr.add_argument("inventory", type=Path)
    p_tr.add_argument("--handoff", type=Path, required=True)

    args = cli.parse_args()
    p = build_plan(json.loads(args.inventory.read_text(encoding="utf-8")))

    if args.cmd == "balance":
        if not args.execute:
            print(json.dumps(dict(dry_run=True, **balance_plan(p, args.target_peak, args.batch_gib)), indent=2))
            return
        require(args.out is not None, "provide --out NEW_DIRECTORY")
        require(args.write_scratch == p["config"]["tag"], "missing --write-scratch authorization")
        print(json.dumps(run_balance(p, args.out, args.target_peak, args.batch_gib), indent=2))

    elif args.cmd == "failure":
        fp = failure_plan(p, args.victims)
        if not args.execute:
            print(json.dumps(dict(dry_run=True, **fp), indent=2))
            return
        require(args.out is not None, "provide --out NEW_DIRECTORY")
        require(bool(p["config"]["fsid"]), "pin FSID before OSD failure injection")
        require(args.write_scratch == p["config"]["tag"], "missing --write-scratch authorization")
        args.out.mkdir(mode=0o700, parents=True)
        save(args.out / "plan.json", fp)
        before = balance_snapshot(p, args.out / "before")
        script = "set -euo pipefail\n" + "\n".join(c for c in fp["commands"] if not c.startswith("#")) + "\n"
        out = subprocess.check_output([*SSH_BASE, p["coordinator"], "bash -s"],
                                      input=script, text=True, timeout=180)
        (args.out / "after-out-versions.json").write_text(out, encoding="utf-8")
        print(json.dumps(dict(before=before, victims=args.victims, versions_recorded=True), indent=2))

    elif args.cmd == "expansion":
        print(json.dumps(dict(dry_run=True, **expansion_plan(p, args.add_hosts, args.devices)), indent=2))

    elif args.cmd == "trace":
        print(json.dumps(dict(dry_run=True, **trace_plan(p, args.handoff)), indent=2))


if __name__ == "__main__":
    main()
