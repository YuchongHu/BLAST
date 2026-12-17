// -*- mode:C++; tab-width:8; c-basic-offset:2; indent-tabs-mode:nil -*-
// vim: ts=8 sw=2 smarttab
/*
 * Tests for the d-choice PG sampler on the object mapping hot path (BLAST §4.2).
 */

#include "osd/pg_sample.h"

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <set>
#include <vector>

#include <gtest/gtest.h>

using ceph_pg_sample::sample_d_pgs;

TEST(PgSample, ReturnsExactlyDDistinctPgsInRange)
{
  for (unsigned n : {8u, 100u, 8192u}) {
    for (unsigned d : {1u, 2u, 7u, 20u}) {
      const std::vector<unsigned> pgs = sample_d_pgs(n, d, 12345);
      ASSERT_EQ(std::min(n, d), pgs.size()) << "n=" << n << " d=" << d;

      const std::set<unsigned> distinct(pgs.begin(), pgs.end());
      EXPECT_EQ(pgs.size(), distinct.size()) << "n=" << n << " d=" << d;
      for (unsigned pg : pgs) {
        EXPECT_LT(pg, n) << "n=" << n << " d=" << d;
      }
    }
  }
}

TEST(PgSample, SamplesTheSamePgsEveryTimeForTheSameKey)
{
  // Every I/O to an object re-runs the mapping, so a key must always land on
  // the same candidate set - otherwise a write and a later read disagree on
  // where the object lives.
  const uint64_t key_hash = 0xdeadbeefcafef00dULL;
  const std::vector<unsigned> first = sample_d_pgs(8192, 7, key_hash);

  for (int repeat = 0; repeat < 100; ++repeat) {
    EXPECT_EQ(first, sample_d_pgs(8192, 7, key_hash)) << "repeat " << repeat;
  }
}

TEST(PgSample, DifferentKeysGetDifferentCandidateSets)
{
  std::set<std::vector<unsigned>> seen;
  for (uint64_t key_hash = 0; key_hash < 1000; ++key_hash) {
    seen.insert(sample_d_pgs(8192, 7, key_hash));
  }
  EXPECT_GT(seen.size(), 990u);
}

TEST(PgSample, SpreadsCandidatesUniformlyOverThePgSpace)
{
  // Equation (13) assumes uniform sampling, i.e. P(PG in S) = d/n. With 20000
  // keys, n=100 and d=5 every PG should be drawn about 1000 times.
  const unsigned n = 100;
  const unsigned d = 5;
  const int keys = 20000;
  std::vector<int> hits(n, 0);

  for (int key = 0; key < keys; ++key) {
    for (unsigned pg : sample_d_pgs(n, d, uint64_t(key))) {
      ++hits[pg];
    }
  }

  for (unsigned pg = 0; pg < n; ++pg) {
    EXPECT_GT(hits[pg], 800) << "pg " << pg << " is under-sampled";
    EXPECT_LT(hits[pg], 1200) << "pg " << pg << " is over-sampled";
  }
}

TEST(PgSample, CostDoesNotGrowWithThePgCount)
{
  // The point of §4.2: mapping cost must depend on d, not on n. The previous
  // implementation built and shuffled a length-n vector per object, so a huge
  // pool would allocate gigabytes here.
  const unsigned d = 8;
  const int iterations = 10000;

  const auto start_small = std::chrono::steady_clock::now();
  for (int i = 0; i < iterations; ++i) {
    sample_d_pgs(1024, d, uint64_t(i));
  }
  const double small = std::chrono::duration<double>(
      std::chrono::steady_clock::now() - start_small).count();

  const auto start_huge = std::chrono::steady_clock::now();
  for (int i = 0; i < iterations; ++i) {
    sample_d_pgs(1000000000u, d, uint64_t(i));
  }
  const double huge = std::chrono::duration<double>(
      std::chrono::steady_clock::now() - start_huge).count();

  EXPECT_LT(huge, 1.0) << "sampling from a billion PGs took " << huge << "s";
  EXPECT_LT(huge, small * 4.0 + 0.05)
      << "cost grew with n: " << small << "s vs " << huge << "s";
}

TEST(PgSample, ReturnsEveryPgWhenDReachesThePgCount)
{
  const std::vector<unsigned> pgs = sample_d_pgs(6, 6, 99);

  std::vector<unsigned> sorted(pgs);
  std::sort(sorted.begin(), sorted.end());
  EXPECT_EQ((std::vector<unsigned>{0, 1, 2, 3, 4, 5}), sorted);
}

TEST(PgSample, ClampsDToThePgCount)
{
  const std::vector<unsigned> pgs = sample_d_pgs(4, 10, 99);

  EXPECT_EQ(4u, pgs.size());
  const std::set<unsigned> distinct(pgs.begin(), pgs.end());
  EXPECT_EQ(4u, distinct.size());
}

TEST(PgSample, StaysDistinctWhenDIsCloseToThePgCount)
{
  // The rejection path degrades as d approaches n, so this range must be
  // handled by the fallback rather than by retrying draws.
  for (unsigned d = 1; d <= 32; ++d) {
    const std::vector<unsigned> pgs = sample_d_pgs(32, d, uint64_t(d) * 7919);
    ASSERT_EQ(d, pgs.size()) << "d=" << d;
    const std::set<unsigned> distinct(pgs.begin(), pgs.end());
    EXPECT_EQ(pgs.size(), distinct.size()) << "d=" << d;
  }
}

TEST(PgSample, HandlesDegenerateInputs)
{
  EXPECT_TRUE(sample_d_pgs(0, 5, 1).empty());
  EXPECT_TRUE(sample_d_pgs(100, 0, 1).empty());
  EXPECT_EQ((std::vector<unsigned>{0}), sample_d_pgs(1, 1, 1));
}
