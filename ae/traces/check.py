"""Check author-provided trace inputs without contacting or mutating a cluster."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import runpy

CHUNK = 4 << 20


def verify(path, digest):
    with path.open('rb') as f:
        h = hashlib.sha256()
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    if h.hexdigest() != digest:
        raise ValueError(f'Unexpected input SHA256 for {path.name}')
    return digest


def ibm(path):
    digest = verify(path, 'b4465aba1d12415900d5efc1c73541da2f707d5a21fe25078f964bf9cf5a7724')
    total = small = count = 0
    with path.open(newline='') as stream:
        for row in csv.DictReader(stream):
            n = int(row['size_bytes'])
            if not 0 < n <= CHUNK:
                raise ValueError('Bad object size')
            total += n
            small += n if n < CHUNK else 0
            count += 1
    return dict(sha256=digest, objects=count, total_bytes=total,
                tail_bytes=small, tail_byte_pct=100 * small / total)


def ebs(root):
    manifest = root / 'data/scaled/scaled24/manifest.json'
    digest = verify(manifest, 'fcaf78f4c95577831b44a4691635a12ba320865276732f6cf6dbe1f2653d9f93')
    validator = root / 'scripts/validate_scaled_bundle.py'
    verify(validator, 'b22ccf541176f16bfacc94419b8564c564ab110a160c3f995c369a4150110a41')
    validate_image = runpy.run_path(str(validator))['validate_image']
    doc = json.loads(manifest.read_text())
    if doc['object_size_bytes'] != CHUNK or len(doc['images']) != 24:
        raise ValueError('Unexpected geometry')
    duration = int(doc['window']['duration_seconds'] * 1e6)
    rows = [validate_image(root, image, duration) for image in doc['images']]
    requests, prefill = map(sum, zip(*rows))
    if (requests, prefill) != (31003680, 67359):
        raise ValueError('Unexpected request or prefill count')
    return dict(manifest_sha256=digest, images=len(rows), requests=requests,
                prefill_objects=prefill)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ibm', type=Path, help='IBM backend_objects.csv')
    parser.add_argument('--ebs', type=Path, help='scaled24 ceph_handoff directory')
    args = parser.parse_args()
    if not (args.ibm or args.ebs):
        parser.error('provide --ibm or --ebs')
    results = {'kind': 'trace-input-check'}
    if args.ibm:
        results['ibm'] = ibm(args.ibm)
    if args.ebs:
        results['ebs'] = ebs(args.ebs)
    print(json.dumps(results, indent=2))
