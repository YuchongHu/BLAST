// -*- mode:C++; tab-width:8; c-basic-offset:2; indent-tabs-mode:nil -*-
// vim: ts=8 sw=2 smarttab
/*
 * Tests for the LSQR-based optimal PG weight solver (BLAST §4.1, Algorithm 1).
 */

#include "osd/pg_weight_lsqr.h"

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <limits>
#include <numeric>
#include <vector>

#include <gtest/gtest.h>

using ceph_pg_weight::LsqrStats;
using ceph_pg_weight::solve;

namespace {

// Target per-OSD load under r-way replication with weights summing to 1.
std::vector<double> target_load(size_t n_osds, int replication)
{
  return std::vector<double>(n_osds, double(replication) / double(n_osds));
}

// Per-OSD load actually produced by a weight vector, i.e. A * w.
std::vector<double> actual_load(const std::vector<std::vector<int>>& pg_to_osds,
                                size_t n_osds,
                                const std::vector<double>& w)
{
  std::vector<double> load(n_osds, 0.0);
  for (size_t pg = 0; pg < pg_to_osds.size(); ++pg) {
    for (int osd : pg_to_osds[pg]) {
      load[osd] += w[pg];
    }
  }
  return load;
}

// ||A w - b||^2, the objective of Algorithm 1.
double objective(const std::vector<std::vector<int>>& pg_to_osds,
                 size_t n_osds,
                 const std::vector<double>& w,
                 int replication)
{
  const std::vector<double> load = actual_load(pg_to_osds, n_osds, w);
  const std::vector<double> b = target_load(n_osds, replication);
  double sum = 0.0;
  for (size_t i = 0; i < n_osds; ++i) {
    sum += (load[i] - b[i]) * (load[i] - b[i]);
  }
  return sum;
}

// A layout whose OSDs carry very different numbers of PGs: OSDs 0-1 hold two
// PGs each, OSDs 2-3 hold four each. Uniform weights therefore overload 2-3.
std::vector<std::vector<int>> skewed_layout()
{
  return {{0, 1}, {0, 1}, {2, 3}, {2, 3}, {2, 3}, {2, 3}};
}

// Deterministic pseudo-random layout, mimicking a CRUSH mapping.
std::vector<std::vector<int>> pseudo_random_layout(size_t n_pgs,
                                                   size_t n_osds,
                                                   int replication)
{
  std::vector<std::vector<int>> pg_to_osds(n_pgs);
  uint64_t state = 0x9e3779b97f4a7c15ULL;
  for (size_t pg = 0; pg < n_pgs; ++pg) {
    while (pg_to_osds[pg].size() < size_t(replication)) {
      state = state * 6364136223846793005ULL + 1442695040888963407ULL;
      int osd = int((state >> 33) % n_osds);
      if (std::find(pg_to_osds[pg].begin(), pg_to_osds[pg].end(), osd) ==
          pg_to_osds[pg].end()) {
        pg_to_osds[pg].push_back(osd);
      }
    }
  }
  return pg_to_osds;
}

const double kDamp = 1e-6;

} // namespace

TEST(PgWeightLsqr, WeightsSumToOne)
{
  const auto pg_to_osds = skewed_layout();
  std::vector<double> w;

  ASSERT_EQ(0, solve(4, pg_to_osds, target_load(4, 2), kDamp, w, nullptr));

  ASSERT_EQ(pg_to_osds.size(), w.size());
  EXPECT_NEAR(1.0, std::accumulate(w.begin(), w.end(), 0.0), 1e-12);
}

TEST(PgWeightLsqr, WeightsAreStrictlyPositive)
{
  const auto pg_to_osds = pseudo_random_layout(1024, 32, 3);
  std::vector<double> w;

  ASSERT_EQ(0, solve(32, pg_to_osds, target_load(32, 3), kDamp, w, nullptr));

  for (size_t pg = 0; pg < w.size(); ++pg) {
    EXPECT_GT(w[pg], 0.0) << "pg " << pg << " got a non-positive weight";
  }
}

