// -*- mode:C++; tab-width:8; c-basic-offset:2; indent-tabs-mode:nil -*-
// vim: ts=8 sw=2 smarttab
/*
 * Known-answer tests for MurmurHash3, the hash BLAST uses for object placement
 * (§5). Placement depends on these values byte for byte, so they are pinned
 * against an independent implementation rather than against our own output.
 */

#include "osd/murmur3.h"

#include <cstdint>
#include <string>

#include <gtest/gtest.h>

namespace {

// Reference values produced by Guava 31.1-jre Hashing.murmur3_128(seed),
// which is an independent implementation of the same algorithm.
const struct { const char* input; uint32_t seed; uint64_t h1; uint64_t h2; }
    GUAVA_VECTORS[] = {
    {"", 0u, 0x0000000000000000ull, 0x0000000000000000ull},
    {"a", 0u, 0x85555565f6597889ull, 0xe6b53a48510e895aull},
    {"ab", 0u, 0x938b11ea16ed1b2eull, 0xe65ea7019b52d4adull},
    {"abc", 0u, 0xb4963f3f3fad7867ull, 0x3ba2744126ca2d52ull},
    {"abcd", 0u, 0xb87bb7d64656cd4full, 0xf2003e886073e875ull},
    {"abcdefgh", 0u, 0xcc8a0ab037ef8c02ull, 0x48890d60eb6940a1ull},
    {"abcdefghijklmnop", 0u, 0xc4ca3ca3224cb723ull, 0x4333d695b331eb1aull},
    {"abcdefghijklmnopq", 0u, 0x7564747f88bda657ull, 0xecda499da1110de4ull},
    {"hello world", 0u, 0x533f6046eb7f610eull, 0xab97467d60eb63b1ull},
    {"10000000001.00000002", 0u, 0x76aea2a3321a8bbcull, 0x6c904672896df28bull},
    {"0:10000000001.00000002", 0u, 0xff392736e7070250ull, 0x51643cea7591f253ull},
    {"8191:rbd_data.10000000001.00000ff2", 0u, 0xf1a91d4b0cc1b82aull, 0x94c25bb98de61448ull},
    {"", 1u, 0x4610abe56eff5cb5ull, 0x51622daa78f83583ull},
    {"a", 1u, 0x47eae1073748cf70ull, 0x6be0518ad2ed3728ull},
    {"ab", 1u, 0x9370e98468f5948cull, 0xe62a56363f63c769ull},
    {"abc", 1u, 0x9c88be4e9a8a61f0ull, 0xca12c88bf31b256cull},
    {"abcd", 1u, 0x53b0edab77ffba4bull, 0x91c087f92e3ab577ull},
    {"abcdefgh", 1u, 0x16c08ff0c10bb14eull, 0x65df722c5b7b072dull},
    {"abcdefghijklmnop", 1u, 0x5e10a4a0eb1c64efull, 0x0207d437e44c438dull},
    {"abcdefghijklmnopq", 1u, 0x664664444483a7c5ull, 0xd8432e08b5c6c5a0ull},
    {"hello world", 1u, 0xd18e465a6a1e2de0ull, 0xa83512a45e28fd55ull},
    {"10000000001.00000002", 1u, 0xe84463f43aca761full, 0x756002e8c2864315ull},
    {"0:10000000001.00000002", 1u, 0x60d95f11f5fbd785ull, 0x156ac289420c3943ull},
    {"8191:rbd_data.10000000001.00000ff2", 1u, 0x63dc7609feb741beull, 0x8ef976fe0610a11bull},
    {"", 625341585u, 0x78b3704887aa0362ull, 0x2d8689325b4ae658ull},
    {"a", 625341585u, 0xdec78cf99356b71bull, 0x1a3c67d0f494747full},
    {"ab", 625341585u, 0xc888667a3bd16c68ull, 0x243a0c862c65f53bull},
    {"abc", 625341585u, 0x7bbb7125a8324aa5ull, 0x67045005310a4c68ull},
    {"abcd", 625341585u, 0xab892a783fceb87bull, 0xbc8e03cea1ebe837ull},
    {"abcdefgh", 625341585u, 0xa7c6833c8bccb0e8ull, 0xf04c3d07ac739ad2ull},
    {"abcdefghijklmnop", 625341585u, 0xf7fff60255bb7d0bull, 0xb6a31fc8c421f421ull},
    {"abcdefghijklmnopq", 625341585u, 0x102537be6c4541eaull, 0x8245998bf614d523ull},
    {"hello world", 625341585u, 0xc07b2e2f466391c5ull, 0xa598063172c759baull},
    {"10000000001.00000002", 625341585u, 0xe5291c94050207fbull, 0x6b957540f1d06685ull},
    {"0:10000000001.00000002", 625341585u, 0xc577047784877fc2ull, 0x5708c4af73b3b74full},
    {"8191:rbd_data.10000000001.00000ff2", 625341585u, 0xd12f331f377066b2ull, 0xf20e3c6d0f97e68eull},
};

} // namespace

TEST(Murmur3, MatchesGuavaOnKnownInputs)
{
  for (const auto& vector : GUAVA_VECTORS) {
    const std::string input(vector.input);
    const ceph_murmur3::Hash128 hash =
        ceph_murmur3::hash_x64_128(input.data(), input.size(), vector.seed);

    EXPECT_EQ(vector.h1, hash.h1)
        << "h1 for \"" << vector.input << "\" seed " << vector.seed;
    EXPECT_EQ(vector.h2, hash.h2)
        << "h2 for \"" << vector.input << "\" seed " << vector.seed;
  }
}

TEST(Murmur3, HashesTheEmptyInputToZeroUnderSeedZero)
{
  const ceph_murmur3::Hash128 hash = ceph_murmur3::hash_x64_128("", 0, 0);
  EXPECT_EQ(0u, hash.h1);
  EXPECT_EQ(0u, hash.h2);
}

TEST(Murmur3, ReadsTheInputInLittleEndianRegardlessOfHost)
{
  // The block loads are assembled byte by byte so that a big-endian daemon
  // computes the same placement as a little-endian one.
  const unsigned char bytes[16] = {0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07,
                                   0x08, 0x09, 0x0a, 0x0b, 0x0c, 0x0d, 0x0e,
                                   0x0f, 0x10};
  const ceph_murmur3::Hash128 hash = ceph_murmur3::hash_x64_128(bytes, 16, 0);

  // Guava, on this same input.
  EXPECT_EQ(0xb2c94760ef740fe0ull, hash.h1);
  EXPECT_EQ(0x892f5d8512b98935ull, hash.h2);
}

TEST(Murmur3, SeparatesKeysThatDifferOnlyInLength)
{
  EXPECT_NE(ceph_murmur3::hash64("abc", 0), ceph_murmur3::hash64("abcd", 0));
  EXPECT_NE(ceph_murmur3::hash64("abc", 0), ceph_murmur3::hash64("abc ", 0));
}

TEST(Murmur3, SeparatesIdenticalKeysUnderDifferentSeeds)
{
  EXPECT_NE(ceph_murmur3::hash64("abc", 0), ceph_murmur3::hash64("abc", 1));
}

TEST(Murmur3, ProducesUnitIntervalValuesStrictlyInsideZeroAndOne)
{
  // Equation (12) divides by -ln(u), so u must never be 0 or 1.
  for (int index = 0; index < 10000; ++index) {
    const double unit =
        ceph_murmur3::hash_to_unit_interval(std::to_string(index), 0);
    EXPECT_GT(unit, 0.0) << "index " << index;
    EXPECT_LT(unit, 1.0) << "index " << index;
  }
}
