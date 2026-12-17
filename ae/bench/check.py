"""Reject partial benchmark runs or unstable checksums."""
import csv
from pathlib import Path
import statistics
import sys

def check(root):
    for name, reps, objects, scales in [
        ('default', 5, 2048, (32, 48, 64, 128, 256)),
        ('paper-scale', 3, 64, (7200,)),
    ]:
        cases = {}
        for osds in scales:
            pgs = 262144 if osds == 7200 else 32 * osds
            choices = [0, pgs, 15 if osds == 7200 else 10]
            if osds == 32:
                choices.extend([1, 4, 50, 100, 250, 500])
            for d in choices:
                mode = 'native' if not d else 'wrh-full' if d == pgs else 'wrh-d'
                cases[osds, pgs, mode, d] = []
        with (root / f'{name}.csv').open() as stream:
            for r in csv.DictReader(stream):
                rows = cases[int(r['osds']), int(r['pgs']), r['mode'], int(r['d'])]
                if (int(r['round']) != len(rows)+1 or int(r['objects']) != objects or
                        not 0 < float(r['us_per_mapping']) < float('inf') or
                        (objects == 64 and r['fixture'] not in ('paper-scale-sep16', 'paper-scale-v2'))):
                    raise ValueError(r)
                rows.append((int(r['checksum']), float(r['us_per_mapping'])))
        for case, rows in cases.items():
            if len(rows) != reps or len(set(x[0] for x in rows)) != 1:
                raise ValueError(case)
            print(*case, statistics.median(x[1] for x in rows), 'us/mapping')

if __name__ == '__main__':
    check(Path(sys.argv[1]))
