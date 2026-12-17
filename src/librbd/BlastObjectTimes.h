// -*- mode:C++; tab-width:8; c-basic-offset:2; indent-tabs-mode:nil -*-
// vim: ts=8 sw=2 smarttab

#ifndef CEPH_LIBRBD_BLAST_OBJECT_TIMES_H
#define CEPH_LIBRBD_BLAST_OBJECT_TIMES_H

#include "include/int_types.h"
#include "include/utime.h"
#include "common/ceph_mutex.h"

#include <map>
#include <vector>

class Context;

namespace librbd {

struct ImageCtx;

/**
 * Per-data-object creation times, the metadata BLAST's multi-version weighting
 * (§4.3) selects a weight version with.
 *
 * A data object is mapped to a PG under the weights that were current when it
 * was created, so every access to it - the first write and every read after -
 * has to present the same creation time or they will disagree about where the
 * object lives. The times therefore have to be durable, and durable *before*
 * the data write they describe: a crash between writing the object and
 * recording its time would leave data nobody can locate again.
 *
 * They live in the image header's omap, chunked (see cls_rbd.cc), so there is
 * no dependency on a central metadata service. This class caches the chunks a
 * client has touched; a chunk covers 4096 objects, i.e. 16 GB of a
 * default-configured image, so the load is rare after warm-up.
 *
 * Objects that are not image data - the header itself, rbd_directory, rbd_id -
 * cannot carry their own creation time, since locating them is what the time
 * would be needed for. They map under weight version 0, which never changes.
 */
template <typename ImageCtxT = ImageCtx>
class BlastObjectTimes {
public:
  /// Objects per omap chunk; must match RBD_BLAST_BTIME_CHUNK in cls_rbd.cc.
  static constexpr uint64_t CHUNK_SIZE = 4096;

  explicit BlastObjectTimes(ImageCtxT &image_ctx);

  /**
   * Creation time of @p object_no, if its chunk is already cached.
   *
   * @param timestamp set to the recorded time, or to utime_t() when the chunk
   *   is cached but holds no entry for this object (it has never been written)
   * @return false if the chunk is not cached, in which case the caller must
   *   load() before it can address the object
   */
  bool try_get(uint64_t object_no, utime_t *timestamp) const;

  /// Load the chunk covering @p object_no into the cache.
  void load(uint64_t object_no, Context *on_finish);

  /**
   * Give @p object_no a creation time if it has none, and report the one now
   * in force.
   *
   * Concurrent writers to the same object race here; the compare-and-set in
   * cls_rbd resolves it and every caller comes away with the same value, so
   * they all address the object identically.
   *
   * @param timestamp receives the winning value. It is reported directly
   *   rather than left for a later try_get, because the object's chunk may
   *   not be cached: the caller must address the object with the value that
   *   was actually recorded, or it will write where nothing can find it.
   */
  void claim(uint64_t object_no, utime_t *timestamp, Context *on_finish);

  /// Drop everything cached, e.g. when the image is being refreshed.
  void invalidate();

private:
  struct LoadRequest;
  struct ClaimRequest;

  static uint64_t chunk_of(uint64_t object_no) {
    return object_no / CHUNK_SIZE;
  }
  static uint32_t offset_of(uint64_t object_no) {
    return static_cast<uint32_t>(object_no % CHUNK_SIZE);
  }

  void cache_chunk(uint64_t chunk_no, std::map<uint32_t, utime_t> &&chunk);
  void cache_one(uint64_t object_no, const utime_t &timestamp);

  ImageCtxT &m_image_ctx;
  mutable ceph::shared_mutex m_lock;
  /// chunk index -> sparse map of offset-within-chunk to creation time
  std::map<uint64_t, std::map<uint32_t, utime_t>> m_chunks;
};

} // namespace librbd

extern template class librbd::BlastObjectTimes<librbd::ImageCtx>;

#endif // CEPH_LIBRBD_BLAST_OBJECT_TIMES_H
