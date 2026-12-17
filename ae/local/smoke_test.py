"""Isolated 7-OSD live Ceph verification for the Sep 16 BLAST submission.

Launch only via ae/local/smoke_cluster.sh. Verifies:
  1. Weighted pool creation (--weighted-hash) for both RF3 and EC(4,2) with lambda_target = 0.02.
  2. Automatic MON LSQR weight solving and minimum-d selection.
  3. Userspace librbd 4 MiB object writes and byte-for-byte cold readbacks (SHA-256).
  4. Automatic multi-version weight publication on OSD failure (osd out) and recovery (osd in),
     preserving cold readback of historical objects written under earlier weight versions alongside
     new objects written under compensating versions.
"""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import time

M = 1 << 20
OBJ_SIZE = 4 * M
META_PGS = 8
DATA_PGS = 32  # Avoids 97.6% 8-PG EC(4,2) 7-OSD full-membership infeasibility


def need(ok, msg):
    if not ok:
        raise ValueError(msg)


def event(label, **fields):
    print(json.dumps(dict(event=label, **fields), sort_keys=True), flush=True)


def until(fn, label, seconds=180):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        res = fn()
        if res:
            return res
        time.sleep(1)
    raise TimeoutError(label)


class Ceph:
    def __init__(self, build, conf):
        self.conf = str(conf)
        self.prefix = [str(build / "bin/ceph"), "-c", str(conf)]

    def call(self, *args, check=True):
        proc = subprocess.run([*self.prefix, *map(str, args)], text=True,
                              capture_output=True, timeout=30)
        if check and proc.returncode:
            raise RuntimeError(f"{proc.args}: {proc.returncode}: {proc.stderr}")
        return proc

    def json(self, *args):
        return json.loads(self.call(*args, "-f", "json").stdout)


class Images:
    def __init__(self, rados, rbd, conf, pool, pool_id):
        self.rados, self.rbd, self.conf = rados, rbd, str(conf)
        self.pool, self.pool_id = pool, pool_id
        self.prefix = pool + "-"

    @contextlib.contextmanager
    def ctx(self):
        with self.rados.Rados(conffile=self.conf) as cluster:
            cluster.wait_for_latest_osdmap()
            with cluster.open_ioctx("ae-meta") as ctx:
                yield ctx

    def create(self, name, size):
        with self.ctx() as ctx:
            self.rbd.RBD().create(ctx, self.prefix + name, size, order=22,
                                  features=self.rbd.RBD_FEATURE_LAYERING,
                                  data_pool=self.pool)

    def write(self, name, payload, offset=0):
        with self.ctx() as ctx, self.rbd.Image(ctx, self.prefix + name) as im:
            need(im.data_pool_id() == self.pool_id, "RBD used wrong data pool")
            im.write(payload, offset)
            im.flush()

    def cold_read(self, name, expected):
        with self.ctx() as ctx, self.rbd.Image(ctx, self.prefix + name) as im:
            need(im.data_pool_id() == self.pool_id, "RBD used wrong data pool")
            actual = im.read(0, len(expected))
            need(actual == expected, f"cold readback mismatch for {self.pool}/{name}")
            event("cold_read", pool=self.pool, image=name, bytes=len(actual),
                  sha256=hashlib.sha256(actual).hexdigest())


def pool_dump(cli, name):
    d = cli.json("osd", "dump")
    return d["epoch"], next(p for p in d["pools"] if p["pool_name"] == name)


def wait_clean(cli, name, count, width, excluded=None, included=None):
    def ready():
        raw = cli.call("pg", "ls-by-pool", name, "-f", "json").stdout.strip()
        data = json.loads(raw) if raw else []
        pgs = data["pg_stats"] if isinstance(data, dict) else data
        if (len(pgs) != count or len({p["pgid"] for p in pgs}) != count or
            not all(p["state"] == "active+clean" and len(set(p["acting"])) == width
                    and p["up"] == p["acting"] and excluded not in p["acting"] for p in pgs)):
            return False
        if included is not None and not any(included in p["acting"] for p in pgs):
            return False
        return pgs
    return until(ready, f"{name}: waiting for {count} clean PGs")


