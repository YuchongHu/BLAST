"""Getting Started 15-second placement check (C++ LSQR + WRH-d vs. equal-weight WRH).

Uses only Python 3 standard library and g++ (C++17). No network, root, or Ceph cluster needed.
"""
import hashlib
import math
from pathlib import Path
import struct
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
LAYOUT_PATH = HERE / "pool1-layout.txt"
EXPECTED_LAYOUT_SHA256 = "a603d19872acfe4af9f562866e9aef6aae44492bf36213e099936c5629cf33de"
OSDS = 32
PGS = 1024
RF = 3
OBJECTS = 100000
DEPTHS = (1, 7, 8, 12, 1024)


def load_layout():
    rows = []
    digest = hashlib.sha256()
    for line in LAYOUT_PATH.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = [int(x) for x in line.split()]
        if len(row) != RF or len(set(x // 4 for x in row)) != RF:
            raise ValueError(f"invalid layout row: {row}")
        digest.update(struct.pack("<3i", *row))
        rows.append(row)
    if len(rows) != PGS or digest.hexdigest() != EXPECTED_LAYOUT_SHA256:
        raise ValueError("unexpected fixed layout digest")
    return rows


def imbalance_pct(pg_counts, rows):
    loads = [0] * OSDS
    for pg, cnt in enumerate(pg_counts):
        for osd in rows[pg]:
            loads[osd] += cnt
    if sum(loads) != OBJECTS * RF:
        raise ValueError("replica conservation failed")
    mean = sum(loads) / OSDS
    return 100.0 * (max(loads) / mean - 1.0)


def main():
    rows = load_layout()
    flat_layout = " ".join(str(x) for row in rows for x in row)
    target = " ".join([f"{RF / OSDS:.17g}"] * OSDS)
    uniform = " ".join([f"{1.0 / PGS:.17g}"] * PGS)

    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp) / "quick_driver"
        subprocess.run(
            ["g++", "-std=c++17", "-O2", "-I", str(ROOT / "src"),
             str(HERE / "quick_driver.cc"), "-o", str(exe)],
            check=True,
        )
        print("d,uniform_wrh_pct,lsqr_wrh_pct")
        for d in DEPTHS:
            payload = f"{OSDS} {PGS} {RF} {d} {OBJECTS} 1e-6\n{flat_layout}\n{target}\n{uniform}\n"
            out = subprocess.check_output([str(exe)], input=payload, text=True)
            header, w_line, lsqr_line, uni_line = out.splitlines()
            iters, residual, diff = header.split()
            weights = [float(x) for x in w_line.split()]
            if (len(weights) != PGS
                    or abs(sum(weights) - 1.0) > 1e-12
                    or any(not math.isfinite(w) or w < 1e-6 or w > 5.0 / PGS for w in weights)):
                raise ValueError("weight constraints violated")
            if d == 1 and int(diff) != 0:
                raise ValueError("d=1 must select identical winners")
            lsqr_counts = [int(x) for x in lsqr_line.split()]
            uni_counts = [int(x) for x in uni_line.split()]
            if sum(lsqr_counts) != OBJECTS or sum(uni_counts) != OBJECTS:
                raise ValueError("object conservation failed")
            u_pct = imbalance_pct(uni_counts, rows)
            l_pct = imbalance_pct(lsqr_counts, rows)
            if d > 1 and not (l_pct < u_pct):
                raise ValueError(f"expected LSQR improvement at d={d}: {l_pct} vs {u_pct}")
            print(f"{d},{u_pct:.6f},{l_pct:.6f}")


if __name__ == "__main__":
    main()
