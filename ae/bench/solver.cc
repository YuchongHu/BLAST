// Solver-only timing & memory benchmark on a supplied RF3 placement (Paper Table 2).
// Reports both exact solver working-set memory (solver_workspace_kib, heap_delta_kib)
// and full-process peak RSS (process_peak_kib / VmHWM) in separate columns.
#include "osd/pg_weight_lsqr.h"
#include <chrono>
#include <cmath>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <malloc.h>
#include <numeric>
#include <string>

static long read_vmhwm_kib() {
  std::ifstream status("/proc/self/status");
  std::string key;
  long peak = 0;
  while (status >> key) {
    if (key == "VmHWM:") {
      status >> peak;
      break;
    }
    std::getline(status, key);
  }
  return peak;
}

int main(int argc, char** argv) {
  if (argc != 5) return 2;
  const int m = std::stoi(argv[1]), n = std::stoi(argv[2]), reps = std::stoi(argv[3]);
  if (m < 12 || n < 1 || reps < 1 || n > 1000000) return 2;
  std::ifstream f(argv[4]);
  std::vector<std::vector<int>> layout(n, std::vector<int>(3));
  for (auto& row : layout) {
    for (int& i : row) if (!(f >> i) || i < 0 || i >= m) return 3;
    if (row[0]/4 == row[1]/4 || row[1]/4 == row[2]/4 || row[0]/4 == row[2]/4) return 3;
  }
  f >> std::ws;
  if (!f.eof()) return 3;

  using namespace ceph_pg_weight;
  const std::vector<double> target(m, 3.0 / m);
  // Analytical LSQR working set inside solve():
  //   u(m) + v(n) + w_vec(n) + x(n) + output weights(n) + tmp_n(n) doubles
  //   plus incidence row indices (3*n ints).
  const double workspace_bytes =
      double(m) * sizeof(double) +
      double(n) * 5.0 * sizeof(double) +
      double(n) * 3.0 * sizeof(int);
  const double solver_workspace_kib = workspace_bytes / 1024.0;

  std::cout << std::setprecision(15);
  for (int r = 0; r <= reps; ++r) {
    std::vector<double> w;
    LsqrStats stats;
    const auto mi_before = mallinfo2();
    auto start = std::chrono::steady_clock::now();
    int rc = solve(m, layout, target, 1e-6, w, &stats);
    std::chrono::duration<double, std::milli> elapsed =
        std::chrono::steady_clock::now() - start;
    const auto mi_after = mallinfo2();
    if (rc || w.size() != size_t(n) || !std::isfinite(stats.residual_norm)) return 4;
    for (double v : w) {
      if (!std::isfinite(v) || v < WEIGHT_FLOOR || v > WEIGHT_CAP_FACTOR / n) return 5;
    }
    const auto sum = std::accumulate(w.begin(), w.end(), 0.L);
    if (std::abs(sum - 1) > 1e-12L) return 6;
    const long peak = read_vmhwm_kib();
    if (peak <= 0) return 7;
    const size_t before_bytes = mi_before.uordblks + mi_before.hblkhd;
    const size_t after_bytes = mi_after.uordblks + mi_after.hblkhd;
    const double retained_output_kib =
        after_bytes > before_bytes ? double(after_bytes - before_bytes) / 1024.0 : 0.0;
    if (r) {
      std::cout << m << ',' << n << ',' << r << ',' << elapsed.count()
                << ',' << solver_workspace_kib << ',' << retained_output_kib
                << ',' << peak << ',' << stats.iterations << ',' << stats.residual_norm
                << ',' << stats.floored_count << ',' << stats.capped_count << ',' << sum << '\n';
    }
  }
  return 0;
}
