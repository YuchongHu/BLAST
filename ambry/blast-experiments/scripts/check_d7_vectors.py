#!/usr/bin/env python3
"""Independent D7 fixture oracle. Read historical keys, never invoke Java or rewrite input files."""

import argparse
import json
import math
from pathlib import Path
import struct

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "scale16-profile-a"
VERSION = "blast-wrh-v1"
WRH, SAMPLE = 0x424C5354, 0x424C5344
MASK = (1 << 64) - 1


def rotate(x, n):
    x &= MASK
    return ((x << n) | (x >> (64 - n))) & MASK


def finalize(x):
    x = ((x ^ (x >> 33)) * 0xFF51AFD7ED558CCD) & MASK
    x = ((x ^ (x >> 33)) * 0xC4CEB9FE1A85EC53) & MASK
    return x ^ (x >> 33)


def murmur(data, seed):
    """Low 64 bits of Austin Appleby's public-domain MurmurHash3 x64_128."""
    a = b = seed
    c, d = 0x87C37B91114253D5, 0x4CF5AD432745937F
    for offset in range(0, len(data), 16):
        chunk = data[offset:offset + 16]
        x, y = struct.unpack("<QQ", chunk.ljust(16, b"\0"))
        a ^= (rotate(x * c, 31) * d) & MASK
        if len(chunk) == 16:
            a = ((rotate(a, 27) + b) * 5 + 0x52DCE729) & MASK
        b ^= (rotate(y * d, 33) * c) & MASK
        if len(chunk) == 16:
            b = ((rotate(b, 31) + a) * 5 + 0x38495AB5) & MASK
    a ^= len(data)
    b ^= len(data)
    a = (a + b) & MASK
    b = (b + a) & MASK
    return (finalize(a) + finalize(b)) & MASK


def generate():
    # Check tail, full block and little-endian pair cases against independent reference digests.
    for data, seed, expected in [
        (b"abc", 0, 13012657714217449575),
        (b"abcdefghijklmnopq", 1, 7369688084608427973),
        (struct.pack("<QQ", 1, 0), SAMPLE, 1178799008166795109),
    ]:
        if murmur(data, seed) != expected:
            raise ValueError("Murmur3 reference mismatch")

    layout = json.loads((FIXTURE / "weights.json").read_text())
    old = json.loads((FIXTURE / "d7_golden_vectors.json").read_text())
    keys = [v["mappingKey"] for v in old["vectors"]]
    if old["d"] != 7 or len(keys) != 100 or len(set(keys)) != 100:
        raise ValueError("Expected 100 distinct historical D7 keys")
    weights = layout["weights"]
    ids = sorted(weights)
    prefix = f'{VERSION}\0{layout["layoutFingerprint"]}\0'
    sample_seed = murmur((prefix + "candidates").encode(), SAMPLE)
    seeds = {i: murmur((prefix + i).encode(), WRH) for i in ids}

    def select(key):
        key_hash = murmur(f"{VERSION}\0key\0{key}".encode(), WRH)
        candidates = set()
        draw = 0
        while len(candidates) < 7:
            value = murmur(struct.pack("<QQ", key_hash ^ sample_seed, draw), SAMPLE)
            candidates.add(ids[value % len(ids)])
            draw += 1

        def score(i):
            value = murmur(struct.pack("<QQ", key_hash, seeds[i]), WRH)
            return weights[i] / -math.log(((value >> 11) + 0.5) / (1 << 53))

        return max(sorted(candidates), key=score)

    return {
        "selectorVersion": VERSION, "hash": "MurmurHash3-x64-128", "d": 7,
        "vectors": [{"mappingKey": key, "selectedPartition": select(key)} for key in keys],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--emit", action="store_true", help="write fresh current vectors to stdout")
    args = parser.parse_args()
    result = generate()
    if args.emit:
        print(json.dumps(result, indent=2))
    elif result != json.loads((FIXTURE / "d7_murmur3_vectors.json").read_text()):
        raise SystemExit("D7 fixture mismatch. Use --emit to inspect the independent result.")
    else:
        print("D7 MurmurHash3 reference matched 100/100 keys.")
