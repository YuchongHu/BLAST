"""Run the unmodified MON solver on fresh, deterministic CRUSH layouts."""
import argparse
import csv
from hashlib import sha256
from pathlib import Path
import struct
import subprocess
import sys

HERE = Path(__file__).resolve().parent


def write_map(path, osds, pgs):
    from crush import Crush, LibCrush
    hosts = [dict(type='host', name=f'host{h}', id=-2-h,
                  children=[dict(id=i, name=str(i), weight=1)
                            for i in range(4*h, 4*h+4)]) for h in range(osds//4)]
    c = Crush()
    c.parse(dict(types=[dict(type_id=2, name='root'), dict(type_id=1, name='host')],
                 trees=[dict(type='root', name='default', id=-1, children=hosts)],
                 rules={'rep': [['take', 'default'], ['chooseleaf', 'firstn', 0,
                                                       'type', 'host'], ['emit']]}))
    hashes = LibCrush().ceph_pool_pps(1, pgs, pgs)
    digest = sha256()
    with path.open('x') as out:
        for pg in range(pgs):
            row = list(map(int, c.map(rule='rep', value=hashes[f'1.{pg:x}'], replication_count=3)))
            digest.update(struct.pack('<3i', *row))
            print(*row, file=out)
    return digest.hexdigest()


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--build', type=Path, required=True)
    cli.add_argument('--out', type=Path, required=True)
    cli.add_argument('--repeats', type=int, default=10)
    args = cli.parse_args()
    if not (args.build / 'crush/__init__.py').is_file() or args.repeats < 1:
        cli.error('need a local simulation build and positive repeat count')
    sys.path.insert(0, str(args.build.resolve()))
    out = args.out.resolve()
    out.mkdir(parents=True)
    exe = out / 'solver'
    subprocess.run(['g++', '-std=c++17', '-O3', '-I', HERE.parents[1] / 'src',
                    HERE / 'solver.cc', '-o', exe], check=True)
    with (out / 'solver.csv').open('x', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow('osds pgs pass solve_ms solver_workspace_kib retained_output_kib process_peak_kib iterations residual floored capped sum layout_sha256'.split())
        for osds, pgs in [(32, 1024), (48, 1024), (64, 2048), (7200, 262144)]:
            path = out / f'{osds}.txt'
            digest = write_map(path, osds, pgs)
            if osds == 32 and digest != 'a603d19872acfe4af9f562866e9aef6aae44492bf36213e099936c5629cf33de':
                raise ValueError('unexpected Q9 reference layout')
            rows = subprocess.check_output([exe, str(osds), str(pgs), str(args.repeats),
                                            path], text=True).splitlines()
            if len(rows) != args.repeats:
                raise ValueError('missing measurement')
            for row in rows:
                writer.writerow([*row.split(','), digest])
            print(osds, 'OSDs,', pgs, 'PGs, SHA256', digest, flush=True)


if __name__ == '__main__':
    main()
