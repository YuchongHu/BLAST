// Standalone placement experiment using the fork's production headers.
// Takes a validated host-separated CRUSH layout on stdin. No object data is stored.
#include "osd/pg_sample.h"
#include "osd/pg_weight_lsqr.h"
#include <linux/types.h>
#include "rjenkins.h"
#include <chrono>
#include <iomanip>
#include <iostream>
#include <numeric>
#include <stdexcept>
#include <string>

using Layout = std::vector<std::vector<int>>;
using Weights = std::vector<double>;
using Counts = std::vector<uint64_t>;
namespace weight = ceph_pg_weight;
using Clock = std::chrono::steady_clock;

Layout read_layout(unsigned m, unsigned n) {
  Layout rows(n, std::vector<int>(3));
  for (auto& row : rows) {
    for (int& osd : row) {
      if (!(std::cin >> osd) || osd < 0 || unsigned(osd) >= m)
        throw std::runtime_error("invalid CRUSH mapping");
    }
    if (row[0]/4 == row[1]/4 || row[1]/4 == row[2]/4 || row[2]/4 == row[0]/4)
      throw std::runtime_error("replicas share a host");
  }
  return rows;
}

Weights solve(const Layout& rows, const Weights& target, weight::LsqrStats& stats) {
  Weights w;
  if (weight::solve(target.size(), rows, target, 1e-6, w, &stats))
    throw std::runtime_error("LSQR failed");
  if (std::abs(std::accumulate(w.begin(), w.end(), 0.0) - 1) > 1e-9)
    throw std::runtime_error("weights do not sum to one");
  for (double value : w)
    if (!std::isfinite(value) || value < weight::WEIGHT_FLOOR ||
        value > weight::WEIGHT_CAP_FACTOR / rows.size())
      throw std::runtime_error("invalid weight");
  return w;
}

// Same key serialization, score and first-max tie rule as OSDMap.cc and ae/quick_driver.cc.
unsigned winner(const std::string& key, unsigned n, unsigned d, const Weights& w) {
  if (!d) return ceph_str_hash_rjenkins(key.c_str(), key.size()) & (n-1);
  auto candidates = ceph_pg_sample::sample_d_pgs(n, d,
      ceph_murmur3::hash64(key, ceph_pg_sample::SAMPLE_SEED));
  double best = -1;
  unsigned pg = 0;
  for (unsigned id : candidates) {
    const auto u = ceph_murmur3::hash_to_unit_interval(
        std::to_string(id) + ":" + key, 0x424c5354);
    const double score = w[id] * (1.0 / -std::log(u));
    if (score > best) {
      best = score;
      pg = id;
    }
  }
  return pg;
}

uint64_t fill(const Layout& rows, const Weights& w, unsigned d,
              uint64_t count, const Counts& limits, Counts& load, Counts& pgs) {
  for (unsigned i = 0; i < load.size(); ++i)
    if (load[i] >= limits[i]) throw std::runtime_error("already past peak limit after remap");
  bool reached = false;
  while (!reached) {
    const unsigned pg = winner("q9-" + std::to_string(count), rows.size(), d, w);
    ++pgs[pg];
    for (int osd : rows[pg]) {
      if (++load[osd] == limits[osd]) reached = true;
    }
    ++count;
  }
  return count;
}

template<class Values> void emit(const Values& v) {
  for (auto value : v) std::cout << value << " ";
  std::cout << "\n";
}

int main() try {
  unsigned m, n, d, stop, capacity_gib, old_m, mode;
  if (!(std::cin >> m >> n >> d >> stop >> capacity_gib >> old_m >> mode)
      || !m || !n || (n & (n-1)) || d > n || !stop || stop > 100 || !capacity_gib)
    throw std::runtime_error("invalid run configuration");
  const uint64_t capacity = 256ULL * capacity_gib; // 4 MiB per replica
  const auto rows = read_layout(m, n);
  Counts load(m), pgs(n), old_pgs;
  Weights target(m, 3.0/m), w;
  const bool heterogeneous = mode == 2;
  Counts limits(m);
  for (unsigned i = 0; i < m; ++i) {
    const unsigned scale = heterogeneous ? 1 + i%4 : 1;
    limits[i] = (capacity * scale * stop + 99) / 100;
    if (heterogeneous) target[i] = 3.0 * scale / (m * 2.5);
  }
  uint64_t old_objects = 0;
  if (old_m) {
    auto prior_rows = read_layout(old_m, n);
    weight::LsqrStats prior_stats;
    const auto prior = solve(prior_rows, Weights(old_m, 3.0/old_m), prior_stats);
    Counts prior_load(old_m);
    old_objects = fill(prior_rows, prior, d, 0, Counts(old_m, capacity/2), prior_load, pgs);
    old_pgs = pgs;  // immutable old object-to-PG choices, projected onto the new CRUSH map
    for (unsigned pg = 0; pg < n; ++pg)
      for (int osd : rows[pg]) load[osd] += pgs[pg];
    const double occupied = (3.0 * old_objects) / (capacity * m);
    if (mode == 1 && weight::compensation_target(rows, m, 3,
          {{occupied, &prior}}, 1.0, target))
      throw std::runtime_error("cannot compute compensation target");
  }
  auto prior_load = load;
  weight::LsqrStats stats;
  int auto_d = 0;
  if (d) {
    w = solve(rows, target, stats);
    if (!heterogeneous)
      auto_d = weight::find_minimum_d(w, rows, m, 3, 0.02, 1, std::min(100u, n));
  }
  const auto start = Clock::now();
  const auto objects = fill(rows, w, d, old_objects, limits, load, pgs);
  const auto elapsed = std::chrono::duration<double, std::nano>(Clock::now() - start).count();
  std::cout << std::setprecision(17) << objects << " " << elapsed/(objects-old_objects)
            << " " << stats.iterations << " " << stats.residual_norm << " " << auto_d
            << " " << old_objects << "\n";
  emit(load);
  emit(pgs);
  emit(w);
  emit(prior_load);
  emit(old_pgs);
} catch (const std::exception& e) {
  std::cerr << e.what() << "\n";
  return 1;
}
