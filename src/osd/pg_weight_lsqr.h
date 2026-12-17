// -*- mode:C++; tab-width:8; c-basic-offset:2; indent-tabs-mode:nil -*-
// vim: ts=8 sw=2 smarttab
/*
 * Optimal PG weight solver for BLAST (§4.1, Algorithm 1).
 *
 * Solves  min ||A w - b||^2 + damp^2 ||w||^2  by LSQR (Paige & Saunders,
 * ACM TOMS 8(1), 1982), then projects the result onto {w >= floor, sum(w) = 1}.
 *
 * A is the m x n PG-to-OSD incidence matrix, held implicitly: it is binary and
 * has exactly one non-zero per (PG, OSD) membership, so LSQR only ever needs
 * A*v and A^T*u, both of which are a walk over the membership lists. Nothing
 * of size m x n or n x n is ever materialised - the working set is a handful of
 * length-n vectors, which is what keeps weight optimization affordable at
 * production PG counts.
 *
 * Header-only and free of Ceph dependencies so it can be unit-tested directly.
 */
#ifndef CEPH_OSD_PG_WEIGHT_LSQR_H
#define CEPH_OSD_PG_WEIGHT_LSQR_H

#include <algorithm>
#include <cerrno>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <map>
#include <vector>

#include "murmur3.h"

