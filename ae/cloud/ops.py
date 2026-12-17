"""Cloud deployment, pool/image setup, and mgr-balancer migration phase classification helpers.

Dry-run by default: prints operator-verifiable commands without touching remote hosts.
All live operations require explicit --execute and FSID / scratch-tag verification.
"""
import argparse
import json
from pathlib import Path
import shlex
import statistics
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ae.cloud.run import plan as build_plan, remote, require, save


def _extract_pg_list(pg_blob):
    if isinstance(pg_blob, dict):
        return pg_blob.get("pg_stats", [])
    if isinstance(pg_blob, list):
        return pg_blob
    return []


def classify_phase(samples, mode):
    """Classify mgr-balancer migration phase from concurrent Ceph telemetry samples.

    Returns 'unverified' if samples omit pg/status/balancer telemetry.
    Otherwise classifies steady-state vs. active-migration phases:
    - mode == 'auto': expects balancer inactive and all pool PGs active+clean with up == acting.
    - mode == 'off': expects balancer inactive and all pool PGs active+clean with up == acting.
    - mode == 'on':
        * 'native-on-during' ONLY if every concurrent sample shows remapped/backfilling/recovering
          PGs on the target pool AND actual recovery progress/rate (not merely balancer active).
        * 'native-on-after' ONLY if every sample shows all pool PGs active+clean, up == acting,
          and zero misplaced/degraded objects and zero recovery activity.
        * Otherwise returns 'invalid-mixed-or-stalled' (window crossed a transition or had no overlap).
    """
    if not samples or not all("pg" in s and "status" in s and "balancer" in s for s in samples):
        return "unverified"

    def sample_flags(s):
        pgs = _extract_pg_list(s["pg"])
        pgmap = s["status"].get("pgmap", {})
        all_clean = bool(pgs) and all(
            p.get("state") == "active+clean" and p.get("up") == p.get("acting")
            for p in pgs
        )
        any_migrating_pg = any(
            ("remapped" in p.get("state", "")
             or "backfill" in p.get("state", "")
             or "recover" in p.get("state", "")
             or p.get("up") != p.get("acting"))
            for p in pgs
        )
        misplaced = pgmap.get("misplaced_objects", 0) or 0
        degraded = pgmap.get("degraded_objects", 0) or 0
        rec_rate = (pgmap.get("recovering_objects_per_sec", 0) or 0) + (
            pgmap.get("recovering_bytes_per_sec", 0) or 0
        )
        balancer_active = bool(s["balancer"].get("active"))
        return dict(
            all_clean=all_clean,
            any_migrating_pg=any_migrating_pg,
            misplaced=misplaced,
            degraded=degraded,
            rec_rate=rec_rate,
            balancer_active=balancer_active,
        )

    flags = [sample_flags(s) for s in samples]
    # Concurrent samples are strictly between the bracketing before/after samples when len >= 3.
    concurrent = flags[1:-1] if len(flags) >= 3 else flags

    if mode in ("auto", "off"):
        if any(f["balancer_active"] for f in flags):
            return f"invalid-balancer-active-for-{mode}"
        if all(f["all_clean"] and f["misplaced"] == 0 and f["degraded"] == 0 for f in flags):
            return "blast-auto-steady" if mode == "auto" else "native-off-steady"
        return f"invalid-unclean-cluster-for-{mode}"

    if mode == "on":
        if all(f["all_clean"] and f["misplaced"] == 0 and f["degraded"] == 0
               and f["rec_rate"] == 0 for f in flags):
            return "native-on-after"
        # Require active remapping/backfill across ALL concurrent samples and observable progress
        # (either non-zero recovery rate or decreasing misplaced count across samples).
        all_migrating = all(f["any_migrating_pg"] for f in concurrent)
        misplaced_series = [f["misplaced"] for f in concurrent]
        has_progress = any(f["rec_rate"] > 0 for f in concurrent) or (
            len(misplaced_series) >= 2 and max(misplaced_series) > min(misplaced_series)
        )
        if all_migrating and has_progress:
            return "native-on-during"
        return "invalid-no-verified-migration-overlap"

    return "unverified"


