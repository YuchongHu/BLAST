// Standalone Fig. 11 object-to-PG + CRUSH mapping microbenchmark for the Sep 16 codebase.
// Measures object_locator_to_pg + pg_to_up_acting_osds with timestamp-versioned weights.
#include "common/common_init.h"
#include "global/global_init.h"
#include "osd/OSDMap.h"

#include <chrono>
#include <iomanip>
#include <iostream>
#include <string_view>

namespace {

struct Fixture {
  unsigned osds;
  unsigned pgs;
  unsigned rounds;
};

void benchmark(Fixture fixture, unsigned d, const std::vector<object_t>& objects, bool paper)
{
  const auto [osds, n, rounds] = fixture;
  OSDMap map;
  uuid_d fsid;
  ceph_assert(map.build_simple_with_pool(g_ceph_context, 1, fsid, osds, 5, 5) == 0);
  const int64_t id = map.lookup_pg_pool_name("rbd");
  const pg_pool_t* pool = map.get_pg_pool(id);
  ceph_assert(pool && pool->size == 3);
  OSDMap::Incremental inc(map.get_epoch() + 1);
  inc.fsid = fsid;
  for (unsigned i = 0; i < osds; ++i) {
    inc.new_weight[i] = CEPH_OSD_IN;
    inc.new_state[i] = CEPH_OSD_UP;
  }
  if (paper) {
    auto* p = inc.get_new_pool(id, pool);
    p->set_pg_num(n);
    p->set_pgp_num(n);
    p->set_pg_num_target(n);
    p->set_pgp_num_target(n);
  }
  object_locator_t loc(id);
  if (d) {
    inc.get_new_pool(id, pool)->set_flag(pg_pool_t::FLAG_WEIGHTED_HASH);
    pg_weight_version_t version{};
    version.timestamp = utime_t(1000, 0);
    version.pg_num = n;
    version.hash_func_num = d;
    for (unsigned pg = 0; pg < n; ++pg) {
      version.weights.push_back(1.0 + (pg % 17) / 16.0);
    }
    map.append_pg_weight_version(id, version);
  }
  ceph_assert(map.apply_incremental(inc) == 0);
  pool = map.get_pg_pool(id);
  ceph_assert(pool && pool->get_pg_num() == n && pool->get_pgp_num() == n);

  std::vector<int> up, acting;
  uint64_t reference = 0;
  for (unsigned round = 0; round <= rounds; ++round) {
    uint64_t checksum = 0;
    const auto start = std::chrono::steady_clock::now();
    for (const auto& oid : objects) {
      pg_t pg;
      ceph_assert(map.object_locator_to_pg(oid, loc, pg) == 0);
      map.pg_to_up_acting_osds(pg, up, acting);
      ceph_assert(acting.size() == 3);
      checksum = checksum * 31 + pg.ps();
      for (int osd : acting) {
        ceph_assert(osd >= 0 && unsigned(osd) < osds);
        checksum = checksum * 31 + osd;
      }
    }
    const std::chrono::duration<double, std::micro> elapsed =
        std::chrono::steady_clock::now() - start;
    if (!round) {
      reference = checksum;
      continue;
    }
    ceph_assert(checksum == reference);
    if (paper) {
      std::cout << "paper-scale-sep16,";
    }
    std::cout << osds << ',' << n << ','
              << (!d ? "native" : d == n ? "wrh-full" : "wrh-d") << ','
              << d << ',' << objects.size() << ',' << round << ','
              << elapsed.count() / objects.size() << ',' << checksum << '\n';
  }
}

}  // namespace

int main(int argc, char** argv)
{
  const bool paper = argc == 2 && std::string_view(argv[1]) == "--paper-scale";
  if (!paper && argc != 1) {
    std::cerr << "Usage: " << argv[0] << " [--paper-scale]\n";
    return 2;
  }
  std::map<std::string, std::string> defaults = {
    {"osd_pool_default_size", "3"}, {"osd_crush_chooseleaf_type", "0"}
  };
  std::vector<const char*> args;
  auto cct = global_init(&defaults, args, CEPH_ENTITY_TYPE_CLIENT,
                         CODE_ENVIRONMENT_UTILITY, CINIT_FLAG_NO_DEFAULT_CONFIG_FILE);
  common_init_finish(g_ceph_context);
  std::vector<object_t> objects;
  for (unsigned i = 0; i < (paper ? 64u : 2048u); ++i) {
    objects.emplace_back("fig11-object-" + std::to_string(i));
  }
  std::cout << std::setprecision(12);
  if (paper) {
    std::cout << "fixture,osds,pgs,mode,d,objects,round,us_per_mapping,checksum\n";
    const Fixture f{7200, 262144, 3};
    for (unsigned d : {0u, 262144u, 15u}) {
      benchmark(f, d, objects, true);
    }
  } else {
    std::cout << "osds,pgs,mode,d,objects,round,us_per_mapping,checksum\n";
    for (unsigned osds : {32u, 48u, 64u, 128u, 256u}) {
      const unsigned pgs = 32 * osds;
      const Fixture f{osds, pgs, 5};
      benchmark(f, 0, objects, false);
      benchmark(f, pgs, objects, false);
      benchmark(f, 10, objects, false);
      if (osds == 32) {
        for (unsigned d : {1u, 4u, 50u, 100u, 250u, 500u}) {
          benchmark(f, d, objects, false);
        }
      }
    }
  }
  return 0;
}