TEST(PgWeightLsqr, EqualizesLoadOnSkewedLayout)
{
  const auto pg_to_osds = skewed_layout();
  std::vector<double> w;

  ASSERT_EQ(0, solve(4, pg_to_osds, target_load(4, 2), kDamp, w, nullptr));

  // Under-loaded OSDs 0-1 hold two PGs, so each of those PGs must attract
  // twice the share of the four PGs on the over-loaded OSDs 2-3.
  EXPECT_NEAR(0.25, w[0], 1e-6);
  EXPECT_NEAR(0.25, w[1], 1e-6);
  EXPECT_NEAR(0.125, w[2], 1e-6);
  EXPECT_NEAR(0.125, w[3], 1e-6);
  EXPECT_NEAR(0.125, w[4], 1e-6);
  EXPECT_NEAR(0.125, w[5], 1e-6);

  const std::vector<double> load = actual_load(pg_to_osds, 4, w);
  for (size_t osd = 0; osd < 4; ++osd) {
    EXPECT_NEAR(0.5, load[osd], 1e-6) << "osd " << osd << " is not balanced";
  }
}

TEST(PgWeightLsqr, BeatsUniformWeightsOnSkewedLayout)
{
  const auto pg_to_osds = skewed_layout();
  const std::vector<double> uniform(pg_to_osds.size(), 1.0 / pg_to_osds.size());
  std::vector<double> w;

  ASSERT_EQ(0, solve(4, pg_to_osds, target_load(4, 2), kDamp, w, nullptr));

  EXPECT_LT(objective(pg_to_osds, 4, w, 2),
            objective(pg_to_osds, 4, uniform, 2) / 1000.0);
}

TEST(PgWeightLsqr, ReachesTargetLoadOnUnderdeterminedLayout)
{
  // 1024 PGs over 32 OSDs is massively underdetermined, so a zero-residual
  // weight vector exists and the solver is expected to find it.
  const auto pg_to_osds = pseudo_random_layout(1024, 32, 3);
  std::vector<double> w;
  LsqrStats stats;

  ASSERT_EQ(0, solve(32, pg_to_osds, target_load(32, 3), kDamp, w, &stats));

  EXPECT_LT(objective(pg_to_osds, 32, w, 3), 1e-16);
  EXPECT_GT(stats.iterations, 0);
  EXPECT_EQ(0, stats.floored_count);
  EXPECT_EQ(0, stats.capped_count);
}

TEST(PgWeightLsqr, ScalesToProductionPgCount)
{
  // 256 OSDs / 8192 PGs is the 64-node cluster of the BLAST evaluation. The
  // previous OSQP path materialised a dense 8192x8192 Hessian (537 MB) here.
  const auto pg_to_osds = pseudo_random_layout(8192, 256, 3);
  std::vector<double> w;

  const auto start = std::chrono::steady_clock::now();
  ASSERT_EQ(0, solve(256, pg_to_osds, target_load(256, 3), kDamp, w, nullptr));
  const double elapsed =
      std::chrono::duration<double>(std::chrono::steady_clock::now() - start)
          .count();

  EXPECT_LT(objective(pg_to_osds, 256, w, 3), 1e-16);
  EXPECT_LT(elapsed, 1.0) << "weight optimization took " << elapsed << "s";
}

TEST(PgWeightDChoice, SelectionProbabilityIsUniformUnderUniformWeights)
{
  // Equation (13): P(PGj) = d*w[j] / (n*w[j] + (d-1)). With w[j] = 1/n this
  // collapses to 1/n for every d, so sampling cannot skew a flat weighting.
  const std::vector<double> uniform(4, 0.25);

  for (int d = 1; d <= 4; ++d) {
    const std::vector<double> p =
        ceph_pg_weight::selection_probabilities(uniform, d);
    ASSERT_EQ(4u, p.size());
    double total = 0.0;
    for (double value : p) {
      EXPECT_NEAR(0.25, value, 1e-12) << "d=" << d;
      total += value;
    }
    EXPECT_NEAR(1.0, total, 1e-12) << "d=" << d;
  }
}

TEST(PgWeightDChoice, SelectionProbabilityFavoursHeavierPgs)
{
  const std::vector<double> weights = {0.5, 0.25, 0.25};
  const std::vector<double> p = ceph_pg_weight::selection_probabilities(weights, 2);

  // d*w/(n*w + d - 1) with n=3, d=2: 1.0/2.5 vs 0.5/1.75
  EXPECT_NEAR(0.4, p[0], 1e-12);
  EXPECT_NEAR(0.285714285714286, p[1], 1e-12);
  EXPECT_GT(p[0], p[1]);
}

TEST(PgWeightDChoice, ImbalanceMatchesEquationOnUniformSelection)
{
  // Uniform selection over the skewed layout puts 4/6 of the objects on OSDs
  // 2-3 and 2/6 on OSDs 0-1, so lambda = (m/r)*max - 1 = 2*(4/6) - 1 = 1/3.
  const auto pg_to_osds = skewed_layout();
  const std::vector<double> p(pg_to_osds.size(), 1.0 / pg_to_osds.size());

  EXPECT_NEAR(1.0 / 3.0,
              ceph_pg_weight::imbalance(p, pg_to_osds, 4, 2),
              1e-12);
}

