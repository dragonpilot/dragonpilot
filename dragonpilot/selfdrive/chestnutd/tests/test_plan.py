#!/usr/bin/env python3
"""
Copyright (c) 2026, Rick Lan

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, and/or sublicense,
for non-commercial purposes only, subject to the following conditions:

- The above copyright notice and this permission notice shall be included in
  all copies or substantial portions of the Software.
- Commercial use (e.g. use in a product, service, or activity intended to
  generate revenue) is prohibited without explicit written permission from
  the copyright holder.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED,
INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A
PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT
HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION
OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE
SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

dp - tests for the chestnut cache decision.

No network, no messaging, no params - just a temp directory. That is the reason
plan.py is separate from fetch.py and the daemon.
"""
import hashlib
import shutil
import tempfile
import unittest
from pathlib import Path

from dragonpilot.selfdrive.chestnutd import plan


def git_sha(b: bytes) -> str:
  return hashlib.sha1(b"blob %d\0" % len(b) + b).hexdigest()


def chunk(name, body, key="git_sha"):
  h = git_sha(body) if key == "git_sha" else hashlib.sha256(body).hexdigest()
  return {"name": name, "size": len(body), key: h}


class TestPlan(unittest.TestCase):
  def setUp(self):
    self.cache = Path(tempfile.mkdtemp())
    self.addCleanup(shutil.rmtree, self.cache, ignore_errors=True)

  def write(self, name, body):
    (self.cache / name).write_bytes(body)

  # --- digest / expected -------------------------------------------------
  def test_git_sha_keyed_chunk_hashes_as_a_git_blob(self):
    body = b"A" * 100
    c = chunk("a", body)
    self.write("a", body)
    self.assertEqual(plan.digest(self.cache / "a", c), git_sha(body))
    self.assertEqual(plan.expected(c), git_sha(body))

  def test_sha256_keyed_chunk_falls_back_to_sha256(self):
    body = b"B" * 100
    c = chunk("b", body, key="sha256")
    self.write("b", body)
    self.assertEqual(plan.digest(self.cache / "b", c), hashlib.sha256(body).hexdigest())

  # --- stale -------------------------------------------------------------
  def test_missing_chunk_is_stale(self):
    self.assertEqual(plan.stale(self.cache, [chunk("a", b"x")]), [chunk("a", b"x")])

  def test_matching_chunk_is_not_stale(self):
    body = b"C" * 50
    self.write("a", body)
    self.assertEqual(plan.stale(self.cache, [chunk("a", body)]), [])

  def test_right_size_wrong_bytes_is_stale(self):
    c = chunk("a", b"C" * 50)
    self.write("a", b"D" * 50)          # same length, different content
    self.assertEqual(plan.stale(self.cache, [c]), [c])

  def test_empty_chunk_is_complete_once_it_exists(self):
    c = chunk("z", b"")
    self.assertEqual(plan.stale(self.cache, [c]), [c])   # absent
    self.write("z", b"")
    self.assertEqual(plan.stale(self.cache, [c]), [])    # present, never hashed

  # --- superseded --------------------------------------------------------
  def test_leftovers_are_superseded_but_wanted_parts_are_kept(self):
    wanted = chunk("keep", b"x")
    self.write("keep", b"x")
    self.write("keep.part", b"x")       # resumable, still wanted
    self.write("old_chunk99of99", b"junk")
    self.write(".dp_reconciled", b"deadbeef")
    gone = {p.name for p in plan.superseded(self.cache, [wanted], keep={".dp_reconciled"})}
    self.assertEqual(gone, {"old_chunk99of99"})

  # --- space -------------------------------------------------------------
  def test_short_by_is_zero_when_there_is_room(self):
    need = [chunk("a", b"x" * 10)]
    self.assertEqual(plan.short_by(self.cache, need, plan.MIN_BYTES + 1000), 0)

  def test_short_by_counts_the_deleter_floor(self):
    need = [chunk("a", b"x" * 10)]
    self.assertEqual(plan.short_by(self.cache, need, plan.MIN_BYTES), 10)

  # --- incomplete --------------------------------------------------------
  def test_incomplete_lists_only_what_is_missing_or_wrong_size(self):
    ok, bad = chunk("ok", b"y" * 8), chunk("bad", b"y" * 8)
    self.write("ok", b"y" * 8)
    self.write("bad", b"y" * 4)
    self.assertEqual(plan.incomplete(self.cache, [ok, bad]), ["bad"])

  # --- may_reconcile -----------------------------------------------------
  def test_missing_model_downloads_onroad_and_offroad(self):
    self.assertTrue(plan.may_reconcile(onroad=True, manifest_present=False))
    self.assertTrue(plan.may_reconcile(onroad=False, manifest_present=False))

  def test_a_cache_modeld_may_be_reading_is_left_alone_onroad(self):
    self.assertFalse(plan.may_reconcile(onroad=True, manifest_present=True))

  def test_an_update_to_a_present_model_runs_once_parked(self):
    self.assertTrue(plan.may_reconcile(onroad=False, manifest_present=True))


if __name__ == "__main__":
  unittest.main()