def bundle_commands(p, bundle_path):
    """Return dry-run commands to stage /opt/blast-ae on every storage and client host."""
    c = p["config"]
    nodes = c["storage"] + c["clients"]
    bundle = str(bundle_path)
    cmds = []
    for host in nodes:
        remote_cmd = (
            "sudo mkdir -p /opt && "
            "sudo rm -rf /opt/blast-ae.stage && "
            "sudo mkdir -p /opt/blast-ae.stage && "
            "sudo tar -C /opt/blast-ae.stage --strip-components=1 -xzf /tmp/blast-ceph-bundle.tar.gz && "
            "sudo rm -rf /opt/blast-ae && "
            "sudo mv /opt/blast-ae.stage /opt/blast-ae && "
            "cd /opt/blast-ae && sha256sum -c SHA256SUMS --quiet && "
            "rm -f /tmp/blast-ceph-bundle.tar.gz"
        )
        cmds.append(dict(
            host=host,
            scp=["scp", "-oBatchMode=yes", "-oStrictHostKeyChecking=yes",
                 bundle, f"{host}:/tmp/blast-ceph-bundle.tar.gz"],
            install=["ssh", "-oBatchMode=yes", "-oStrictHostKeyChecking=yes",
                     host, remote_cmd],
        ))
    return cmds


def pool_setup_commands(p, image_gib):
    """Return operator-verifiable commands to create scratch pools and 4 MiB RBD images."""
    c = p["config"]
    base = p["base"]
    prefix = c['prefix']
    ceph = f"{prefix}/bin/ceph"
    rbd = f"{prefix}/bin/rbd"
    meta, data = base["meta"], base["data"]
    pgs = c["pgs"]
    cmds = [
        f"export PATH={shlex.quote(prefix + '/bin')}:/usr/sbin:/usr/bin:/sbin:/bin",
        f"export LD_LIBRARY_PATH={shlex.quote(prefix + '/lib')}",
        f"export PYTHONPATH={shlex.quote(prefix + '/python')}",
        "export CEPH_CONF=/etc/ceph/ceph.conf PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1",
        f"# Verify cluster FSID before any mutation (must equal {c['fsid'] or '<PINNED_FSID>'})",
        f"test \"$({ceph} fsid)\" = {shlex.quote(c['fsid'] or '<PINNED_FSID>')}",
        f"{ceph} balancer off",
    ]
    if c["mode"] == "auto":
        cmds.append(f"{ceph} config set mon mon_blast_imbalance_threshold 0.02")
    elif c["mode"] == "on":
        cmds.extend([
            f"{ceph} balancer mode upmap",
            "# Keep balancer off while prefilling; enable or execute scoped upmap plans for during/after Q2 pairs.",
        ])

    cmds.append(f"{ceph} osd pool create {shlex.quote(meta)} 32 32 replicated --size 3 --autoscale-mode off")
    cmds.append(f"{ceph} osd pool application enable {shlex.quote(meta)} rbd")

    if c["layout"] == "rep3":
        create_data = [ceph, "osd", "pool", "create", data, str(pgs), str(pgs),
                       "replicated", "--size", "3", "--autoscale-mode", "off"]
    else:
        ec_prof = f"ae-{c['tag']}-ec42"
        cmds.append(
            f"{ceph} osd erasure-code-profile set {shlex.quote(ec_prof)} "
            f"k=4 m=2 plugin=jerasure crush-failure-domain=host --force"
        )
        create_data = [ceph, "osd", "pool", "create", data, str(pgs), str(pgs),
                       "erasure", ec_prof, "--autoscale-mode", "off"]
    if c["mode"] == "auto":
        create_data.append("--weighted-hash")
    cmds.append(" ".join(shlex.quote(x) for x in create_data))
    if c["layout"] == "ec42":
        cmds.append(f"{ceph} osd pool set {shlex.quote(data)} allow_ec_overwrites true")
    cmds.append(f"{ceph} osd pool application enable {shlex.quote(data)} rbd")

    if c["mode"] == "auto":
        cmds.append(
            f"{ceph} osd dump -f json | jq --arg p {shlex.quote(data)} "
            "'.pools[] | select(.pool_name==$p) | .pg_weight_versions'"
        )
    for host, job in p["jobs"].items():
        img = job["image"]
        cmds.append(
            f"# Client {host}: create 4 MiB-object scratch image ({image_gib} GiB)"
        )
        cmds.append(
            f"{rbd} create {shlex.quote(meta + '/' + img)} --size {image_gib * 1024} "
            f"--order 22 --image-feature layering --data-pool {shlex.quote(data)}"
        )
    return cmds


