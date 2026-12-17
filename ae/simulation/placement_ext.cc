// Extended placement simulation for EC(4,2) (Fig. 6) and variable-sized objects (Fig. 16).
// Uses the fork's unmodified production headers (osd/pg_weight_lsqr.h, osd/pg_sample.h).
#include "osd/pg_sample.h"
#include "osd/pg_weight_lsqr.h"
#include <linux/types.h>
#include "rjenkins.h"
#include <chrono>
#include <cmath>
#include <cstdint>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <numeric>
#include <stdexcept>
#include <string>
#include <vector>

using Layout = std::vector<std::vector<int>>;
using Weights = std::vector<double>;
namespace weight = ceph_pg_weight;
using Clock = std::chrono::steady_clock;

Layout read_layout(unsigned m, unsigned n, unsigned r) {
  Layout rows(n, std::vector<int>(r));
  for (auto& row : rows) {
    std::vector<int> hosts;
    hosts.reserve(r);
    for (int& osd : row) {
      if (!(std::cin >> osd) || osd < 0 || unsigned(osd) >= m)
        throw std::runtime_error("invalid CRUSH mapping");
      const int h = osd / 4;
      for (int prev : hosts) {
        if (prev == h) throw std::runtime_error("shards/replicas share a host");
      }
      hosts.push_back(h);
    }
  }
  return rows;
}

Weights solve_weights(const Layout& rows, unsigned m, unsigned r, weight::LsqrStats& stats) {
  Weights target(m, double(r) / double(m));
  Weights w;
  if (weight::solve(m, rows, target, 1e-6, w, &stats))
    throw std::runtime_error("LSQR failed");
  if (std::abs(std::accumulate(w.begin(), w.end(), 0.0) - 1.0) > 1e-9)
    throw std::runtime_error("weights do not sum to one");
  for (double value : w) {
    if (!std::isfinite(value) || value < weight::WEIGHT_FLOOR ||
        value > weight::WEIGHT_CAP_FACTOR / rows.size())
      throw std::runtime_error("invalid weight");
  }
  return w;
}

unsigned winner(const std::string& key, unsigned n, unsigned d, const Weights& w) {
  if (!d) return ceph_str_hash_rjenkins(key.c_str(), key.size()) & (n - 1);
  auto candidates = ceph_pg_sample::sample_d_pgs(
      n, d, ceph_murmur3::hash64(key, ceph_pg_sample::SAMPLE_SEED));
  double best = -1.0;
  unsigned pg = 0;
  for (unsigned id : candidates) {
    const double u = ceph_murmur3::hash_to_unit_interval(
        std::to_string(id) + ":" + key, 0x424c5354);
    const double score = w[id] * (1.0 / -std::log(u));
    if (score > best) {
      best = score;
      pg = id;
    }
  }
  return pg;
}

// Stdin header:
//   m n r k d stop_pct capacity_gib n_sizes
// Followed by:
//   n * r OSD IDs
//   n_sizes object sizes in bytes (if n_sizes == 0, every object is fixed 4 MiB)
// For EC(k, m_parity): each object of size S writes ceil(S / k) bytes to each of the r OSDs.
// For replicated (k == 1): each object of size S writes S bytes to each of the r OSDs.
int main() try {
  unsigned m, n, r, k, d, stop, capacity_gib, n_sizes;
  if (!(std::cin >> m >> n >> r >> k >> d >> stop >> capacity_gib >> n_sizes) ||
      !m || !n || (n & (n - 1)) || !r || !k || d > n || !stop || stop > 100 || !capacity_gib)
    throw std::runtime_error("invalid configuration");
  const auto rows = read_layout(m, n, r);
  std::vector<uint64_t> sizes(n_sizes);
  for (uint64_t& s : sizes) {
    if (!(std::cin >> s) || s == 0) throw std::runtime_error("invalid object size");
  }
  if (sizes.empty()) sizes.push_back(4ULL << 20);

  weight::LsqrStats stats;
  Weights w;
  int auto_d = 0;
  if (d) {
    w = solve_weights(rows, m, r, stats);
    auto_d = weight::find_minimum_d(w, rows, m, r, 0.02, 1, std::min(100u, n));
  }

  const uint64_t cap_bytes = uint64_t(capacity_gib) << 30;
  const uint64_t limit_bytes = (cap_bytes * stop + 99) / 100;
  std::vector<uint64_t> load_bytes(m, 0), pg_counts(n, 0);
  uint64_t objects = 0, logical_bytes = 0;
  bool reached = false;

  const auto start = Clock::now();
  while (!reached) {
    const uint64_t obj_bytes = sizes[objects % sizes.size()];
    const uint64_t per_osd = (obj_bytes + k - 1) / k;
    const unsigned pg = winner("ae-" + std::to_string(objects), n, d, w);
    ++pg_counts[pg];
    logical_bytes += obj_bytes;
    for (int osd : rows[pg]) {
      load_bytes[osd] += per_osd;
      if (load_bytes[osd] >= limit_bytes) reached = true;
    }
    ++objects;
  }
  const double elapsed_ns =
      std::chrono::duration<double, std::nano>(Clock::now() - start).count();

  std::cout << std::setprecision(17)
            << objects << " " << logical_bytes << " " << (elapsed_ns / objects)
            << " " << stats.iterations << " " << stats.residual_norm
            << " " << auto_d << "\n";
  for (uint64_t b : load_bytes) std::cout << b << " ";
  std::cout << "\n";
  for (uint64_t c : pg_counts) std::cout << c << " ";
  std::cout << "\n";
  for (double v : w) std::cout << v << " ";
  std::cout << "\n";
  return 0;
} catch (const std::exception& e) {
  std::cerr << e.what() << "\n";
  return 1;
}