TEST(PgWeightDChoice, ImbalanceVanishesUnderOptimalWeights)
{
  const auto pg_to_osds = skewed_layout();
  std::vector<double> w;
  ASSERT_EQ(0, solve(4, pg_to_osds, target_load(4, 2), kDamp, w, nullptr));

  EXPECT_NEAR(0.0, ceph_pg_weight::imbalance(w, pg_to_osds, 4, 2), 1e-9);
}

TEST(PgWeightDChoice, ImbalanceIsNonIncreasingInD)
{
  // §4.2 relies on lambda being non-increasing in d for the linear search for
  // the smallest qualifying d to be sound.
  const auto pg_to_osds = pseudo_random_layout(1024, 32, 3);
  std::vector<double> w;
  ASSERT_EQ(0, solve(32, pg_to_osds, target_load(32, 3), kDamp, w, nullptr));

  double previous = std::numeric_limits<double>::max();
  for (int d = 1; d <= 64; ++d) {
    const std::vector<double> p = ceph_pg_weight::selection_probabilities(w, d);
    const double lambda = ceph_pg_weight::imbalance(p, pg_to_osds, 32, 3);
    EXPECT_LE(lambda, previous + 1e-12) << "lambda rose at d=" << d;
    previous = lambda;
  }
}

TEST(PgWeightProjection, LeavesAFeasiblePointUnchanged)
{
  std::vector<double> x = {0.25, 0.25, 0.5};
  int floored = -1;
  int capped = -1;

  ASSERT_EQ(0, ceph_pg_weight::project_to_bounded_simplex(x, 0.0, 1.0,
                                                          &floored, &capped));

  EXPECT_EQ((std::vector<double>{0.25, 0.25, 0.5}), x);
  EXPECT_EQ(0, floored);
  EXPECT_EQ(0, capped);
}

TEST(PgWeightProjection, CapsTheDominantEntryAndRedistributesTheExcess)
{
  // clamp(x - tau, 0, 0.5) sums to 1 at tau = -0.15, giving [0.5, .25, .25].
  std::vector<double> x = {0.8, 0.1, 0.1};
  int floored = 0;
  int capped = 0;

  ASSERT_EQ(0, ceph_pg_weight::project_to_bounded_simplex(x, 0.0, 0.5,
                                                          &floored, &capped));

  EXPECT_NEAR(0.5, x[0], 1e-12);
  EXPECT_NEAR(0.25, x[1], 1e-12);
  EXPECT_NEAR(0.25, x[2], 1e-12);
  EXPECT_NEAR(1.0, std::accumulate(x.begin(), x.end(), 0.0), 1e-12);
  EXPECT_EQ(1, capped);
  EXPECT_EQ(0, floored);
}

TEST(PgWeightProjection, RaisesEntriesToTheFloorAndTakesItFromTheRest)
{
  // clamp(x - tau, 0.1, 1) sums to 1 at tau = 0.1, giving [0.8, 0.1, 0.1].
  std::vector<double> x = {0.9, 0.05, 0.05};
  int floored = 0;
  int capped = 0;

  ASSERT_EQ(0, ceph_pg_weight::project_to_bounded_simplex(x, 0.1, 1.0,
                                                          &floored, &capped));

  EXPECT_NEAR(0.8, x[0], 1e-12);
  EXPECT_NEAR(0.1, x[1], 1e-12);
  EXPECT_NEAR(0.1, x[2], 1e-12);
  EXPECT_NEAR(1.0, std::accumulate(x.begin(), x.end(), 0.0), 1e-12);
  EXPECT_EQ(2, floored);
  EXPECT_EQ(0, capped);
}

TEST(PgWeightProjection, RejectsBoundsThatCannotMeetTheSimplex)
{
  int floored = 0;
  int capped = 0;

  // n*lo > 1: the floor alone already overshoots a total weight of 1.
  std::vector<double> too_high_a_floor = {0.4, 0.3, 0.3};
  EXPECT_LT(ceph_pg_weight::project_to_bounded_simplex(too_high_a_floor, 0.5,
                                                       1.0, &floored, &capped),
            0);

  // n*hi < 1: the cap alone cannot reach a total weight of 1.
  std::vector<double> too_low_a_cap = {0.4, 0.3, 0.3};
  EXPECT_LT(ceph_pg_weight::project_to_bounded_simplex(too_low_a_cap, 0.0, 0.2,
                                                       &floored, &capped),
            0);
}

