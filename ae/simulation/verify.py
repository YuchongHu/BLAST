"""Cross-check a paired run with the standalone C++ driver and Python CRUSH binding."""
import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from run import layout, ROOT


def check(paired):
    from crush import LibCrush
    with (paired / "results.csv").open() as stream:
        rows = list(csv.DictReader(stream))
    if [r["method"] for r in rows] != ["ceph", "full", "d"]:
        raise ValueError("expected exactly the three paired rows")
    pool = int(rows[0]["pool"])
    mapping = layout(32, 1024, pool)
    if any(sha256(mapping).hexdigest() != r["layout_sha256"] for r in rows):
        raise ValueError("layout mismatch")
    if sha256(layout(32, 1024, 1)).hexdigest() != (
            "a603d19872acfe4af9f562866e9aef6aae44492bf36213e099936c5629cf33de"):
        raise ValueError("CRUSH reference layout mismatch")
    baseline, full, sampled = [json.loads(
        (paired / f"paired-32-1024-{r['method']}-{r['d']}.json").read_text()) for r in rows]
    counts = [0] * 1024
    crush = LibCrush()
    for i in range(int(rows[0]["objects"])):
        name = f"q9-{i}"
        counts[crush.ceph_str_hash_rjenkins(name, len(name)) & 1023] += 1
    if counts != baseline["pg_counts"]:
        raise ValueError("Jenkins hash mismatch")
    with tempfile.TemporaryDirectory() as tmp:
        driver = Path(tmp) / "quick_driver"
        subprocess.run(["g++", "-std=c++17", "-O2", "-I", ROOT / "src",
                        ROOT / "ae/quick_driver.cc", "-o", driver], check=True)
        values = [f"32 1024 3 7 {rows[2]['objects']} 1e-6", " ".join(map(str, mapping)),
                  " ".join(["0.09375"] * 32), " ".join(map(str, full["weights"]))]
        output = subprocess.check_output([driver], input="\n".join(values), text=True)
    stats, weights, pg_counts, _ = output.splitlines()
    if (int(stats.split()[2]) != 0 or list(map(float, weights.split())) != sampled["weights"]
            or full["weights"] != sampled["weights"]
            or list(map(int, pg_counts.split())) != sampled["pg_counts"]):
        raise ValueError("LSQR weights or sampled PG counts disagree")
    print("Verified pool-1 layout, paired layouts, Jenkins PG counts, LSQR weights and d7 PG counts.")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--build", type=Path, required=True)
    cli.add_argument("--paired", type=Path, required=True)
    args = cli.parse_args()
    if not (args.build / "crush/__init__.py").is_file():
        cli.error("use a local build from build.py")
    sys.path.insert(0, str(args.build.resolve()))
    check(args.paired)
