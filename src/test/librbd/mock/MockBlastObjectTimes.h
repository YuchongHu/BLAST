// -*- mode:C++; tab-width:8; c-basic-offset:2; indent-tabs-mode:t -*-
// vim: ts=8 sw=2 smarttab

#ifndef CEPH_TEST_LIBRBD_MOCK_BLAST_OBJECT_TIMES_H
#define CEPH_TEST_LIBRBD_MOCK_BLAST_OBJECT_TIMES_H

#include "include/Context.h"
#include "include/utime.h"
#include "gmock/gmock.h"

namespace librbd {

struct MockBlastObjectTimes {
  /// Default behaviour is "every object already has version 0", which is what
  /// an image on a pool without BLAST weighting looks like, so tests that do
  /// not care about weight versions need no expectations.
  MOCK_METHOD2(try_get, bool(uint64_t object_no, utime_t *timestamp));
  MOCK_METHOD2(load, void(uint64_t object_no, Context *on_finish));
  MOCK_METHOD3(claim, void(uint64_t object_no, utime_t *timestamp,
                           Context *on_finish));
  MOCK_METHOD0(invalidate, void());

  MockBlastObjectTimes() {
    using ::testing::_;
    using ::testing::Invoke;
    using ::testing::Return;
    ON_CALL(*this, try_get(_, _))
      .WillByDefault(Invoke([](uint64_t, utime_t *timestamp) {
          *timestamp = utime_t();
          return true;
        }));
    ON_CALL(*this, load(_, _))
      .WillByDefault(Invoke([](uint64_t, Context *on_finish) {
          on_finish->complete(0);
        }));
    ON_CALL(*this, claim(_, _, _))
      .WillByDefault(Invoke([](uint64_t, utime_t *timestamp,
                               Context *on_finish) {
          *timestamp = utime_t();
          on_finish->complete(0);
        }));
  }
};

} // namespace librbd

#endif // CEPH_TEST_LIBRBD_MOCK_BLAST_OBJECT_TIMES_H