TEST(PgWeightLsqr, WeightsRespectTheBoxConstraints)
{
  const auto pg_to_osds = pseudo_random_layout(1024, 32, 3);
  std::vector<double> w;

  ASSERT_EQ(0, solve(32, pg_to_osds, target_load(32, 3), kDamp, w, nullptr));

  const double cap = ceph_pg_weight::WEIGHT_CAP_FACTOR / double(w.size());
  for (size_t pg = 0; pg < w.size(); ++pg) {
    EXPECT_GE(w[pg], ceph_pg_weight::WEIGHT_FLOOR) << "pg " << pg;
    EXPECT_LE(w[pg], cap) << "pg " << pg;
  }
}

TEST(PgWeightLsqr, DoesNotDisturbAnAlreadyFeasibleOptimum)
{
  // The skewed layout's optimum sits well inside the box, so enforcing the
  // constraints must not move it off the least-squares solution.
  const auto pg_to_osds = skewed_layout();
  std::vector<double> w;
  LsqrStats stats;

  ASSERT_EQ(0, solve(4, pg_to_osds, target_load(4, 2), kDamp, w, &stats));

  EXPECT_EQ(0, stats.floored_count);
  EXPECT_EQ(0, stats.capped_count);
  EXPECT_NEAR(0.25, w[0], 1e-9);
  EXPECT_NEAR(0.125, w[2], 1e-9);
}

TEST(PgWeightLsqr, CapsAPgThatWouldOtherwiseDominate)
{
  // OSD 0 carries a single PG while OSD 1 carries 99, so balancing exactly
  // would hand PG 0 half of all writes - 50x the average share.
  std::vector<std::vector<int>> pg_to_osds = {{0}};
  for (int pg = 1; pg < 100; ++pg) {
    pg_to_osds.push_back({1});
  }
  std::vector<double> w;
  LsqrStats stats;

  ASSERT_EQ(0, solve(2, pg_to_osds, target_load(2, 1), kDamp, w, &stats));

  const double cap = ceph_pg_weight::WEIGHT_CAP_FACTOR / double(w.size());
  EXPECT_EQ(1, stats.capped_count);
  EXPECT_NEAR(cap, w[0], 1e-12);
  EXPECT_NEAR(1.0, std::accumulate(w.begin(), w.end(), 0.0), 1e-12);
  for (size_t pg = 0; pg < w.size(); ++pg) {
    EXPECT_LE(w[pg], cap) << "pg " << pg;
  }
}

TEST(PgWeightCompact, RenumbersSparseOsdIdsToContiguousRange)
{
  // CRUSH hands back cluster-wide OSD ids; only the ones carrying this pool
  // become rows of A, renumbered in id order.
  std::vector<std::vector<int>> pg_to_osds = {{20, 5}, {9, 20}};

  const int n_osds = ceph_pg_weight::compact_osd_ids(pg_to_osds, -1);

  EXPECT_EQ(3, n_osds);
  EXPECT_EQ((std::vector<int>{2, 0}), pg_to_osds[0]);
  EXPECT_EQ((std::vector<int>{1, 2}), pg_to_osds[1]);
}

TEST(PgWeightCompact, DropsSentinelSlotsWithoutConsumingAnOsdIndex)
{
  // An undersized EC PG reports a sentinel for the replica slots CRUSH could
  // not fill. Those slots load no OSD and must not become a column entry.
  const int sentinel = 0x7fffffff;
  std::vector<std::vector<int>> pg_to_osds = {{3, sentinel, 7}, {7, 3}};

  const int n_osds = ceph_pg_weight::compact_osd_ids(pg_to_osds, sentinel);

  EXPECT_EQ(2, n_osds);
  EXPECT_EQ((std::vector<int>{0, 1}), pg_to_osds[0]);
  EXPECT_EQ((std::vector<int>{1, 0}), pg_to_osds[1]);
}

TEST(PgWeightCompact, RejectsPgLeftWithNoOsds)
{
  const int sentinel = 0x7fffffff;
  std::vector<std::vector<int>> pg_to_osds = {{3}, {sentinel, sentinel}};

  EXPECT_LT(ceph_pg_weight::compact_osd_ids(pg_to_osds, sentinel), 0);
}

