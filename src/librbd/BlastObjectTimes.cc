// -*- mode:C++; tab-width:8; c-basic-offset:2; indent-tabs-mode:nil -*-
// vim: ts=8 sw=2 smarttab

#include "librbd/BlastObjectTimes.h"
#include "librbd/ImageCtx.h"
#include "librbd/Utils.h"
#include "cls/rbd/cls_rbd_client.h"
#include "common/Clock.h"
#include "common/dout.h"
#include "common/errno.h"
#include "include/Context.h"
#include "include/ceph_assert.h"
#include "include/rados/librados.hpp"

#define dout_subsys ceph_subsys_rbd
#undef dout_prefix
#define dout_prefix *_dout << "librbd::BlastObjectTimes: " << this << " " \
                           << __func__ << ": "

namespace librbd {

using util::create_rados_callback;

template <typename I>
BlastObjectTimes<I>::BlastObjectTimes(I &image_ctx)
  : m_image_ctx(image_ctx),
    m_lock(ceph::make_shared_mutex("librbd::BlastObjectTimes::m_lock")) {
}

template <typename I>
bool BlastObjectTimes<I>::try_get(uint64_t object_no,
                                  utime_t *timestamp) const {
  std::shared_lock locker{m_lock};
  auto chunk = m_chunks.find(chunk_of(object_no));
  if (chunk == m_chunks.end()) {
    return false;
  }
  auto entry = chunk->second.find(offset_of(object_no));
  // A cached chunk with no entry means the object has never been written, so
  // it has no creation time yet - not that the chunk is unknown.
  *timestamp = entry == chunk->second.end() ? utime_t() : entry->second;
  return true;
}

template <typename I>
void BlastObjectTimes<I>::cache_chunk(uint64_t chunk_no,
                                      std::map<uint32_t, utime_t> &&chunk) {
  std::unique_lock locker{m_lock};
  m_chunks[chunk_no] = std::move(chunk);
}

template <typename I>
void BlastObjectTimes<I>::cache_one(uint64_t object_no,
                                    const utime_t &timestamp) {
  std::unique_lock locker{m_lock};
  // Only record into a chunk that is already loaded. Creating one here would
  // make it look fully known while holding a single entry, and every other
  // object in it would then read as "never written".
  auto chunk = m_chunks.find(chunk_of(object_no));
  if (chunk != m_chunks.end()) {
    chunk->second[offset_of(object_no)] = timestamp;
  }
}

template <typename I>
void BlastObjectTimes<I>::invalidate() {
  std::unique_lock locker{m_lock};
  m_chunks.clear();
}

/// Reads one chunk of the header's creation-time map into the cache.
template <typename I>
struct BlastObjectTimes<I>::LoadRequest {
  BlastObjectTimes<I> *owner;
  uint64_t chunk_no;
  Context *on_finish;
  bufferlist out_bl;

  void complete(int r) {
    CephContext *cct = owner->m_image_ctx.cct;
    if (r == 0) {
      std::map<uint32_t, utime_t> chunk;
      auto it = out_bl.cbegin();
      r = cls_client::blast_btime_get_finish(&it, &chunk);
      if (r == 0) {
        owner->cache_chunk(chunk_no, std::move(chunk));
      } else {
        lderr(cct) << "failed to decode creation-time chunk " << chunk_no
                   << ": " << cpp_strerror(r) << dendl;
      }
    } else if (r == -ENOENT) {
      // No chunk recorded yet: every object it covers is unwritten.
      owner->cache_chunk(chunk_no, {});
      r = 0;
    } else {
      lderr(cct) << "failed to read creation-time chunk " << chunk_no << ": "
                 << cpp_strerror(r) << dendl;
    }
    Context *ctx = on_finish;
    delete this;
    ctx->complete(r);
  }
};

template <typename I>
void BlastObjectTimes<I>::load(uint64_t object_no, Context *on_finish) {
  const uint64_t chunk_no = chunk_of(object_no);
  {
    std::shared_lock locker{m_lock};
    if (m_chunks.count(chunk_no) > 0) {
      // Already cached; nothing to wait for.
      on_finish->complete(0);
      return;
    }
  }

  ldout(m_image_ctx.cct, 20) << "object_no=" << object_no << " chunk="
                             << chunk_no << dendl;

  auto request = new LoadRequest{this, chunk_no, on_finish, {}};
  librados::ObjectReadOperation op;
  cls_client::blast_btime_get_start(&op, chunk_no);

  auto ctx = new LambdaContext([request](int r) { request->complete(r); });
  librados::AioCompletion *comp = create_rados_callback(ctx);
  int r = m_image_ctx.md_ctx.aio_operate(m_image_ctx.header_oid, comp, &op,
                                         &request->out_bl);
  ceph_assert(r == 0);
  comp->release();
}

/// Claims a creation time for one object, or picks up whoever claimed it first.
template <typename I>
struct BlastObjectTimes<I>::ClaimRequest {
  BlastObjectTimes<I> *owner;
  uint64_t object_no;
  utime_t *out_timestamp;
  Context *on_finish;
  bufferlist out_bl;

  void complete(int r) {
    CephContext *cct = owner->m_image_ctx.cct;
    if (r == 0) {
      utime_t timestamp;
      auto it = out_bl.cbegin();
      r = cls_client::blast_btime_set_finish(&it, &timestamp);
      if (r == 0) {
        *out_timestamp = timestamp;
        owner->cache_one(object_no, timestamp);
      } else {
        lderr(cct) << "failed to decode claimed creation time for object "
                   << object_no << ": " << cpp_strerror(r) << dendl;
      }
    } else {
      lderr(cct) << "failed to claim creation time for object " << object_no
                 << ": " << cpp_strerror(r) << dendl;
    }
    Context *ctx = on_finish;
    delete this;
    ctx->complete(r);
  }
};

template <typename I>
void BlastObjectTimes<I>::claim(uint64_t object_no, utime_t *timestamp,
                                Context *on_finish) {
  utime_t existing;
  if (try_get(object_no, &existing) && existing != utime_t()) {
    // Already claimed and cached; the header round trip is only owed once per
    // object, on its very first write.
    *timestamp = existing;
    on_finish->complete(0);
    return;
  }

  ldout(m_image_ctx.cct, 20) << "object_no=" << object_no << dendl;

  auto request = new ClaimRequest{this, object_no, timestamp, on_finish, {}};
  librados::ObjectWriteOperation op;
  cls_client::blast_btime_set_start(&op, object_no, ceph_clock_now(),
                                    &request->out_bl, nullptr);

  auto ctx = new LambdaContext([request](int r) { request->complete(r); });
  librados::AioCompletion *comp = create_rados_callback(ctx);
  int r = m_image_ctx.md_ctx.aio_operate(m_image_ctx.header_oid, comp, &op,
                                         librados::OPERATION_RETURNVEC);
  ceph_assert(r == 0);
  comp->release();
}

} // namespace librbd

template class librbd::BlastObjectTimes<librbd::ImageCtx>;