def balance_snapshot(p, out_dir):
    """Take a read-only storage-balance snapshot from the coordinator and compute lambda."""
    c = p["config"]
    require(bool(c["fsid"]), "pin FSID before collecting balance snapshot")
    out_dir.mkdir(mode=0o700, parents=True)
    snap = remote(p["coordinator"], dict(p["base"], op="sample"))
    save(out_dir / "sample.json", snap)
    osds = [x for x in snap["df"]["nodes"] if x.get("type") == "osd"]
    require(len(osds) == p["osds"] and all(x["status"] == "up" and x["kb"] > 0 for x in osds),
            "OSD count or state mismatch")
    utils = [100.0 * x["kb_used"] / x["kb"] for x in osds]
    mean_u = statistics.mean(utils)
    peak_u = max(utils)
    imbalance = 100.0 * (peak_u / mean_u - 1.0) if mean_u > 0 else 0.0
    versions = snap["pool"].get("pg_weight_versions", [])
    summary = dict(
        fsid=c["fsid"],
        pool=p["base"]["data"],
        mode=c["mode"],
        layout=c["layout"],
        osds=len(osds),
        pgs=snap["pool"]["pg_num"],
        epoch=snap["epoch"],
        mean_util_pct=mean_u,
        peak_util_pct=peak_u,
        imbalance_pct=imbalance,
        weight_versions=len(versions),
        active_d=versions[-1]["hash_func_num"] if versions else 0,
        balancer_active=bool(snap["balancer"].get("active")),
    )
    save(out_dir / "balance.json", summary)
    return summary


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="cmd", required=True)

    p_bundle = sub.add_parser("bundle-plan", help="Print scp/install commands for /opt/blast-ae")
    p_bundle.add_argument("inventory", type=Path)
    p_bundle.add_argument("--bundle", type=Path, required=True)

    p_pool = sub.add_parser("pool-plan", help="Print disposable scratch pool & image setup commands")
    p_pool.add_argument("inventory", type=Path)
    p_pool.add_argument("--image-gib", type=int, default=128)

    p_bal = sub.add_parser("balance", help="Read-only balance snapshot from coordinator")
    p_bal.add_argument("inventory", type=Path)
    p_bal.add_argument("--out", type=Path, required=True)
    p_bal.add_argument("--execute", action="store_true")

    p_phase = sub.add_parser("phase", help="Classify migration phase of a completed ae/cloud/run.py io directory")
    p_phase.add_argument("run_dir", type=Path)

    args = cli.parse_args()
    if args.cmd == "phase":
        p = json.loads((args.run_dir / "plan.json").read_text())
        done = json.loads((args.run_dir / "finished.json").read_text())
        samples = [json.loads((args.run_dir / f"sample-{i:04d}.json").read_text())
                   for i in range(done["samples"])]
        phase = classify_phase(samples, p["config"]["mode"])
        print(json.dumps(dict(run=str(args.run_dir), mode=p["config"]["mode"],
                              samples=len(samples), phase=phase), indent=2))
        return

    inv = json.loads(args.inventory.read_text())
    p = build_plan(inv)
    if args.cmd == "bundle-plan":
        print(json.dumps(bundle_commands(p, args.bundle), indent=2))
    elif args.cmd == "pool-plan":
        print("\n".join(pool_setup_commands(p, args.image_gib)))
    elif args.cmd == "balance":
        if not args.execute:
            print(json.dumps(dict(dry_run=True, coordinator=p["coordinator"],
                                  pool=p["base"]["data"], osds=p["osds"]), indent=2))
            return
        print(json.dumps(balance_snapshot(p, args.out), indent=2))


if __name__ == "__main__":
    main()