TEST(PgWeightCompact, CompactedLayoutFeedsTheSolver)
{
  // The renumbering has to leave indices the solver can use as row numbers.
  const int sentinel = 0x7fffffff;
  std::vector<std::vector<int>> pg_to_osds = {
      {40, 41}, {40, 41}, {42, 43}, {42, 43}, {42, 43}, {42, 43, sentinel}};

  const int n_osds = ceph_pg_weight::compact_osd_ids(pg_to_osds, sentinel);
  ASSERT_EQ(4, n_osds);

  std::vector<double> w;
  ASSERT_EQ(0, solve(n_osds, pg_to_osds, target_load(n_osds, 2), kDamp, w,
                     nullptr));
  EXPECT_NEAR(0.25, w[0], 1e-6);
  EXPECT_NEAR(0.125, w[2], 1e-6);
}

TEST(PgWeightLsqr, RejectsEmptyLayout)
{
  std::vector<double> w;
  EXPECT_LT(solve(4, {}, target_load(4, 2), kDamp, w, nullptr), 0);
}

TEST(PgWeightLsqr, RejectsTargetOfWrongLength)
{
  const auto pg_to_osds = skewed_layout();
  std::vector<double> w;
  EXPECT_LT(solve(4, pg_to_osds, target_load(3, 2), kDamp, w, nullptr), 0);
}

// ---------------------------------------------------------------------------
// §4.3 multi-version compensation weights
// ---------------------------------------------------------------------------

namespace {

using ceph_pg_weight::prior_version_t;

// Per-OSD utilization after every prior version plus one incoming batch that
// carries the cluster from u_i up to target_utilization.
std::vector<double> projected_utilization(
    const std::vector<std::vector<int>>& pg_to_osds,
    size_t n_osds,
    int replication,
    const std::vector<prior_version_t>& priors,
    const std::vector<double>& incoming_weights,
    double target_utilization)
{
  const double scale = double(n_osds) / double(replication);
  std::vector<double> utilization(n_osds, 0.0);
  double consumed = 0.0;
  for (const prior_version_t& prior : priors) {
    const std::vector<double> load =
        actual_load(pg_to_osds, n_osds, *prior.weights);
    for (size_t osd = 0; osd < n_osds; ++osd) {
      utilization[osd] += prior.utilization_delta * scale * load[osd];
    }
    consumed += prior.utilization_delta;
  }
  const std::vector<double> load =
      actual_load(pg_to_osds, n_osds, incoming_weights);
  for (size_t osd = 0; osd < n_osds; ++osd) {
    utilization[osd] += (target_utilization - consumed) * scale * load[osd];
  }
  return utilization;
}

double spread(const std::vector<double>& values)
{
  double lo = values[0];
  double hi = values[0];
  for (double value : values) {
    lo = std::min(lo, value);
    hi = std::max(hi, value);
  }
  return hi - lo;
}

// Move every PG off `victim` onto the lowest-numbered OSD it does not already
// use, the way CRUSH remaps when an OSD is marked out. `victim` must be the
// highest OSD id so the survivors stay a contiguous [0, n_osds - 1).
std::vector<std::vector<int>> layout_without_osd(
    const std::vector<std::vector<int>>& pg_to_osds, int victim)
{
  std::vector<std::vector<int>> remapped(pg_to_osds);
  for (std::vector<int>& osds : remapped) {
    for (int& osd : osds) {
      if (osd != victim) {
        continue;
      }
      for (int candidate = 0; candidate < victim; ++candidate) {
        if (std::find(osds.begin(), osds.end(), candidate) == osds.end()) {
          osd = candidate;
          break;
        }
      }
    }
  }
  return remapped;
}

// PG j lives alone on OSD j. Lets a weight vector be read straight off the
// per-OSD load, which makes the arithmetic below checkable by hand.
std::vector<std::vector<int>> one_pg_per_osd(int n_osds)
{
  std::vector<std::vector<int>> pg_to_osds;
  for (int osd = 0; osd < n_osds; ++osd) {
    pg_to_osds.push_back({osd});
  }
  return pg_to_osds;
}

} // namespace

TEST(PgWeightCompensation, ReproducesThePlainTargetWhenNothingWasWrittenYet)
{
  // Version 0 has no history to compensate for, so its target is just b.
  const auto pg_to_osds = skewed_layout();
  std::vector<double> b;

  ASSERT_EQ(0, ceph_pg_weight::compensation_target(pg_to_osds, 4, 2, {}, 1.0, b));

  EXPECT_EQ(target_load(4, 2), b);
}

