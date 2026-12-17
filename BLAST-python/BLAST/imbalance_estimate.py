"""
Theoretical percent-imbalance estimator based on the balls-into-bins model.

  lambda ≈ sqrt( 2 * OSD_num * ln(OSD_num) / (pg_num * replica_num) ) * 100%

Reference: Equation (10) in the BLAST paper.
"""

import math
import argparse


def estimate_imbalance(osd_num: int, pg_num: int, replica_num: int = 3) -> float:
    """Return the estimated percent imbalance (as a percentage, e.g. 29.4)."""
    return math.sqrt(2 * osd_num * math.log(osd_num) / (pg_num * replica_num)) * 100


def main():
    parser = argparse.ArgumentParser(
        description="Estimate Ceph storage imbalance from the balls-into-bins model."
    )
    parser.add_argument("--osd_num", type=int, required=True, help="Number of OSDs")
    parser.add_argument("--pg_num", type=int, required=True, help="Total number of PGs")
    parser.add_argument("--replica_num", type=int, default=3, help="Replication factor (default: 3)")
    args = parser.parse_args()

    lam = estimate_imbalance(args.osd_num, args.pg_num, args.replica_num)

    print(f"OSD num      : {args.osd_num}")
    print(f"PG num       : {args.pg_num}")
    print(f"Replica num  : {args.replica_num}")
    print(f"Imbalance λ  : {lam:.1f}%")


if __name__ == "__main__":
    main()
