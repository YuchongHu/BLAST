// -*- mode:C++; tab-width:8; c-basic-offset:2; indent-tabs-mode:nil -*-
// vim: ts=8 sw=2 smarttab
/*
 * MurmurHash3 (x64, 128-bit), the hash BLAST uses for object placement (§5).
 *
 * Ported from Austin Appleby's reference implementation, which is in the
 * public domain. Verified against Guava's independent implementation in
 * test/osd/TestMurmur3.cc.
 *
 * Placement depends on these values exactly, so the block loads are assembled
 * byte by byte rather than read through a cast: a daemon must compute the same
 * PG for an object regardless of host endianness or of how its standard
 * library happens to hash strings.
 *
 * Header-only and free of Ceph dependencies so it can be unit-tested directly.
 */
#ifndef CEPH_OSD_MURMUR3_H
#define CEPH_OSD_MURMUR3_H

#include <cmath>
#include <cstddef>
#include <cstdint>
#include <string>

namespace ceph_murmur3 {

struct Hash128 {
  uint64_t h1;
  uint64_t h2;
};

namespace detail {

inline uint64_t rotl64(uint64_t x, int8_t r)
{
  return (x << r) | (x >> (64 - r));
}

/// Little-endian 64-bit load, assembled byte by byte so the result does not
/// depend on host endianness or pointer alignment.
inline uint64_t load64_le(const uint8_t* p)
{
  return uint64_t(p[0]) | (uint64_t(p[1]) << 8) | (uint64_t(p[2]) << 16) |
         (uint64_t(p[3]) << 24) | (uint64_t(p[4]) << 32) |
         (uint64_t(p[5]) << 40) | (uint64_t(p[6]) << 48) |
         (uint64_t(p[7]) << 56);
}

inline uint64_t fmix64(uint64_t k)
{
  k ^= k >> 33;
  k *= 0xff51afd7ed558ccdULL;
  k ^= k >> 33;
  k *= 0xc4ceb9fe1a85ec53ULL;
  k ^= k >> 33;
  return k;
}

} // namespace detail

/// MurmurHash3_x64_128 over an arbitrary byte range.
inline Hash128 hash_x64_128(const void* key, std::size_t len, uint32_t seed)
{
  const uint8_t* data = static_cast<const uint8_t*>(key);
  const std::size_t block_count = len / 16;

  uint64_t h1 = seed;
  uint64_t h2 = seed;
  const uint64_t c1 = 0x87c37b91114253d5ULL;
  const uint64_t c2 = 0x4cf5ad432745937fULL;

  for (std::size_t i = 0; i < block_count; ++i) {
    uint64_t k1 = detail::load64_le(data + i * 16);
    uint64_t k2 = detail::load64_le(data + i * 16 + 8);

    k1 *= c1;
    k1 = detail::rotl64(k1, 31);
    k1 *= c2;
    h1 ^= k1;
    h1 = detail::rotl64(h1, 27);
    h1 += h2;
    h1 = h1 * 5 + 0x52dce729;

    k2 *= c2;
    k2 = detail::rotl64(k2, 33);
    k2 *= c1;
    h2 ^= k2;
    h2 = detail::rotl64(h2, 31);
    h2 += h1;
    h2 = h2 * 5 + 0x38495ab5;
  }

  const uint8_t* tail = data + block_count * 16;
  uint64_t k1 = 0;
  uint64_t k2 = 0;
  switch (len & 15) {
  case 15: k2 ^= uint64_t(tail[14]) << 48; [[fallthrough]];
  case 14: k2 ^= uint64_t(tail[13]) << 40; [[fallthrough]];
  case 13: k2 ^= uint64_t(tail[12]) << 32; [[fallthrough]];
  case 12: k2 ^= uint64_t(tail[11]) << 24; [[fallthrough]];
  case 11: k2 ^= uint64_t(tail[10]) << 16; [[fallthrough]];
  case 10: k2 ^= uint64_t(tail[9]) << 8;   [[fallthrough]];
  case 9:
    k2 ^= uint64_t(tail[8]);
    k2 *= c2;
    k2 = detail::rotl64(k2, 33);
    k2 *= c1;
    h2 ^= k2;
    [[fallthrough]];
  case 8: k1 ^= uint64_t(tail[7]) << 56; [[fallthrough]];
  case 7: k1 ^= uint64_t(tail[6]) << 48; [[fallthrough]];
  case 6: k1 ^= uint64_t(tail[5]) << 40; [[fallthrough]];
  case 5: k1 ^= uint64_t(tail[4]) << 32; [[fallthrough]];
  case 4: k1 ^= uint64_t(tail[3]) << 24; [[fallthrough]];
  case 3: k1 ^= uint64_t(tail[2]) << 16; [[fallthrough]];
  case 2: k1 ^= uint64_t(tail[1]) << 8;  [[fallthrough]];
  case 1:
    k1 ^= uint64_t(tail[0]);
    k1 *= c1;
    k1 = detail::rotl64(k1, 31);
    k1 *= c2;
    h1 ^= k1;
    break;
  default:
    break;
  }

  h1 ^= uint64_t(len);
  h2 ^= uint64_t(len);
  h1 += h2;
  h2 += h1;
  h1 = detail::fmix64(h1);
  h2 = detail::fmix64(h2);
  h1 += h2;
  h2 += h1;

  return Hash128{h1, h2};
}

/// The low 64 bits of the 128-bit digest.
inline uint64_t hash64(const std::string& key, uint32_t seed)
{
  return hash_x64_128(key.data(), key.size(), seed).h1;
}

/**
 * Map a key into (0, 1), the uniform variate Equation (12) needs.
 *
 * Both endpoints are excluded: the WRH score divides by -ln(u), so u = 1 would
 * divide by zero and u = 0 would make the score infinite. Adding 0.5 and
 * dividing by 2^64 keeps the result strictly inside the interval whatever the
 * digest happens to be.
 */
inline double hash_to_unit_interval(const std::string& key, uint32_t seed)
{
  const uint64_t digest = hash64(key, seed);
  // Only the top 53 bits survive rounding into a double anyway, so shift them
  // down explicitly instead of relying on the conversion.
  const uint64_t mantissa = digest >> 11;
  return (double(mantissa) + 0.5) * (1.0 / 9007199254740992.0);
}

} // namespace ceph_murmur3

#endif