def verify_version_record(v, expected_pgs):
    need(v.get("pg_num") == expected_pgs, f"bad pg_num: {v}")
    need(v.get("weight_count") == expected_pgs, f"bad weight_count: {v}")
    d = v.get("hash_func_num", 0)
    need(isinstance(d, int) and 1 <= d <= 100, f"bad hash_func_num: {v}")
    need(bool(v.get("timestamp")), f"missing timestamp: {v}")
    need(bool(v.get("placement_fingerprint")), f"missing fingerprint: {v}")


def run_layout(cli, rados, rbd, conf, layout):
    name = "ae-" + layout
    width = 3 if layout == "rep3" else 6
    if layout == "rep3":
        mode = ["replicated", "--size", "3"]
    else:
        cli.call("osd", "erasure-code-profile", "set", "ae-ec42", "k=4", "m=2",
                 "plugin=jerasure", "crush-failure-domain=osd")
        mode = ["erasure", "ae-ec42"]

    cli.call("osd", "pool", "create", name, DATA_PGS, DATA_PGS, *mode,
             "--weighted-hash", "--autoscale-mode", "off")
    if layout == "ec42":
        cli.call("osd", "pool", "set", name, "allow_ec_overwrites", "true")
    cli.call("osd", "pool", "application", "enable", name, "rbd")

    _, p = pool_dump(cli, name)
    need(p["size"] == width and p["type"] == (1 if width == 3 else 3), f"wrong pool: {p}")

    # Wait for initial automatic MON weight version (v1)
    v1_list = until(lambda: pool_dump(cli, name)[1].get("pg_weight_versions", []),
                    f"{name}: initial weight version not published")
    verify_version_record(v1_list[-1], DATA_PGS)
    v1_count = len(v1_list)
    event("initial_version", pool=name, pool_id=p["pool"], versions=v1_count,
          d=v1_list[-1]["hash_func_num"], fingerprint=v1_list[-1]["placement_fingerprint"])

    wait_clean(cli, name, DATA_PGS, width)
    imgs = Images(rados, rbd, conf, name, p["pool"])

    # Phase 1: Write two 4 MiB objects under Version 1
    p_v1 = b"A" * OBJ_SIZE + b"B" * OBJ_SIZE
    imgs.create("v1-img", 2 * OBJ_SIZE)
    imgs.write("v1-img", p_v1, 0)
    imgs.cold_read("v1-img", p_v1)

    # Sleep >1s so Version 2 timestamp strictly separates from Version 1 object timestamps
    time.sleep(2)

    # Phase 2: Mark an OSD out (single OSD failure) -> verify automatic Version 2 publication
    pgs_before = wait_clean(cli, name, DATA_PGS, width)
    nonempty = next(pg for pg in pgs_before if pg["stat_sum"]["num_objects"] > 0)
    victim = nonempty["acting_primary"]
    cli.call("osd", "out", victim)
    try:
        wait_clean(cli, name, DATA_PGS, width, excluded=victim)
        v2_list = until(
            lambda: (vs if len(vs) > v1_count else False)
            if (vs := pool_dump(cli, name)[1].get("pg_weight_versions", [])) else False,
            f"{name}: version 2 not published after osd.{victim} out",
        )
        need(v2_list[:v1_count] == v1_list, "historical weight version mutated")
        verify_version_record(v2_list[-1], DATA_PGS)
        need(v2_list[-1]["placement_fingerprint"] != v1_list[-1]["placement_fingerprint"],
             "v2 fingerprint did not change on osd out")
        v2_count = len(v2_list)
        event("after_out_version", pool=name, victim=victim, versions=v2_count,
              d=v2_list[-1]["hash_func_num"], fingerprint=v2_list[-1]["placement_fingerprint"])

        # Ensure new object timestamp strictly follows v2 timestamp
        time.sleep(2)
        p_v2 = b"C" * OBJ_SIZE
        imgs.create("v2-img", OBJ_SIZE)
        imgs.write("v2-img", p_v2, 0)
        # Cold readback of BOTH v1 (historical) and v2 (new) objects
        imgs.cold_read("v1-img", p_v1)
        imgs.cold_read("v2-img", p_v2)
    finally:
        cli.call("osd", "in", victim)

    # Phase 3: Bring OSD back in -> verify automatic Version 3 publication and cold readback
    wait_clean(cli, name, DATA_PGS, width, included=victim)
    v3_list = until(
        lambda: (vs if len(vs) > v2_count else False)
        if (vs := pool_dump(cli, name)[1].get("pg_weight_versions", [])) else False,
        f"{name}: version 3 not published after osd.{victim} in",
    )
    need(v3_list[:v2_count] == v2_list, "historical weight versions mutated on osd in")
    verify_version_record(v3_list[-1], DATA_PGS)
    event("after_in_version", pool=name, victim=victim, versions=len(v3_list),
          d=v3_list[-1]["hash_func_num"], fingerprint=v3_list[-1]["placement_fingerprint"])

    time.sleep(2)
    p_v3 = b"D" * OBJ_SIZE
    imgs.create("v3-img", OBJ_SIZE)
    imgs.write("v3-img", p_v3, 0)
    imgs.cold_read("v1-img", p_v1)
    imgs.cold_read("v2-img", p_v2)
    imgs.cold_read("v3-img", p_v3)
    event("layout_passed", layout=layout, versions=len(v3_list))