TEST(PgWeightCompensation, ScalesTheDeficitByTheRemainingCapacityShare)
{
  // OSD 0 already holds 0.8 of its capacity and OSD 1 only 0.2, and just half
  // the cluster is still free. The incoming half must therefore be skewed
  // 0.2/0.8 - twice the bare deficit - to land both OSDs on 1.0.
  const auto pg_to_osds = one_pg_per_osd(2);
  const std::vector<double> w0 = {0.8, 0.2};
  const std::vector<prior_version_t> priors = {{0.5, &w0}};
  std::vector<double> b1;

  ASSERT_EQ(0, ceph_pg_weight::compensation_target(pg_to_osds, 2, 1, priors,
                                                   1.0, b1));

  EXPECT_NEAR(0.2, b1[0], 1e-12);
  EXPECT_NEAR(0.8, b1[1], 1e-12);

  const std::vector<double> final_utilization =
      projected_utilization(pg_to_osds, 2, 1, priors, b1, 1.0);
  EXPECT_NEAR(1.0, final_utilization[0], 1e-12);
  EXPECT_NEAR(1.0, final_utilization[1], 1e-12);
}

TEST(PgWeightCompensation, DroppingTheScalingWouldLeaveTheClusterSkewed)
{
  // Guards the correction itself. The paper's Step 2.3 omits the division by
  // the remaining capacity share; solving against that target under-corrects
  // and strands a double-digit imbalance, which is why the division is here.
  const auto pg_to_osds = one_pg_per_osd(2);
  const std::vector<double> w0 = {0.8, 0.2};
  const std::vector<prior_version_t> priors = {{0.5, &w0}};

  std::vector<double> unscaled = {0.5 - 0.5 * w0[0], 0.5 - 0.5 * w0[1]};
  // Project the way the solver actually does: the sum-constrained least
  // squares argmin shifts along the all-ones direction, it does not rescale.
  // (Rescaling would coincidentally land on the right answer here, which is
  // what makes this omission easy to miss.)
  const double total = unscaled[0] + unscaled[1];
  for (double& value : unscaled) {
    value += (1.0 - total) / 2.0;
  }
  ASSERT_NEAR(0.35, unscaled[0], 1e-12);

  const std::vector<double> skewed =
      projected_utilization(pg_to_osds, 2, 1, priors, unscaled, 1.0);
  EXPECT_GT(spread(skewed), 0.25) << "the uncorrected target should misbalance";

  std::vector<double> corrected;
  ASSERT_EQ(0, ceph_pg_weight::compensation_target(pg_to_osds, 2, 1, priors,
                                                   1.0, corrected));
  const std::vector<double> balanced =
      projected_utilization(pg_to_osds, 2, 1, priors, corrected, 1.0);
  EXPECT_LT(spread(balanced), 1e-12);
}

// Shared body for the two topology-change cases: write `filled` of the cluster
// under the original layout, fail OSD 31, compensate, and report both the
// resulting utilization spread and how far the box constraints had to bite.
namespace {

struct compensation_outcome {
  double compensated_spread;
  double uncompensated_spread;
  int floored_count;
};

compensation_outcome compensate_after_losing_an_osd(double filled)
{
  const auto before = pseudo_random_layout(1024, 32, 3);
  std::vector<double> w0;
  EXPECT_EQ(0, solve(32, before, target_load(32, 3), kDamp, w0, nullptr));
  const auto after = layout_without_osd(before, 31);

  // The data was written against 32 OSDs' capacity; losing one shrinks the
  // denominator, so the same bytes are a larger share of what remains. A
  // version therefore has to record absolute bytes, not a utilization ratio.
  const double prior_delta = filled * 32.0 / 31.0;
  const std::vector<prior_version_t> priors = {{prior_delta, &w0}};

  std::vector<double> b1;
  EXPECT_EQ(0, ceph_pg_weight::compensation_target(after, 31, 3, priors, 1.0,
                                                   b1));
  std::vector<double> w1;
  LsqrStats stats;
  EXPECT_EQ(0, solve(31, after, b1, kDamp, w1, &stats));

  return {spread(projected_utilization(after, 31, 3, priors, w1, 1.0)),
          spread(projected_utilization(after, 31, 3, priors, w0, 1.0)),
          stats.floored_count};
}

} // namespace

