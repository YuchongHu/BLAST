// -*- mode:C++; tab-width:8; c-basic-offset:2; indent-tabs-mode:nil -*-
// vim: ts=8 sw=2 smarttab
/*
 * d-choice PG sampling for BLAST (§4.2).
 *
 * Weighted rendezvous hashing would have to score all n PGs per object, so
 * BLAST scores only d PGs sampled uniformly at random. This runs on every
 * object mapping, i.e. on every I/O, so its cost must depend on d alone and
 * never on the size of the pool.
 *
 * The sample is a pure function of the object's key hash: the same key must
 * always yield the same candidate set, or a write and a later read would
 * disagree on where the object lives.
 *
 * Header-only and free of Ceph dependencies so it can be unit-tested directly.
 */
#ifndef CEPH_OSD_PG_SAMPLE_H
#define CEPH_OSD_PG_SAMPLE_H

#include <algorithm>
#include <cstdint>
#include <vector>

#include "murmur3.h"

namespace ceph_pg_sample {

/// Seed separating the draw stream from the WRH scoring hash, so that which
/// PGs get sampled is uncorrelated with which of them scores highest.
constexpr uint32_t SAMPLE_SEED = 0x424c5344; // 'BLSD'

namespace detail {

/**
 * Draw number `counter` of the candidate stream for a key.
 *
 * MurmurHash3 over (key_hash, counter) rather than a stateful generator like
 * std::default_random_engine, whose type is implementation-defined: two
 * daemons built against different standard libraries would otherwise derive
 * different candidate sets from the same key and disagree about where an
 * object lives. Here the stream is fixed by the source and by the seed above.
 */
inline uint64_t draw(uint64_t key_hash, uint64_t counter)
{
  unsigned char buffer[16];
  for (int byte = 0; byte < 8; ++byte) {
    buffer[byte] = (unsigned char)(key_hash >> (8 * byte));
    buffer[8 + byte] = (unsigned char)(counter >> (8 * byte));
  }
  return ceph_murmur3::hash_x64_128(buffer, sizeof(buffer), SAMPLE_SEED).h1;
}

} // namespace detail

/**
 * Sample d distinct PGs from [0, n) as a deterministic function of key_hash.
 *
 * @param n        number of PGs in the pool
 * @param d        number of candidates to draw; clamped to n
 * @param key_hash hash of the object key, the only source of randomness
 * @return the sampled PG ids, in draw order
 */
inline std::vector<unsigned> sample_d_pgs(unsigned n,
                                          unsigned d,
                                          uint64_t key_hash)
{
  std::vector<unsigned> sampled;
  if (n == 0 || d == 0) {
    return sampled;
  }
  if (d > n) {
    d = n;
  }
  uint64_t counter = 0;

  if (d * 2 <= n) {
    // Draw with rejection. Each draw hits an already-taken PG with probability
    // below 1/2, so d PGs need fewer than 2d draws on average - and crucially
    // nothing here touches the other n - d PGs. The duplicate check is a
    // linear scan because it runs over at most d contiguous ids, which for the
    // d values §4.2 selects is cheaper than any hashed set.
    sampled.reserve(d);
    while (sampled.size() < d) {
      const unsigned candidate =
          unsigned(detail::draw(key_hash, counter++) % uint64_t(n));
      if (std::find(sampled.begin(), sampled.end(), candidate) ==
          sampled.end()) {
        sampled.push_back(candidate);
      }
    }
    return sampled;
  }

  // d is a large fraction of n, where rejection would start retrying often.
  // Here a partial Fisher-Yates over n candidates is the cheaper option, and
  // since n < 2d in this branch it is still linear in d.
  std::vector<unsigned> pool(n);
  for (unsigned i = 0; i < n; ++i) {
    pool[i] = i;
  }
  for (unsigned i = 0; i < d; ++i) {
    const unsigned j =
        i + unsigned(detail::draw(key_hash, counter++) % uint64_t(n - i));
    std::swap(pool[i], pool[j]);
  }
  pool.resize(d);
  return pool;
}

} // namespace ceph_pg_sample

#endif
