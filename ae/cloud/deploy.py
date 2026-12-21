"""Cloud cluster deployment & bootstrap orchestrator for dedicated BLAST test VMs.

Dry-run by default: prints exact operator-verifiable commands without touching
remote hosts. Live execution requires --execute, and disk formatting requires
explicit --format-scratch-disks <exact-inventory-tag> plus an explicit device
whitelist verified empty via lsblk before formatting.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ae.cloud.ops import bundle_commands, pool_setup_commands
from ae.cloud.run import plan as build_plan, require

RUNTIME_APT_PACKAGES = [
    "fio",
    "jq",
    "libaio1",
    "libboost-iostreams1.74.0",
    "libboost-program-options1.74.0",
    "libboost-python1.74.0",
    "libboost-thread1.74.0",
    "libcryptsetup12",
    "libfmt8",
    "libjemalloc2",
    "liblz4-1",
    "libsnappy1v5",
    "libudev1",
    "libzstd1",
    "python3-prettytable",
    "python3.10",
    "uuid-runtime",
]

SSH_BASE = [
    "ssh",
    "-oBatchMode=yes",
    "-oStrictHostKeyChecking=yes",
    "-oConnectTimeout=15",
    "-oForwardAgent=no",
    "-T",
]


def validate_devices(devices):
    require(len(devices) == 4 and len(set(devices)) == 4,
            "supply exactly 4 distinct raw block devices per storage host (e.g. /dev/nvme1n1 .. /dev/nvme4n1)")
    for dev in devices:
        require(re.fullmatch(r"/dev/(nvme[0-9]+n[0-9]+|vd[b-z]|sd[b-z]|xvd[b-z])", dev) is not None,
                f"refusing unsafe or root-like device path: {dev}")


def validate_ip(ip):
    parts = ip.split(".")
    require(len(parts) == 4 and all(p.isdigit() and 0 <= int(p) <= 255 for p in parts),
            f"invalid IPv4 address: {ip}")


def install_deps_plan(p):
    nodes = p["config"]["storage"] + p["config"]["clients"]
    apt_cmd = (
        "sudo DEBIAN_FRONTEND=noninteractive apt-get update -qq && "
        "sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq "
        + " ".join(RUNTIME_APT_PACKAGES)
    )
    return [dict(host=h, cmd=[*SSH_BASE, h, apt_cmd]) for h in nodes]


def bootstrap_plan(p, mon_ip, devices, fsid=None):
    validate_ip(mon_ip)
    validate_devices(devices)
    c = p["config"]
    coord = p["coordinator"]
    storage = c["storage"]
    clients = c["clients"]
    cluster_fsid = fsid or str(uuid.uuid4())
    prefix = c["prefix"]
    env_str = (
        f"MALLOC_ARENA_MAX=2 PATH={prefix}/bin:/usr/sbin:/usr/bin:/sbin:/bin "
        f"LD_LIBRARY_PATH={prefix}/lib "
        f"PYTHONPATH={prefix}/python"
    )
    daemon_env_str = (
        "LD_PRELOAD=/usr/lib/x86_64-linux-gnu/libjemalloc.so.2 "
        "MALLOC_CONF=dirty_decay_ms:5000,muzzy_decay_ms:5000 "
        + env_str
    )
    ceph_conf = (
        "[global]\n"
        f"fsid = {cluster_fsid}\n"
        f"mon initial members = {coord}\n"
        f"mon host = [v2:{mon_ip}:3300/0,v1:{mon_ip}:6789/0]\n"
        "auth cluster required = cephx\n"
        "auth service required = cephx\n"
        "auth client required = cephx\n"
        "osd pool default size = 3\n"
        "osd pool default min size = 2\n"
        "mon max pg per osd = 1000\n"
        "osd objectstore = bluestore\n"
        f"plugin dir = {prefix}/lib\n"
        f"erasure code dir = {prefix}/lib\n"
        f"osd class dir = {prefix}/lib\n"
        f"mgr module path = {prefix}/mgr\n"
        "mon blast imbalance threshold = 0.02\n"
        "osd memory target = 2147483648\n"
        "osd crush update on start = false\n"
        "rbd cache = false\n"
    )

    def single_dev_check(d):
        return (
            f"test -b {shlex.quote(d)} && "
            f"test -z \"$(lsblk -no FSTYPE,MOUNTPOINT {shlex.quote(d)} | tr -d '[:space:]')\" && "
            f"test \"$(lsblk -no TYPE {shlex.quote(d)} | wc -l)\" -eq 1"
        )

    # Safety check run on every storage host before touching any block device
    dev_checks = " && ".join(single_dev_check(d) for d in devices)

    steps = [
        dict(
            stage="verify-blank-disks",
            hosts=storage,
            remote_cmd=dev_checks,
        ),
        dict(
            stage="init-mon-mgr",
            hosts=[coord],
            remote_cmd=(
                f"sudo mkdir -p /etc/ceph /var/lib/ceph/mon/ceph-{coord} /var/lib/ceph/mgr/ceph-{coord} /var/run/ceph /var/log/ceph && "
                f"printf %s {shlex.quote(ceph_conf)} | sudo tee /etc/ceph/ceph.conf >/dev/null && "
                f"sudo env {env_str} ceph-authtool --create-keyring /tmp/ceph.mon.keyring --gen-key -n mon. --cap mon 'allow *' && "
                f"sudo env {env_str} ceph-authtool --create-keyring /etc/ceph/ceph.client.admin.keyring --gen-key -n client.admin "
                "--cap mon 'allow *' --cap osd 'allow *' --cap mds 'allow *' --cap mgr 'allow *' && "
                "sudo chown \"$(id -un):$(id -gn)\" /etc/ceph/ceph.client.admin.keyring && "
                "sudo chmod 600 /etc/ceph/ceph.client.admin.keyring && "
                f"sudo env {env_str} ceph-authtool /tmp/ceph.mon.keyring --import-keyring /etc/ceph/ceph.client.admin.keyring && "
                f"sudo env {env_str} monmaptool --create --addv {coord} \"[v2:{mon_ip}:3300,v1:{mon_ip}:6789]\" --fsid {cluster_fsid} /tmp/monmap --clobber && "
                f"sudo env {env_str} ceph-mon --mkfs -i {coord} --monmap /tmp/monmap --keyring /tmp/ceph.mon.keyring && "
                f"sudo env {daemon_env_str} ceph-mon -i {coord} </dev/null >/dev/null 2>&1 && "
                f"sudo env {env_str} ceph auth get-or-create mgr.{coord} mon 'allow profile mgr' osd 'allow *' mds 'allow *' "
                f"-o /var/lib/ceph/mgr/ceph-{coord}/keyring && "
                f"sudo env {daemon_env_str} ceph-mgr -i {coord} </dev/null >/dev/null 2>&1 && "
                "rm -f /tmp/ceph.mon.keyring /tmp/monmap"
            ),
        ),
        dict(
            stage="distribute-conf-and-keyring",
            hosts=[h for h in storage + clients if h != coord],
            note=f"Copy /etc/ceph/ceph.conf and /etc/ceph/ceph.client.admin.keyring from {coord} to every node.",
        ),
    ]

    osd_steps = []
    osd_id = 0
    for host in storage:
        for dev in devices:
            osd_steps.append(dict(
                host=host,
                osd_id=osd_id,
                device=dev,
                remote_cmd=(
                    f"({single_dev_check(dev)}) && "
                    f"sudo mkdir -p /var/lib/ceph/osd/ceph-{osd_id} /var/run/ceph /var/log/ceph && "
                    f"sudo ln -sf {shlex.quote(dev)} /var/lib/ceph/osd/ceph-{osd_id}/block && "
                    f"UUID=$(uuidgen) && "
                    f"KEY=$(sudo env {env_str} ceph-authtool --gen-print-key) && "
                    f"printf '{{\"cephx_secret\": \"%s\"}}\\n' \"$KEY\" | "
                    f"sudo env {env_str} ceph osd new \"$UUID\" {osd_id} -i - && "
                    f"sudo env {env_str} ceph-authtool --create-keyring /var/lib/ceph/osd/ceph-{osd_id}/keyring "
                    f"--name osd.{osd_id} --add-key \"$KEY\" && "
                    f"sudo chmod 600 /var/lib/ceph/osd/ceph-{osd_id}/keyring && "
                    f"sudo env {env_str} ceph-osd -i {osd_id} --mkfs --osd-uuid \"$UUID\" && "
                    f"sudo env {env_str} ceph osd crush add-bucket {shlex.quote(host)} host && "
                    f"sudo env {env_str} ceph osd crush move {shlex.quote(host)} root=default && "
                    f"sudo env {env_str} ceph osd crush add osd.{osd_id} 1.0 host={shlex.quote(host)} && "
                    f"sudo env {daemon_env_str} ceph-osd -i {osd_id} </dev/null >/dev/null 2>&1"
                ),
            ))
            osd_id += 1
    steps.append(dict(stage="provision-bluestore-osds", count=osd_id, items=osd_steps))
    return dict(fsid=cluster_fsid, coordinator=coord, mon_ip=mon_ip, osds=osd_id,
                ceph_conf=ceph_conf, steps=steps)


def run_parallel(cmds, max_workers=16):
    def one(item):
        out = subprocess.check_output(item["cmd"], text=True, stderr=subprocess.STDOUT, timeout=600)
        return dict(host=item["host"], ok=True, tail=out.splitlines()[-5:])
    with ThreadPoolExecutor(max_workers=min(max_workers, max(1, len(cmds)))) as pool:
        return list(pool.map(one, cmds))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="cmd", required=True)

    p_deps = sub.add_parser("install-deps", help="Install Ubuntu 22.04 Ceph/fio runtime packages on all nodes")
    p_deps.add_argument("inventory", type=Path)
    p_deps.add_argument("--execute", action="store_true")

    p_push = sub.add_parser("push-bundle", help="Copy and atomically install /opt/blast-ae bundle on all nodes")
    p_push.add_argument("inventory", type=Path)
    p_push.add_argument("--bundle", type=Path, required=True)
    p_push.add_argument("--execute", action="store_true")

    p_boot = sub.add_parser("bootstrap", help="Bootstrap a disposable Ceph cluster on verified blank disks")
    p_boot.add_argument("inventory", type=Path)
    p_boot.add_argument("--mon-ip", required=True)
    p_boot.add_argument("--devices", nargs=4, required=True, metavar="DEV")
    p_boot.add_argument("--execute", action="store_true")
    p_boot.add_argument("--format-scratch-disks", help="Must match inventory tag to allow formatting blank disks")

    p_pools = sub.add_parser("setup-pools", help="Create disposable scratch pools and 4 MiB RBD images")
    p_pools.add_argument("inventory", type=Path)
    p_pools.add_argument("--image-gib", type=int, default=128)
    p_pools.add_argument("--execute", action="store_true")
    p_pools.add_argument("--write-scratch", help="Must match inventory tag to create pools/images")

    args = cli.parse_args()
    p = build_plan(json.loads(args.inventory.read_text(encoding="utf-8")))

    if args.cmd == "install-deps":
        items = install_deps_plan(p)
        if not args.execute:
            print(json.dumps(dict(dry_run=True, action="install-deps", tasks=items), indent=2))
            return
        print(json.dumps(run_parallel(items), indent=2))

    elif args.cmd == "push-bundle":
        items = bundle_commands(p, args.bundle)
        if not args.execute:
            print(json.dumps(dict(dry_run=True, action="push-bundle", tasks=items), indent=2))
            return
        require(args.bundle.is_file(), f"missing bundle tarball: {args.bundle}")
        def push_one(it):
            subprocess.check_call(it["scp"], timeout=300)
            subprocess.check_call(it["install"], timeout=300)
            return dict(host=it["host"], ok=True)
        with ThreadPoolExecutor(max_workers=min(16, len(items))) as pool:
            print(json.dumps(list(pool.map(push_one, items)), indent=2))

    elif args.cmd == "bootstrap":
        bp = bootstrap_plan(p, args.mon_ip, args.devices)
        if not args.execute:
            print(json.dumps(dict(dry_run=True, action="bootstrap", plan=bp), indent=2))
            return
        require(args.format_scratch_disks == p["config"]["tag"],
                "refusing live disk formatting without --format-scratch-disks <exact-inventory-tag>")
        # 1. Verify all disks are blank across all storage nodes before mutating anything
        checks = [dict(host=h, cmd=[*SSH_BASE, h, bp["steps"][0]["remote_cmd"]])
                  for h in p["config"]["storage"]]
        run_parallel(checks)
        # 2. Init MON + MGR on coordinator
        coord = p["coordinator"]
        subprocess.check_call([*SSH_BASE, coord, bp["steps"][1]["remote_cmd"]],
                              stdout=sys.stderr, timeout=300)
        # 3. Fetch conf & admin keyring from coordinator and distribute to all other nodes
        conf_txt = subprocess.check_output([*SSH_BASE, coord, "sudo cat /etc/ceph/ceph.conf"], text=True)
        key_txt = subprocess.check_output([*SSH_BASE, coord, "sudo cat /etc/ceph/ceph.client.admin.keyring"], text=True)
        for h in bp["steps"][2]["hosts"]:
            subprocess.run([*SSH_BASE, h, "sudo mkdir -p /etc/ceph /var/log/ceph /var/run/ceph && sudo tee /etc/ceph/ceph.conf >/dev/null"],
                           input=conf_txt, text=True, check=True, timeout=60)
            subprocess.run(
                [*SSH_BASE, h,
                 "sudo tee /etc/ceph/ceph.client.admin.keyring >/dev/null && "
                 "sudo chown \"$(id -un):$(id -gn)\" /etc/ceph/ceph.client.admin.keyring && "
                 "sudo chmod 600 /etc/ceph/ceph.client.admin.keyring"],
                input=key_txt, text=True, check=True, timeout=60)
        # 4. Provision OSDs sequentially per host (parallel across hosts)
        by_host = {}
        for item in bp["steps"][3]["items"]:
            by_host.setdefault(item["host"], []).append(item)
        def init_host(h_items):
            for it in h_items:
                subprocess.check_call([*SSH_BASE, it["host"], it["remote_cmd"]],
                                      stdout=sys.stderr, timeout=300)
            return dict(host=h_items[0]["host"], osds=len(h_items), ok=True)
        with ThreadPoolExecutor(max_workers=min(16, len(by_host))) as pool:
            res = list(pool.map(init_host, by_host.values()))
        print(json.dumps(dict(fsid=bp["fsid"], provisioned=res), indent=2))

    elif args.cmd == "setup-pools":
        cmds = pool_setup_commands(p, args.image_gib)
        if not args.execute:
            print("\n".join(cmds))
            return
        require(bool(p["config"]["fsid"]), "pin FSID before creating pools")
        require(args.write_scratch == p["config"]["tag"],
                "refusing pool/image creation without --write-scratch <exact-inventory-tag>")
        script = "set -euo pipefail\n" + "\n".join(c for c in cmds if not c.startswith("#")) + "\n"
        out = subprocess.check_output([*SSH_BASE, p["coordinator"], "bash -s"],
                                      input=script, text=True, timeout=300)
        print(out)


if __name__ == "__main__":
    main()
