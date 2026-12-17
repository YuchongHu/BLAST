// Standalone C++ LSQR + WRH-d placement driver using this fork's production headers.
// Stdin format:
//   m n r d objects damping
//   <n*r OSD IDs>
//   <m target values>
//   <n second-vector weights>
// Stdout format (4 lines):
//   iterations residual_norm disagreements
//   <n LSQR weights>
//   <n PG hit counts under LSQR weights>
//   <n PG hit counts under second weight vector>
#include "osd/pg_sample.h"
#include "osd/pg_weight_lsqr.h"

#include <cmath>
#include <iomanip>
#include <iostream>
#include <string>
#include <vector>

namespace {

unsigned select_pg(const std::string& key,
                   const std::vector<unsigned>& candidates,
                   const std::vector<double>& weights) {
  double best = -1.0;
  unsigned chosen = candidates.front();
  for (unsigned pg : candidates) {
    const double u = ceph_murmur3::hash_to_unit_interval(
        std::to_string(pg) + ":" + key, 0x424c5354);
    const double score = weights[pg] * (1.0 / -std::log(u));
    if (score > best) {
      best = score;
      chosen = pg;
    }
  }
  return chosen;
}

}  // namespace

int main() {
  int m = 0, n = 0, r = 0, d = 0, objects = 0;
  double damp = 1e-6;
  if (!(std::cin >> m >> n >> r >> d >> objects >> damp) ||
      m <= 0 || n <= 0 || r <= 0 || d <= 0 || d > n || objects <= 0) {
    std::cerr << "invalid parameters\n";
    return 2;
  }

  std::vector<std::vector<int>> layout(n, std::vector<int>(r));
  for (auto& row : layout) {
    for (int& osd : row) {
      if (!(std::cin >> osd) || osd < 0 || osd >= m) {
        std::cerr << "invalid layout\n";
        return 3;
      }
    }
  }

  std::vector<double> target(m);
  for (double& v : target) {
    if (!(std::cin >> v)) return 4;
  }
  std::vector<double> alt_weights(n);
  for (double& v : alt_weights) {
    if (!(std::cin >> v)) return 5;
  }

  std::vector<double> lsqr_weights;
  ceph_pg_weight::LsqrStats stats;
  if (ceph_pg_weight::solve(m, layout, target, damp, lsqr_weights, &stats) != 0) {
    std::cerr << "solve failed\n";
    return 6;
  }

  std::vector<unsigned> c_lsqr(n, 0), c_alt(n, 0);
  unsigned diff = 0;
  for (int i = 0; i < objects; ++i) {
    const std::string key = "q9-" + std::to_string(i);
    const auto candidates = ceph_pg_sample::sample_d_pgs(
        unsigned(n), unsigned(d),
        ceph_murmur3::hash64(key, ceph_pg_sample::SAMPLE_SEED));
    const unsigned a = select_pg(key, candidates, lsqr_weights);
    const unsigned b = select_pg(key, candidates, alt_weights);
    ++c_lsqr[a];
    ++c_alt[b];
    if (a != b) ++diff;
  }

  std::cout << std::setprecision(17);
  std::cout << stats.iterations << ' ' << stats.residual_norm << ' ' << diff << '\n';
  for (int i = 0; i < n; ++i) std::cout << (i ? " " : "") << lsqr_weights[i];
  std::cout << '\n';
  for (int i = 0; i < n; ++i) std::cout << (i ? " " : "") << c_lsqr[i];
  std::cout << '\n';
  for (int i = 0; i < n; ++i) std::cout << (i ? " " : "") << c_alt[i];
  std::cout << '\n';
  return 0;
}