TEST(PgWeightCompensation, FlattensTheClusterWhenHeadroomRemains)
{
  // An OSD fails at 20% full. There is enough incoming data left to absorb the
  // whole deficit, so the compensating weights restore an exactly flat cluster
  // without any weight having to be clamped.
  const compensation_outcome outcome = compensate_after_losing_an_osd(0.2);

  EXPECT_EQ(0, outcome.floored_count);
  EXPECT_LT(outcome.compensated_spread, 1e-9);
  EXPECT_GT(outcome.uncompensated_spread, 0.5);
}

TEST(PgWeightCompensation, DegradesGracefullyWhenHeadroomRunsOut)
{
  // The same failure at 70% full. OSDs that absorbed the dead OSD's PGs would
  // have to take almost no new data, which the non-negativity floor forbids, so
  // the cluster cannot be fully re-flattened - the §4.4 convergence limit.
  // Compensation still helps substantially, and floored_count reports that the
  // result is no longer the least-squares optimum.
  const compensation_outcome outcome = compensate_after_losing_an_osd(0.7);

  EXPECT_GT(outcome.floored_count, 0);
  EXPECT_LT(outcome.compensated_spread, outcome.uncompensated_spread / 2.0);
}

TEST(PgWeightCompensation, RefusesWhenTheTargetUtilizationIsAlreadyReached)
{
  // Nothing is left to steer, so there is no compensating weight vector; the
  // caller has to keep the previous version rather than act on a garbage one.
  const auto pg_to_osds = one_pg_per_osd(2);
  const std::vector<double> w0 = {0.8, 0.2};
  std::vector<double> b1;

  EXPECT_LT(ceph_pg_weight::compensation_target(pg_to_osds, 2, 1, {{1.0, &w0}},
                                                1.0, b1),
            0);
  EXPECT_LT(ceph_pg_weight::compensation_target(pg_to_osds, 2, 1, {{1.5, &w0}},
                                                1.0, b1),
            0);
}

// ---------------------------------------------------------------------------
// §4.3 version selection
// ---------------------------------------------------------------------------

TEST(PgWeightVersionSelect, PicksTheLatestVersionPredatingTheObject)
{
  const std::vector<uint64_t> stamps = {100, 200, 300};

  EXPECT_EQ(0u, ceph_pg_weight::select_version_index(stamps, 150));
  EXPECT_EQ(1u, ceph_pg_weight::select_version_index(stamps, 250));
  EXPECT_EQ(2u, ceph_pg_weight::select_version_index(stamps, 350));
}

TEST(PgWeightVersionSelect, TreatsAVersionBoundaryAsBelongingToThatVersion)
{
  const std::vector<uint64_t> stamps = {100, 200, 300};

  EXPECT_EQ(0u, ceph_pg_weight::select_version_index(stamps, 100));
  EXPECT_EQ(1u, ceph_pg_weight::select_version_index(stamps, 200));
  EXPECT_EQ(2u, ceph_pg_weight::select_version_index(stamps, 300));
}

TEST(PgWeightVersionSelect, FallsBackToVersionZeroForAnUnknownCreationTime)
{
  // An unset timestamp means a caller that does not carry one. Version 0 never
  // changes, so those objects stay findable forever; mapping them under the
  // newest version instead would strand everything written before the last
  // topology change.
  const std::vector<uint64_t> stamps = {100, 200, 300};

  EXPECT_EQ(0u, ceph_pg_weight::select_version_index(stamps, 0));
  EXPECT_EQ(0u, ceph_pg_weight::select_version_index(stamps, 50));
}

TEST(PgWeightVersionSelect, HandlesASingleVersion)
{
  const std::vector<uint64_t> stamps = {100};

  EXPECT_EQ(0u, ceph_pg_weight::select_version_index(stamps, 0));
  EXPECT_EQ(0u, ceph_pg_weight::select_version_index(stamps, 100));
  EXPECT_EQ(0u, ceph_pg_weight::select_version_index(stamps, 1000));
}

// ---------------------------------------------------------------------------
// §4.2 Step 3: smallest d meeting an imbalance target
// ---------------------------------------------------------------------------

TEST(PgWeightMinimumD, ReturnsTheSmallestQualifyingD)
{
  const auto pg_to_osds = pseudo_random_layout(1024, 32, 3);
  std::vector<double> w;
  ASSERT_EQ(0, solve(32, pg_to_osds, target_load(32, 3), kDamp, w, nullptr));

  const double threshold = 0.03;
  const int d = ceph_pg_weight::find_minimum_d(w, pg_to_osds, 32, 3, threshold,
                                               1, 128);
  ASSERT_GT(d, 0);

  // d qualifies...
  const std::vector<double> at_d =
      ceph_pg_weight::selection_probabilities(w, d);
  EXPECT_LE(ceph_pg_weight::imbalance(at_d, pg_to_osds, 32, 3), threshold);
  // ...and nothing smaller does.
  if (d > 1) {
    const std::vector<double> below =
        ceph_pg_weight::selection_probabilities(w, d - 1);
    EXPECT_GT(ceph_pg_weight::imbalance(below, pg_to_osds, 32, 3), threshold);
  }
}

