/*
 * Copyright 2024 LinkedIn Corp. All rights reserved.
 *
 * Licensed under the Apache License, Version 2.0 (the "License"); you may not use this file except in compliance with
 * the License. You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software distributed under the License is distributed on
 * an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 */
package com.github.ambry.clustermap;

import java.nio.charset.StandardCharsets;


/**
 * MurmurHash3 (x64, 128-bit), the hash BLAST uses to place blobs.
 *
 * <p>Ported from Austin Appleby's reference implementation, which is in the public domain. The digests are pinned in
 * {@code Murmur3HashTest} against an independent implementation of the same algorithm, and are byte-for-byte identical
 * to the Ceph prototype's {@code src/osd/murmur3.h} for the same inputs and seed.</p>
 *
 * <p>Placement depends on these values exactly, so the block loads are assembled byte by byte rather than read through
 * a buffer view: a frontend must compute the same partition for a blob regardless of the platform it runs on.</p>
 */
class Murmur3Hash {
  private static final long C1 = 0x87c37b91114253d5L;
  private static final long C2 = 0x4cf5ad432745937fL;

  private Murmur3Hash() {
  }

  /**
   * @param data the bytes to hash
   * @param seed hash seed, widened without sign extension as the reference implementation does
   * @return the two halves of the 128-bit digest, {@code h1} first
   */
  @SuppressWarnings("fallthrough") // the cascade through the tail cases is the algorithm
  static long[] hash128(byte[] data, int seed) {
    long h1 = seed & 0xffffffffL;
    long h2 = h1;
    int blockCount = data.length / 16;

    for (int block = 0; block < blockCount; block++) {
      long k1 = readLongLittleEndian(data, block * 16);
      long k2 = readLongLittleEndian(data, block * 16 + 8);

      k1 *= C1;
      k1 = Long.rotateLeft(k1, 31);
      k1 *= C2;
      h1 ^= k1;
      h1 = Long.rotateLeft(h1, 27);
      h1 += h2;
      h1 = h1 * 5 + 0x52dce729L;

      k2 *= C2;
      k2 = Long.rotateLeft(k2, 33);
      k2 *= C1;
      h2 ^= k2;
      h2 = Long.rotateLeft(h2, 31);
      h2 += h1;
      h2 = h2 * 5 + 0x38495ab5L;
    }

    int tail = blockCount * 16;
    long k1 = 0;
    long k2 = 0;
    switch (data.length & 15) {
      case 15:
        k2 ^= toUnsignedLong(data[tail + 14]) << 48;
        // fall through
      case 14:
        k2 ^= toUnsignedLong(data[tail + 13]) << 40;
        // fall through
      case 13:
        k2 ^= toUnsignedLong(data[tail + 12]) << 32;
        // fall through
      case 12:
        k2 ^= toUnsignedLong(data[tail + 11]) << 24;
        // fall through
      case 11:
        k2 ^= toUnsignedLong(data[tail + 10]) << 16;
        // fall through
      case 10:
        k2 ^= toUnsignedLong(data[tail + 9]) << 8;
        // fall through
      case 9:
        k2 ^= toUnsignedLong(data[tail + 8]);
        k2 *= C2;
        k2 = Long.rotateLeft(k2, 33);
        k2 *= C1;
        h2 ^= k2;
        // fall through
      case 8:
        k1 ^= toUnsignedLong(data[tail + 7]) << 56;
        // fall through
      case 7:
        k1 ^= toUnsignedLong(data[tail + 6]) << 48;
        // fall through
      case 6:
        k1 ^= toUnsignedLong(data[tail + 5]) << 40;
        // fall through
      case 5:
        k1 ^= toUnsignedLong(data[tail + 4]) << 32;
        // fall through
      case 4:
        k1 ^= toUnsignedLong(data[tail + 3]) << 24;
        // fall through
      case 3:
        k1 ^= toUnsignedLong(data[tail + 2]) << 16;
        // fall through
      case 2:
        k1 ^= toUnsignedLong(data[tail + 1]) << 8;
        // fall through
      case 1:
        k1 ^= toUnsignedLong(data[tail]);
        k1 *= C1;
        k1 = Long.rotateLeft(k1, 31);
        k1 *= C2;
        h1 ^= k1;
        break;
      default:
        break;
    }

    h1 ^= data.length;
    h2 ^= data.length;
    h1 += h2;
    h2 += h1;
    h1 = finalMix(h1);
    h2 = finalMix(h2);
    h1 += h2;
    h2 += h1;

    return new long[]{h1, h2};
  }

  /** Low 64 bits of the 128-bit digest of {@code data}. */
  static long hashBytes(byte[] data, int seed) {
    return hash128(data, seed)[0];
  }

  /** Low 64 bits of the 128-bit digest of {@code input} encoded as UTF-8. */
  static long hashString(String input, int seed) {
    return hashBytes(input.getBytes(StandardCharsets.UTF_8), seed);
  }

  /** Low 64 bits of the 128-bit digest of two longs laid out little-endian. */
  static long hashLongPair(long first, long second, int seed) {
    byte[] buffer = new byte[16];
    for (int index = 0; index < 8; index++) {
      buffer[index] = (byte) (first >>> (8 * index));
      buffer[8 + index] = (byte) (second >>> (8 * index));
    }
    return hashBytes(buffer, seed);
  }

  /** Little-endian 64-bit load, assembled byte by byte so the result does not depend on platform byte order. */
  private static long readLongLittleEndian(byte[] data, int offset) {
    return toUnsignedLong(data[offset]) | (toUnsignedLong(data[offset + 1]) << 8) | (toUnsignedLong(data[offset + 2])
        << 16) | (toUnsignedLong(data[offset + 3]) << 24) | (toUnsignedLong(data[offset + 4]) << 32) | (
        toUnsignedLong(data[offset + 5]) << 40) | (toUnsignedLong(data[offset + 6]) << 48) | (toUnsignedLong(
        data[offset + 7]) << 56);
  }

  private static long toUnsignedLong(byte value) {
    return value & 0xffL;
  }

  private static long finalMix(long value) {
    value ^= value >>> 33;
    value *= 0xff51afd7ed558ccdL;
    value ^= value >>> 33;
    value *= 0xc4ceb9fe1a85ec53L;
    value ^= value >>> 33;
    return value;
  }
}
