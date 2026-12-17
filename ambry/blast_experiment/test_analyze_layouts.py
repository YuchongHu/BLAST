#!/usr/bin/env python3
"""Tests for the BLAST partition-weight solver (Algorithm 1, §4.1).

Run with: python3 -m unittest discover -s ambry/blast_experiment
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from analyze_layouts import (  # noqa: E402
    blast_weights,
    bounded_blast_weights,
    load_layout,
    resource_loads,
)

LAYOUT_DIR = Path(__file__).resolve().parent / "layouts"

# OSDs 0-1 carry two partitions each, OSDs 2-3 carry four each, so uniform
# weights would overload 2-3 by exactly a factor of two.
SKEWED_MEMBERSHIPS = [(0, 1), (0, 1), (2, 3), (2, 3), (2, 3), (2, 3)]


def one_partition_alone_on_a_disk(partition_count: int = 100):
  """Disk 0 holds a single partition while disk 1 holds all the rest."""
  return [(0,)] + [(1,)] * (partition_count - 1)


class BlastWeightsTest(unittest.TestCase):

  def test_equalizes_load_on_a_hand_checkable_layout(self):
    weights, _, _ = blast_weights(SKEWED_MEMBERSHIPS, 4, 2)

    # The two partitions on the under-loaded disks must each attract twice the
    # share of the four partitions on the over-loaded disks.
    for index in (0, 1):
      self.assertAlmostEqual(0.25, weights[index], places=9)
    for index in (2, 3, 4, 5):
      self.assertAlmostEqual(0.125, weights[index], places=9)

  def test_weights_sum_to_one(self):
    weights, _, _ = blast_weights(SKEWED_MEMBERSHIPS, 4, 2)
    self.assertAlmostEqual(1.0, sum(weights), places=12)

  def test_weights_are_positive(self):
    layout = load_layout(LAYOUT_DIR / "p0256_seed00001.json")
    weights, _, _ = blast_weights(
        layout.disk_memberships, len(layout.disk_keys), layout.replication_factor
    )
    for index, weight in enumerate(weights):
      self.assertGreater(weight, 0.0, f"partition {index}")

  def test_hits_the_target_load_on_every_disk(self):
    layout = load_layout(LAYOUT_DIR / "p0256_seed00001.json")
    disk_count = len(layout.disk_keys)
    weights, _, _ = blast_weights(
        layout.disk_memberships, disk_count, layout.replication_factor
    )

    target = layout.replication_factor / disk_count
    loads = resource_loads(weights, layout.disk_memberships, disk_count)
    self.assertLess(max(abs(load - target) for load in loads), 1e-13)

  def test_reaches_machine_precision_residual(self):
    # 256 partitions over 32 disks is massively underdetermined, so a
    # zero-residual weight vector exists and the solver should land on it
    # rather than merely close to it.
    layout = load_layout(LAYOUT_DIR / "p0256_seed00001.json")
    _, _, objective = blast_weights(
        layout.disk_memberships, len(layout.disk_keys), layout.replication_factor
    )
    self.assertLess(objective, 1e-28)

  def test_converges_in_far_fewer_iterations_than_projected_gradient(self):
    # LSQR reaches the optimum of this layout in a couple of dozen Krylov
    # steps; the projected-gradient method it replaced needed 67.
    layout = load_layout(LAYOUT_DIR / "p0256_seed00001.json")
    _, iterations, _ = blast_weights(
        layout.disk_memberships, len(layout.disk_keys), layout.replication_factor
    )
    self.assertLessEqual(iterations, 40)

  def test_solves_every_shipped_layout(self):
    for path in sorted(LAYOUT_DIR.glob("*.json")):
      with self.subTest(layout=path.name):
        layout = load_layout(path)
        disk_count = len(layout.disk_keys)
        weights, _, objective = blast_weights(
            layout.disk_memberships, disk_count, layout.replication_factor
        )
        self.assertEqual(layout.partition_count, len(weights))
        self.assertAlmostEqual(1.0, sum(weights), places=12)
        self.assertLess(objective, 1e-28)


class BoundedBlastWeightsTest(unittest.TestCase):

  def test_respects_its_box(self):
    layout = load_layout(LAYOUT_DIR / "p0256_seed00001.json")
    partition_count = layout.partition_count
    weights, _, _ = bounded_blast_weights(
        layout.disk_memberships, len(layout.disk_keys), layout.replication_factor
    )

    lower = 0.5 / partition_count
    upper = 1.5 / partition_count
    self.assertGreaterEqual(min(weights), lower - 1e-15)
    self.assertLessEqual(max(weights), upper + 1e-15)

  def test_leaves_an_already_feasible_solution_alone(self):
    # Every shipped layout sits well inside the box, so the bounds must not
    # pull the solution off the least-squares optimum.
    layout = load_layout(LAYOUT_DIR / "p0256_seed00001.json")
    disk_count = len(layout.disk_keys)
    unbounded, _, _ = blast_weights(
        layout.disk_memberships, disk_count, layout.replication_factor
    )
    bounded, _, _ = bounded_blast_weights(
        layout.disk_memberships, disk_count, layout.replication_factor
    )

    self.assertLess(max(abs(a - b) for a, b in zip(unbounded, bounded)), 1e-12)

  def test_caps_a_partition_that_would_otherwise_dominate(self):
    # Balancing exactly would hand the lone partition on disk 0 half of all
    # writes, i.e. 50x the average share.
    memberships = one_partition_alone_on_a_disk(100)
    weights, _, _ = bounded_blast_weights(memberships, 2, 1)

    upper = 1.5 / 100
    self.assertAlmostEqual(upper, weights[0], places=12)
    self.assertAlmostEqual(1.0, sum(weights), places=12)
    self.assertLessEqual(max(weights), upper + 1e-15)
    self.assertGreaterEqual(min(weights), 0.5 / 100 - 1e-15)


if __name__ == "__main__":
  unittest.main()