namespace ceph_pg_weight {

/// Box constraints on the weight vector (§5). A zero weight would make the WRH
/// score of that PG identically zero, so it could never be selected; the floor
/// keeps every PG reachable. The cap, a multiple of the average weight 1/n,
/// stops a single PG from dominating object placement - extreme weights are
/// what pulls the WRH selection distribution away from the least-squares
/// solution that Equation (12) assumes.
constexpr double WEIGHT_FLOOR = 1e-6;
constexpr double WEIGHT_CAP_FACTOR = 5.0;

/// Seed for the placement digest. Distinct from the scoring and sampling seeds
/// so a fingerprint can never collide with a placement decision.
constexpr uint32_t PLACEMENT_FINGERPRINT_SEED = 0x424c5346; // 'BLSF'

struct LsqrStats {
  int iterations = 0;      ///< LSQR iterations actually run
  double residual_norm = 0.0; ///< ||A w - b||_2 of the projected solution
  int floored_count = 0;   ///< weights raised to WEIGHT_FLOOR
  int capped_count = 0;    ///< weights lowered to the cap
};

namespace detail {

/// y = A * v, i.e. per-OSD load under weights v.
inline void apply_A(const std::vector<std::vector<int>>& pg_to_osds,
                    const std::vector<double>& v,
                    std::vector<double>& y)
{
  y.assign(y.size(), 0.0);
  for (std::size_t pg = 0; pg < pg_to_osds.size(); ++pg) {
    const double weight = v[pg];
    for (int osd : pg_to_osds[pg]) {
      y[osd] += weight;
    }
  }
}

/// z = A^T * u, i.e. per-PG sum of the loads of the OSDs it maps to.
inline void apply_At(const std::vector<std::vector<int>>& pg_to_osds,
                     const std::vector<double>& u,
                     std::vector<double>& z)
{
  for (std::size_t pg = 0; pg < pg_to_osds.size(); ++pg) {
    double sum = 0.0;
    for (int osd : pg_to_osds[pg]) {
      sum += u[osd];
    }
    z[pg] = sum;
  }
}

inline double norm2(const std::vector<double>& v)
{
  double sum = 0.0;
  for (double x : v) {
    sum += x * x;
  }
  return std::sqrt(sum);
}

/// Fold one value into a running digest with MurmurHash3.
inline uint64_t fingerprint_mix(uint64_t running, uint64_t value)
{
  unsigned char buffer[16];
  for (int byte = 0; byte < 8; ++byte) {
    buffer[byte] = (unsigned char)(running >> (8 * byte));
    buffer[8 + byte] = (unsigned char)(value >> (8 * byte));
  }
  return ceph_murmur3::hash_x64_128(buffer, sizeof(buffer),
                                    PLACEMENT_FINGERPRINT_SEED).h1;
}

} // namespace detail

/**
 * Project x onto { w : lo <= w_i <= hi, sum(w) = 1 }, the feasible set of
 * Algorithm 1 once the box constraints of §5 are added.
 *
 * Clamping into the box and then rescaling would not do: rescaling pushes the
 * clamped entries straight back out of the box. The Euclidean projection is
 * instead w_i(tau) = clamp(x_i - tau, lo, hi) for the single tau that puts the
 * total at 1; since that sum is continuous and non-increasing in tau, tau is
 * found by bisection. The common case - x already feasible - is handled
 * directly, so the bisection only runs when a constraint is actually active.
 *
 * @param x        projected in place
 * @param lo       lower bound on each entry
 * @param hi       upper bound on each entry
 * @param floored_out count of entries sitting at lo afterwards
 * @param capped_out  count of entries sitting at hi afterwards
 * @return 0 on success, negative errno if the box cannot meet the simplex
 */
inline int project_to_bounded_simplex(std::vector<double>& x,
                                      double lo,
                                      double hi,
                                      int* floored_out,
                                      int* capped_out)
{
  const std::size_t n = x.size();
  if (n == 0 || lo > hi) {
    return -EINVAL;
  }
  // The box and the simplex intersect only if the total weight 1 lies between
  // what the bounds force at minimum and allow at maximum.
  if (double(n) * lo > 1.0 || double(n) * hi < 1.0) {
    return -ERANGE;
  }

  double sum = 0.0;
  for (double value : x) {
    sum += value;
  }
  if (sum <= 0.0) {
    return -ERANGE;
  }

  // Fast path: rescaling alone lands inside the box, so it is already the
  // closest feasible point and no constraint is active.
  bool feasible = true;
  for (double value : x) {
    const double scaled = value / sum;
    if (scaled < lo || scaled > hi) {
      feasible = false;
      break;
    }
  }
  if (feasible) {
    for (double& value : x) {
      value /= sum;
    }
    *floored_out = 0;
    *capped_out = 0;
    return 0;
  }

  // At tau = min(x) - hi every entry clamps to hi, so the sum is n*hi >= 1; at
  // tau = max(x) - lo every entry clamps to lo, so the sum is n*lo <= 1.
  double min_x = x[0];
  double max_x = x[0];
  for (double value : x) {
    if (value < min_x) min_x = value;
    if (value > max_x) max_x = value;
  }
  double tau_low = min_x - hi;
  double tau_high = max_x - lo;

  for (int i = 0; i < 200 && (tau_high - tau_low) >
                                 1e-16 * std::fmax(1.0, std::fabs(tau_high));
       ++i) {
    const double tau = 0.5 * (tau_low + tau_high);
    double total = 0.0;
    for (double value : x) {
      const double clamped = value - tau;
      total += (clamped < lo) ? lo : ((clamped > hi) ? hi : clamped);
    }
    if (total > 1.0) {
      tau_low = tau;   // sum too big, push tau up
    } else {
      tau_high = tau;  // sum too small, pull tau down
    }
  }

  const double tau = 0.5 * (tau_low + tau_high);
  int floored = 0;
  int capped = 0;
  double interior_total = 0.0;
  std::size_t interior_count = 0;
  for (double& value : x) {
    const double shifted = value - tau;
    if (shifted <= lo) {
      value = lo;
      ++floored;
    } else if (shifted >= hi) {
      value = hi;
      ++capped;
    } else {
      value = shifted;
      interior_total += shifted;
      ++interior_count;
    }
  }

  // Bisection leaves the total off by a few ulps per entry. Absorb that into
  // the entries that are strictly inside the box, where it cannot violate a
  // bound; they carry the residual in proportion to their size.
  const double bound_total = double(floored) * lo + double(capped) * hi;
  const double interior_target = 1.0 - bound_total;
  if (interior_count > 0 && interior_total > 0.0) {
    const double scale = interior_target / interior_total;
    for (double& value : x) {
      if (value != lo && value != hi) {
        value *= scale;
      }
    }
  }

  *floored_out = floored;
  *capped_out = capped;
  return 0;
}

/**
 * Turn a raw CRUSH mapping into the incidence matrix A of §4.1: drop the
 * replica slots CRUSH could not fill, and renumber the OSDs that do carry the
 * pool into a contiguous [0, n_osds) range so they can index load vectors.
 *
 * A sentinel slot loads no OSD, so it must not become a column entry - folding
 * it into a real OSD would skew every weight the solver produces.
 *
 * @param pg_to_osds rewritten in place from OSD ids to row indices
 * @param sentinel the id marking an unfilled replica slot (CRUSH_ITEM_NONE)
 * @return the number of distinct OSDs, or negative errno if some PG is left
 *         with no OSD at all
 */
inline int compact_osd_ids(std::vector<std::vector<int>>& pg_to_osds,
                           int sentinel)
{
  std::map<int, int> osd_to_idx;
  for (auto& osds : pg_to_osds) {
    std::size_t kept = 0;
    for (std::size_t i = 0; i < osds.size(); ++i) {
      if (osds[i] != sentinel) {
        osds[kept++] = osds[i];
        osd_to_idx.emplace(osds[i], 0);
      }
    }
    osds.resize(kept);
    if (osds.empty()) {
      return -EIO;  // CRUSH mapped this PG nowhere, so no weight can fix it
    }
  }

  // std::map iterates in OSD-id order, so the renumbering is deterministic.
  int idx = 0;
  for (auto& entry : osd_to_idx) {
    entry.second = idx++;
  }
  for (auto& osds : pg_to_osds) {
    for (int& osd : osds) {
      osd = osd_to_idx[osd];
    }
  }
  return idx;
}

/**
 * Equation (13): probability that PG j is chosen when d PGs are sampled
 * uniformly and scored by weighted rendezvous hashing.
 *
 *   P(PGj) ~ d*w[j] / (n*w[j] + (d-1))
 */
inline std::vector<double> selection_probabilities(
    const std::vector<double>& weights, int d)
{
  const std::size_t n = weights.size();
  std::vector<double> p(n);
  for (std::size_t j = 0; j < n; ++j) {
    p[j] = (d * weights[j]) / (double(n) * weights[j] + double(d - 1));
  }
  return p;
}

/**
 * Equation (14): percent imbalance of a selection distribution, returned as a
 * fraction rather than a percentage.
 *
 *   lambda = (m/r) * max(A*P) - 1
 */
inline double imbalance(const std::vector<double>& P,
                        const std::vector<std::vector<int>>& pg_to_osds,
                        int n_osds,
                        int replication_factor)
{
  std::vector<double> osd_utilization(n_osds, 0.0);
  for (std::size_t pg = 0; pg < pg_to_osds.size(); ++pg) {
    for (int osd : pg_to_osds[pg]) {
      osd_utilization[osd] += P[pg];
    }
  }
  double max_utilization = 0.0;
  for (double value : osd_utilization) {
    if (value > max_utilization) {
      max_utilization = value;
    }
  }
  return (double(n_osds) / double(replication_factor)) * max_utilization - 1.0;
}

/**
 * Digest of a PG-to-OSD mapping, used to tell whether a topology change
 * actually moved anything (§4.3).
 *
 * PG boundaries and replica order are both folded in: a flat concatenation
 * would make {{0},{1,2}} and {{0,1},{2}} identical, and the replica list is
 * ordered because the first entry is the primary.
 */
inline uint64_t pg_placement_fingerprint(
    const std::vector<std::vector<int>>& pg_to_osds)
{
  uint64_t digest = PLACEMENT_FINGERPRINT_SEED;
  for (const std::vector<int>& osds : pg_to_osds) {
    // The replica count goes in ahead of the ids so that PG boundaries survive
    // into the digest, and the ids go in one at a time so their order does.
    digest = detail::fingerprint_mix(digest, osds.size());
    for (int osd : osds) {
      digest = detail::fingerprint_mix(digest, uint64_t(uint32_t(osd)));
    }
  }
  return digest;
}

/**
 * Smallest sampling depth d whose selection distribution keeps percent
 * imbalance at or below `lambda_max` (§4.2 Step 3).
 *
 * Imbalance is empirically non-increasing in d, so a linear scan from `min_d`
 * stops at the cheapest depth that meets the requirement.
 *
 * @return the chosen d, or negative errno if no d in [min_d, max_d] qualifies
 */
inline int find_minimum_d(const std::vector<double>& weights,
                          const std::vector<std::vector<int>>& pg_to_osds,
                          int n_osds,
                          int replication_factor,
                          double lambda_max,
                          int min_d,
                          int max_d)
{
  if (weights.size() != pg_to_osds.size() || n_osds <= 0 ||
      replication_factor <= 0 || min_d < 1 || max_d < min_d) {
    return -EINVAL;
  }
  for (int d = min_d; d <= max_d; ++d) {
    const std::vector<double> probabilities = selection_probabilities(weights, d);
    if (imbalance(probabilities, pg_to_osds, n_osds, replication_factor) <=
        lambda_max) {
      return d;
    }
  }
  return -EINVAL;
}

/**
 * Index of the weight version an object created at `creation_time` maps under:
 * the latest version whose timestamp does not postdate it (§4.3).
 *
 * Timestamps must be non-decreasing. A creation time of 0 means the caller does
 * not carry one, and an object older than every recorded version can only have
 * been placed under the initial weights; both fall back to version 0. That
 * fallback is deliberate - version 0 never changes, so such objects stay
 * findable forever, whereas defaulting to the newest version would strand
 * everything written before the last topology change.
 *
 * Expressed over an indexable timestamp source rather than a container, so the
 * object mapping path can search version records in place: this runs on every
 * I/O and must not allocate.
 *
 * @param count     number of versions
 * @param stamp_at  returns the timestamp of version i, in nanoseconds
 */
template <typename StampAt>
inline std::size_t select_version_index_by(std::size_t count,
                                           StampAt stamp_at,
                                           uint64_t creation_time)
{
  if (count == 0 || creation_time == 0) {
    return 0;
  }
  // First version strictly after the object; the one before it governs.
  std::size_t low = 0;
  std::size_t high = count;
  while (low < high) {
    const std::size_t mid = low + (high - low) / 2;
    if (stamp_at(mid) <= creation_time) {
      low = mid + 1;
    } else {
      high = mid;
    }
  }
  return low == 0 ? 0 : low - 1;
}

inline std::size_t select_version_index(const std::vector<uint64_t>& timestamps,
                                        uint64_t creation_time)
{
  return select_version_index_by(
    timestamps.size(),
    [&timestamps](std::size_t i) { return timestamps[i]; },
    creation_time);
}

/// One already-written weight version, as seen by a later version computing
/// what is left to compensate for (§4.3 Step 2.1).
struct prior_version_t {
  double utilization_delta = 0.0;              ///< u_{j+1} - u_j
  const std::vector<double>* weights = nullptr; ///< w_j, length n
};

/**
 * Residual target b_i for the compensating weights of §4.3 Step 2.3.
 *
 * Existing objects were placed under earlier weight vectors but now sit on the
 * OSDs the new topology assigns them, so their contribution is evaluated
 * against the *new* incidence matrix. What is left over is the gap incoming
 * objects have to fill:
 *
 *   b_i = [u_f*b - SUM_j (u_{j+1} - u_j) * A_i w_j] / (u_f - u_i)
 *
 * The trailing division is what makes the gap reachable, and it is the part
 * the paper's Step 2.3 omits. Incoming data is only the (u_f - u_i) share of
 * the eventual total, so it has to be skewed harder than the bare deficit by
 * exactly that factor. The scale is not free to drop: the argmin of
 * ||A w - b||^2 subject to sum(w) = 1 is invariant to b -> b + c*1 but not to
 * b -> alpha*b, since every feasible A w already sums to r.
 *
 * As u_i approaches u_f the required deviation diverges and the box
 * constraints stop being able to deliver it - the analytic form of the
 * near-full convergence limit discussed in §4.4.
 *
 * @param pg_to_osds A_i, the PG-to-OSD mapping under the new topology
 * @param n_osds     number of OSDs (m)
 * @param replication_factor r
 * @param priors     every version already written, oldest first
 * @param target_utilization u_f, the fill level being planned for (1.0 = full)
 * @param b_out      the residual target, length n_osds
 * @return 0 on success, negative errno if no compensation is possible
 */
inline int compensation_target(
    const std::vector<std::vector<int>>& pg_to_osds,
    int n_osds,
    int replication_factor,
    const std::vector<prior_version_t>& priors,
    double target_utilization,
    std::vector<double>& b_out)
{
  const std::size_t n_pgs = pg_to_osds.size();
  if (n_osds <= 0 || n_pgs == 0 || replication_factor <= 0) {
    return -EINVAL;
  }

  const double ideal = double(replication_factor) / double(n_osds);
  std::vector<double> occupied(n_osds, 0.0);
  double consumed = 0.0;

  for (const prior_version_t& prior : priors) {
    if (prior.weights == nullptr || prior.weights->size() != n_pgs) {
      return -EINVAL;
    }
    if (prior.utilization_delta < 0.0) {
      return -EINVAL;
    }
    for (std::size_t pg = 0; pg < n_pgs; ++pg) {
      const double share = prior.utilization_delta * (*prior.weights)[pg];
      for (int osd : pg_to_osds[pg]) {
        if (osd < 0 || osd >= n_osds) {
          return -EINVAL;
        }
        occupied[osd] += share;
      }
    }
    consumed += prior.utilization_delta;
  }

  const double remaining = target_utilization - consumed;
  if (remaining <= 0.0) {
    // The cluster is already at or past the fill level being planned for, so
    // there is no incoming data left to steer with.
    return -ERANGE;
  }

  b_out.resize(n_osds);
  for (int osd = 0; osd < n_osds; ++osd) {
    b_out[osd] = (target_utilization * ideal - occupied[osd]) / remaining;
  }
  return 0;
}

/**
 * Compute optimal PG weights.
 *
 * @param n_osds     number of OSDs (m); OSD ids in pg_to_osds index into [0, m)
 * @param pg_to_osds pg_to_osds[j] lists the OSDs holding PG j; size is n
 * @param b          target per-OSD utilization, length m (r/m for the
 *                   homogeneous case, or capacity-proportional otherwise)
 * @param damp       LSQR damping; minimizes ||A w - b||^2 + damp^2 ||w||^2
 * @param w_out      resulting weights, length n, non-negative, summing to 1
 * @param stats      optional solver diagnostics, may be null
 * @return 0 on success, negative errno on invalid input
 */
inline int solve(std::size_t n_osds,
                 const std::vector<std::vector<int>>& pg_to_osds,
                 const std::vector<double>& b,
                 double damp,
                 std::vector<double>& w_out,
                 LsqrStats* stats)
{
  const std::size_t n_pgs = pg_to_osds.size();
  if (n_osds == 0 || n_pgs == 0 || b.size() != n_osds) {
    return -EINVAL;
  }
  std::size_t nnz = 0;
  for (const auto& osds : pg_to_osds) {
    if (osds.empty()) {
      return -EINVAL; // CRUSH mapped this PG nowhere
    }
    for (int osd : osds) {
      if (osd < 0 || std::size_t(osd) >= n_osds) {
        return -EINVAL;
      }
    }
    nnz += osds.size();
  }

  // A is binary, so its Frobenius norm is exactly sqrt(nnz). LSQR normally has
  // to estimate this; here it is free, and it is what the stopping rule below
  // measures optimality against.
  const double a_norm = std::sqrt(double(nnz));
  const double atol = 1e-12;

  std::vector<double> x(n_pgs, 0.0);
  std::vector<double> u(b);
  std::vector<double> v(n_pgs, 0.0);
  std::vector<double> w(n_pgs, 0.0);
  std::vector<double> tmp_m(n_osds, 0.0);
  std::vector<double> tmp_n(n_pgs, 0.0);

  // Golub-Kahan bidiagonalization, step 0.
  const double b_norm = detail::norm2(u);
  if (b_norm == 0.0) {
    return -EINVAL; // no target load to hit
  }
  for (double& value : u) {
    value /= b_norm;
  }
  detail::apply_At(pg_to_osds, u, v);
  double alpha = detail::norm2(v);
  if (alpha == 0.0) {
    return -EINVAL; // A^T b == 0, no direction to move in
  }
  for (double& value : v) {
    value /= alpha;
  }
  w = v;

  double phibar = b_norm;
  double rhobar = alpha;
  double beta = 0.0;
  double c = 1.0;

  // The reachable rank is bounded by the number of OSDs; the cap only guards
  // against stagnation, since the stopping rule fires long before it.
  const std::size_t itnlim = 4 * n_osds + 50;
  std::size_t itn = 0;

  for (; itn < itnlim; ++itn) {
    // u <- A*v - alpha*u
    detail::apply_A(pg_to_osds, v, tmp_m);
    for (std::size_t i = 0; i < n_osds; ++i) {
      u[i] = tmp_m[i] - alpha * u[i];
    }
    beta = detail::norm2(u);
    if (beta > 0.0) {
      for (double& value : u) {
        value /= beta;
      }
      // v <- A^T*u - beta*v
      detail::apply_At(pg_to_osds, u, tmp_n);
      for (std::size_t j = 0; j < n_pgs; ++j) {
        v[j] = tmp_n[j] - beta * v[j];
      }
      alpha = detail::norm2(v);
      if (alpha > 0.0) {
        for (double& value : v) {
          value /= alpha;
        }
      }
    }

    // Fold the damping term in with an extra plane rotation.
    const double rhobar1 = std::sqrt(rhobar * rhobar + damp * damp);
    const double c1 = (rhobar1 == 0.0) ? 1.0 : rhobar / rhobar1;
    phibar = c1 * phibar;
    rhobar = rhobar1;

    // Plane rotation to eliminate the subdiagonal entry beta.
    const double rho = std::sqrt(rhobar * rhobar + beta * beta);
    c = rhobar / rho;
    const double s = beta / rho;
    const double theta = s * alpha;
    rhobar = -c * alpha;
    const double phi = c * phibar;
    phibar = s * phibar;

    // x <- x + (phi/rho)*w ; w <- v - (theta/rho)*w
    const double t1 = phi / rho;
    const double t2 = theta / rho;
    for (std::size_t j = 0; j < n_pgs; ++j) {
      x[j] += t1 * w[j];
      w[j] = v[j] - t2 * w[j];
    }

    // |phibar| estimates ||A x - b||; |phibar|*alpha*|c| estimates ||A^T r||.
    // phibar carries a sign, which the damping rotation flips whenever rhobar
    // is negative, so the magnitude is what the stopping rule must look at.
    const double r_norm = std::fabs(phibar);
    const double atr_norm = r_norm * alpha * std::fabs(c);
    if (r_norm <= atol * b_norm ||
        atr_norm <= atol * a_norm * r_norm ||
        beta == 0.0) {
      ++itn;
      break;
    }
  }

  // Project onto the feasible set of Algorithm 1 plus the box constraints of
  // §5. On a consistent system the box is inactive and sum(w) = 1 already
  // holds - A w = b forces it, because summing the m rows counts every weight
  // exactly r times while sum(b) = r - so this reduces to a no-op. The counts
  // record whether a constraint ever had to act, since whenever one does the
  // result is no longer the least-squares optimum.
  int floored = 0;
  int capped = 0;
  const double cap = WEIGHT_CAP_FACTOR / double(n_pgs);
  int ret = project_to_bounded_simplex(x, WEIGHT_FLOOR, cap, &floored, &capped);
  if (ret < 0) {
    return ret;
  }

  if (stats) {
    detail::apply_A(pg_to_osds, x, tmp_m);
    double residual = 0.0;
    for (std::size_t i = 0; i < n_osds; ++i) {
      const double diff = tmp_m[i] - b[i];
      residual += diff * diff;
    }
    stats->iterations = int(itn);
    stats->residual_norm = std::sqrt(residual);
    stats->floored_count = floored;
    stats->capped_count = capped;
  }
  w_out.swap(x);
  return 0;
}

} // namespace ceph_pg_weight

#endif