TEST(PgWeightMinimumD, NeedsALargerDForATighterThreshold)
{
  const auto pg_to_osds = pseudo_random_layout(1024, 32, 3);
  std::vector<double> w;
  ASSERT_EQ(0, solve(32, pg_to_osds, target_load(32, 3), kDamp, w, nullptr));

  const int loose = ceph_pg_weight::find_minimum_d(w, pg_to_osds, 32, 3, 0.10,
                                                   1, 256);
  const int tight = ceph_pg_weight::find_minimum_d(w, pg_to_osds, 32, 3, 0.01,
                                                   1, 256);
  ASSERT_GT(loose, 0);
  ASSERT_GT(tight, 0);
  EXPECT_GE(tight, loose);
}

TEST(PgWeightMinimumD, ReportsFailureWhenNoDInRangeQualifies)
{
  const auto pg_to_osds = pseudo_random_layout(1024, 32, 3);
  std::vector<double> w;
  ASSERT_EQ(0, solve(32, pg_to_osds, target_load(32, 3), kDamp, w, nullptr));

  // No sampling depth reaches a zero imbalance, so the caller must be told
  // rather than handed a d that silently misses the target.
  EXPECT_LT(ceph_pg_weight::find_minimum_d(w, pg_to_osds, 32, 3, 0.0, 1, 64), 0);
}

// ---------------------------------------------------------------------------
// Placement fingerprint, the change-detection signal for §4.3
// ---------------------------------------------------------------------------

TEST(PgPlacementFingerprint, IsStableForAnUnchangedMapping)
{
  const auto pg_to_osds = pseudo_random_layout(1024, 32, 3);
  EXPECT_EQ(ceph_pg_weight::pg_placement_fingerprint(pg_to_osds),
            ceph_pg_weight::pg_placement_fingerprint(pg_to_osds));
}

TEST(PgPlacementFingerprint, ChangesWhenAnOsdLosesItsPgs)
{
  const auto before = pseudo_random_layout(1024, 32, 3);
  const auto after = layout_without_osd(before, 31);
  EXPECT_NE(ceph_pg_weight::pg_placement_fingerprint(before),
            ceph_pg_weight::pg_placement_fingerprint(after));
}

TEST(PgPlacementFingerprint, ChangesWhenOnlyOneReplicaMoves)
{
  // A single replica moving is enough to invalidate the weights, so the
  // fingerprint has to notice it - this is the whole gate on recomputation.
  auto before = pseudo_random_layout(1024, 32, 3);
  auto after = before;
  // Move PG 500's primary to the lowest OSD it does not already hold.
  for (int candidate = 0; candidate < 32; ++candidate) {
    if (std::find(after[500].begin(), after[500].end(), candidate) ==
        after[500].end()) {
      after[500][0] = candidate;
      break;
    }
  }
  ASSERT_NE(before[500], after[500]);
  EXPECT_NE(ceph_pg_weight::pg_placement_fingerprint(before),
            ceph_pg_weight::pg_placement_fingerprint(after));
}

TEST(PgPlacementFingerprint, DistinguishesReplicaOrder)
{
  // pg_to_up_acting_osds returns an ordered list and the primary matters, so
  // two mappings that differ only in order are not the same placement.
  const std::vector<std::vector<int>> forward = {{0, 1, 2}};
  const std::vector<std::vector<int>> reversed = {{2, 1, 0}};
  EXPECT_NE(ceph_pg_weight::pg_placement_fingerprint(forward),
            ceph_pg_weight::pg_placement_fingerprint(reversed));
}

TEST(PgPlacementFingerprint, DistinguishesPgBoundaries)
{
  // Hashing a flat concatenation would make {{0},{1,2}} and {{0,1},{2}}
  // identical; the PG boundaries have to be part of the digest.
  const std::vector<std::vector<int>> split_early = {{0}, {1, 2}};
  const std::vector<std::vector<int>> split_late = {{0, 1}, {2}};
  EXPECT_NE(ceph_pg_weight::pg_placement_fingerprint(split_early),
            ceph_pg_weight::pg_placement_fingerprint(split_late));
}