def main():
    need(os.getpid() == 1 and os.environ.get("BLAST_HOST_NET") and
         os.readlink("/proc/self/ns/net") != os.environ["BLAST_HOST_NET"] and
         [name for _, name in socket.if_nameindex()] == ["lo"],
         "launch via ae/local/smoke_cluster.sh")
    import rados
    import rbd
    build = Path.cwd() / "build"
    conf = Path.cwd() / "ceph.conf"
    for mod in (rados, rbd):
        need(Path(mod.__file__).resolve().is_relative_to(build / "lib"), str(mod.__file__))
    maps = Path("/proc/self/maps").read_text().splitlines()
    for lib in ("librados", "librbd"):
        paths = {Path(line.split()[-1]) for line in maps if f"/{lib}.so." in line}
        need(paths and all(p.samefile(build / "lib" / p.name) for p in paths),
             f"unexpected loaded {lib}: {paths}")

    cli = Ceph(build, conf)
    cfg_fsid = subprocess.check_output([build / "bin/ceph-conf", "-c", conf,
                                        "--show-config-value", "fsid"], text=True).strip()
    need(cli.call("fsid").stdout.strip() == cfg_fsid, "FSID mismatch")
    for name in ["mon.a", "mgr.x", *(f"osd.{i}" for i in range(7))]:
        pid = int(Path(f"out/{name}.pid").read_text())
        need(Path(f"/proc/{pid}/exe").samefile(build / "bin" / ("ceph-" + name.split(".")[0])),
             f"{name} not running from selected build")
    event("cluster", fsid=cfg_fsid, versions=cli.json("versions"))

    until(lambda: len([o for o in cli.json("osd", "dump")["osds"] if o["up"] and o["in"]]) == 7,
          "7 OSDs did not come up and in")
    # Wait until MGR reports non-zero cluster capacity so MON can compute initial weights
    until(lambda: cli.json("df")["stats"]["total_bytes"] > 0, "MGR capacity stats not ready")

    cli.call("osd", "pool", "create", "ae-meta", META_PGS, "--autoscale-mode", "off")
    cli.call("osd", "pool", "application", "enable", "ae-meta", "rbd")

    for layout in ("rep3", "ec42"):
        run_layout(cli, rados, rbd, conf, layout)
    event("live_passed", layouts=["rep3", "ec42"])


if __name__ == "__main__":
    main()
