import math
import unittest
from types import SimpleNamespace
from unittest import mock

import pyray as rl

from openpilot.selfdrive.ui import UI_BORDER_SIZE
from openpilot.selfdrive.ui.ui_state import UIStatus
from dragonpilot.selfdrive.ui.onroad import border_indicator as bo
from dragonpilot.selfdrive.ui.onroad.border_indicator import (
  DpBorderIndicator, indicator_side_state,
  INDICATOR_BLINK_RATE_FAST, INDICATOR_BLINK_RATE_STD,
  INDICATOR_COLOR_BSM, INDICATOR_COLOR_BLINKER, TRANSPARENT,
  EGPU_COLOR_OK, EGPU_COLOR_FAULT, EGPU_TAIL, corner_paths,
  EGPU_ALPHA_NOT_COMPILED, EGPU_ALPHA_FALLBACK,
)

W, H = 2160, 1080


def rgba(c):
  return (c.r, c.g, c.b, c.a)


class FakeSm:
  """Minimal SubMaster stand-in. __getitem__ must live on the type, not the instance."""
  def __init__(self, data, recv_frame, alive):
    self._data, self.recv_frame, self.alive = data, recv_frame, alive

  def __getitem__(self, k):
    return self._data[k]


def fake_sm(chestnut_present=True, model_recv=10, model_alive=True,
            left_blinker=False, right_blinker=False,
            left_bsm=False, right_bsm=False):
  cs = SimpleNamespace(leftBlinker=left_blinker, rightBlinker=right_blinker,
                       leftBlindspot=left_bsm, rightBlindspot=right_bsm)
  data = {'carState': cs, 'deviceState': SimpleNamespace(chestnutPresent=chestnut_present)}
  return FakeSm(data, {'modelV2': model_recv}, {'modelV2': model_alive})


def fake_ui_state(status=UIStatus.DISENGAGED, usbgpu=True, compiled=True,
                  active=True, loading=False, started_frame=0):
  return SimpleNamespace(status=status, usbgpu=usbgpu, usbgpu_compiled=compiled,
                         usbgpu_active=active, usbgpu_loading=loading,
                         started_frame=started_frame)


# --------------------------------------------------------------------------
# side strips (pure)
# --------------------------------------------------------------------------
class TestIndicatorSideState(unittest.TestCase):
  def test_idle_clears_and_resets_count(self):
    show, count, color = indicator_side_state(False, False, True, 7)
    self.assertFalse(show)
    self.assertEqual(count, 0)
    self.assertEqual(rgba(color), rgba(TRANSPARENT))

  def test_bsm_alone_is_solid(self):
    show, count, color = indicator_side_state(False, True, False, 0)
    self.assertTrue(show)
    self.assertEqual(rgba(color), rgba(INDICATOR_COLOR_BSM))
    for _ in range(INDICATOR_BLINK_RATE_FAST * 3):
      show, count, _ = indicator_side_state(False, True, show, count)
      self.assertTrue(show)

  def test_blinker_toggles_at_standard_rate(self):
    show, _, color = indicator_side_state(True, False, False, INDICATOR_BLINK_RATE_STD - 1)
    self.assertTrue(show)
    self.assertEqual(rgba(color), rgba(INDICATOR_COLOR_BLINKER))

  def test_blinker_holds_between_toggles(self):
    show, _, _ = indicator_side_state(True, False, False, 0)
    self.assertFalse(show)

  def test_bsm_plus_blinker_blinks_fast_and_is_yellow(self):
    show, _, color = indicator_side_state(True, True, False, INDICATOR_BLINK_RATE_FAST - 1)
    self.assertTrue(show)
    self.assertEqual(rgba(color), rgba(INDICATOR_COLOR_BSM))

  def test_count_accumulates_while_active(self):
    count = 0
    for i in range(1, 6):
      _, count, _ = indicator_side_state(True, False, False, count)
      self.assertEqual(count, i)


# --------------------------------------------------------------------------
# eGPU state -> colour mapping
# --------------------------------------------------------------------------
class TestEgpuColorMapping(unittest.TestCase):
  def _update(self, ui, sm=None):
    o = DpBorderIndicator()
    with mock.patch.object(bo, 'ui_state', ui):
      o._update_egpu(sm or fake_sm())
    return o

  def test_absent_hides(self):
    o = self._update(fake_ui_state(usbgpu=False))
    self.assertFalse(o._egpu_show)

  def test_running_is_solid_white(self):
    o = self._update(fake_ui_state())
    self.assertTrue(o._egpu_show)
    self.assertEqual(rgba(o._egpu_color), rgba(EGPU_COLOR_OK))

  def test_not_compiled_is_dim_white(self):
    o = self._update(fake_ui_state(compiled=False))
    self.assertEqual(o._egpu_color.r, EGPU_COLOR_OK.r)
    self.assertEqual(o._egpu_color.a, int(255 * EGPU_ALPHA_NOT_COMPILED))

  def test_failed_is_solid_orange(self):
    o = self._update(fake_ui_state(active=False))
    self.assertEqual(rgba(o._egpu_color), rgba(EGPU_COLOR_FAULT))

  def test_fallback_is_dim_orange(self):
    ui = fake_ui_state(status=UIStatus.ENGAGED, active=False)
    o = self._update(ui)  # ENGAGED + not active -> latches small model, and active False -> failed
    self.assertEqual(o._egpu_color.r, EGPU_COLOR_FAULT.r)
    self.assertEqual(o._egpu_color.a, int(255 * EGPU_ALPHA_FALLBACK))

  def test_loading_pulses_within_bounds(self):
    seen = set()
    for t in (0.0, 0.15, 0.3, 0.45):
      with mock.patch.object(bo.rl, 'get_time', return_value=t):
        o = self._update(fake_ui_state(loading=True))
      self.assertTrue(o._egpu_show)
      self.assertEqual(o._egpu_color.r, EGPU_COLOR_OK.r)
      self.assertGreaterEqual(o._egpu_color.a, int(255 * 0.35) - 1)
      self.assertLessEqual(o._egpu_color.a, 255)
      seen.add(o._egpu_color.a)
    self.assertGreater(len(seen), 1, "pulse should vary with time")

  def test_unplugged_mid_drive_is_failure_not_absent(self):
    # ui_state.usbgpu is sticky onroad, but chestnutPresent drops
    o = self._update(fake_ui_state(), fake_sm(chestnut_present=False))
    self.assertTrue(o._egpu_show)
    self.assertEqual(rgba(o._egpu_color), rgba(EGPU_COLOR_FAULT))

  def test_downloaded_blinks_between_bright_and_dim(self):
    o = DpBorderIndicator()
    with mock.patch.object(bo, 'ui_state', fake_ui_state(compiled=False, active=False)):
      o._update_egpu(fake_sm())                 # drive starts without the model
    seen = set()
    for t in (0.1, 0.6):
      with mock.patch.object(bo.rl, 'get_time', return_value=t), \
           mock.patch.object(bo, 'ui_state', fake_ui_state(compiled=True, active=False)):
        o._update_egpu(fake_sm())               # it arrives mid-drive
      self.assertEqual(o._egpu_color.r, EGPU_COLOR_OK.r, "downloaded is white, not the fault orange")
      seen.add(o._egpu_color.a)
    self.assertEqual(seen, {255, int(255 * EGPU_ALPHA_NOT_COMPILED)})

  def test_a_model_present_at_drive_start_still_fails_orange(self):
    o = self._update(fake_ui_state(compiled=True, active=False))
    self.assertEqual(rgba(o._egpu_color), rgba(EGPU_COLOR_FAULT))

  def test_next_drive_resets_the_downloaded_latch(self):
    o = DpBorderIndicator()
    with mock.patch.object(bo, 'ui_state', fake_ui_state(compiled=False, active=False)):
      o._update_egpu(fake_sm())
    with mock.patch.object(bo, 'ui_state', fake_ui_state(compiled=True, active=False, started_frame=500)):
      o._update_egpu(fake_sm())                 # new drive, model there but failed to load
    self.assertEqual(rgba(o._egpu_color), rgba(EGPU_COLOR_FAULT))

  def test_downloading_sets_progress_on_dim_corners(self):
    o = DpBorderIndicator()
    with mock.patch.object(o, '_download_progress', return_value=0.4), \
         mock.patch.object(bo, 'ui_state', fake_ui_state(compiled=False, active=False)):
      o._update_egpu(fake_sm())
    self.assertEqual(o._egpu_progress, 0.4)
    self.assertEqual(o._egpu_color.a, int(255 * EGPU_ALPHA_NOT_COMPILED))

  def test_progress_ignored_once_the_model_is_there(self):
    o = DpBorderIndicator()
    with mock.patch.object(o, '_download_progress', return_value=0.4), \
         mock.patch.object(bo, 'ui_state', fake_ui_state()):
      o._update_egpu(fake_sm())
    self.assertIsNone(o._egpu_progress)


class TestDownloadProgress(unittest.TestCase):
  def _progress(self, state, done, total):
    o = DpBorderIndicator()
    ext = SimpleNamespace(state=state, bytesDone=done, bytesTotal=total)
    o._download_sm = mock.MagicMock()
    o._download_sm.__getitem__.return_value = ext
    return o._download_progress()

  def test_fraction_while_downloading(self):
    self.assertAlmostEqual(self._progress('downloading', 25, 100), 0.25)

  def test_none_outside_downloading(self):
    for state in ('idle', 'checking', 'ready', 'blocked', 'failed'):
      self.assertIsNone(self._progress(state, 25, 100), state)

  def test_none_without_a_total(self):
    self.assertIsNone(self._progress('downloading', 0, 0))

  def test_none_without_the_chestnut_service(self):
    o = DpBorderIndicator()
    o._download_sm = None
    self.assertIsNone(o._download_progress())


# --------------------------------------------------------------------------
# small-model latch
# --------------------------------------------------------------------------
class TestSmallModelLatch(unittest.TestCase):
  def test_latches_on_engage_without_big_model(self):
    o = DpBorderIndicator()
    with mock.patch.object(bo, 'ui_state', fake_ui_state(status=UIStatus.ENGAGED, active=False)):
      o._update_egpu(fake_sm())
    self.assertTrue(o._egpu_small_model_engaged)

  def test_does_not_latch_when_big_model_is_active(self):
    o = DpBorderIndicator()
    with mock.patch.object(bo, 'ui_state', fake_ui_state(status=UIStatus.ENGAGED, active=True)):
      o._update_egpu(fake_sm())
    self.assertFalse(o._egpu_small_model_engaged)

  def test_clears_on_disengage(self):
    o = DpBorderIndicator()
    o._egpu_small_model_engaged = True
    with mock.patch.object(bo, 'ui_state', fake_ui_state(status=UIStatus.DISENGAGED)):
      o._update_egpu(fake_sm())
    self.assertFalse(o._egpu_small_model_engaged)


# --------------------------------------------------------------------------
# drawing: geometry and order
# --------------------------------------------------------------------------
class TestDrawing(unittest.TestCase):
  def _capture(self, fn):
    """Rectangles (side strips) and rings (eGPU arcs), in draw order."""
    calls = []
    with mock.patch.object(bo.rl, 'draw_rectangle', side_effect=lambda x, y, w, h, c: calls.append(('rect', x, y, w, h, c))), \
         mock.patch.object(bo.rl, 'draw_ring', side_effect=lambda ctr, ri, ro, a0, a1, n, c: calls.append(('ring', ctr, ri, ro, a0, a1, c))):
      fn()
    return calls

  def _corners(self, progress=None, w=W, h=H):
    o = DpBorderIndicator()
    o._egpu_color = EGPU_COLOR_OK
    o._egpu_progress = progress
    return self._capture(lambda: o._draw_egpu_corners(rl.Rectangle(0, 0, w, h)))

  def _box(self, c):
    """Bounding box (xmin, ymin, xmax, ymax) of a captured rect or quarter-ring piece."""
    if c[0] == 'rect':
      _, x, y, w, h, _ = c
      return x, y, x + w, y + h
    _, ctr, ri, ro, a0, a1, _ = c
    pts = [(ctr.x + rr * math.cos(math.radians(a)), ctr.y + rr * math.sin(math.radians(a)))
           for rr in (ri, ro) for a in (a0, (a0 + a1) / 2, a1)]
    return min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)

  def _overlap(self, p, q):
    a, b = self._box(p), self._box(q)
    return min(a[2], b[2]) - max(a[0], b[0]) > 0.5 and min(a[3], b[3]) - max(a[1], b[1]) > 0.5

  def test_each_corner_is_two_arc_halves_and_a_tail_along_the_edge(self):
    calls = self._corners()
    rings = [c for c in calls if c[0] == 'ring']
    tails = [c for c in calls if c[0] == 'rect']
    self.assertEqual(len(rings), 8, "4 corners x 2 halves")
    self.assertTrue(all(abs((c[5] - c[4]) - 45) < 1e-6 for c in rings))
    self.assertEqual(sorted((t[3], t[4]) for t in tails if t[4] == UI_BORDER_SIZE),
                     [(EGPU_TAIL, UI_BORDER_SIZE)] * 4, "a full tail along the top and bottom edges")

  def test_arcs_sit_on_the_border_band(self):
    for c in self._corners():
      if c[0] == 'ring':
        self.assertAlmostEqual(c[3] - c[2], UI_BORDER_SIZE)
        self.assertAlmostEqual(c[2], 0.12 * (H - 2 * UI_BORDER_SIZE) / 2)

  def test_pieces_stay_on_screen(self):
    for c in self._corners():
      x0, y0, x1, y1 = self._box(c)
      self.assertTrue(x0 >= -0.01 and y0 >= -0.01 and x1 <= W + 0.01 and y1 <= H + 0.01, c)

  def test_no_piece_is_drawn_twice(self):
    # the old L doubled its translucent colour where the strips crossed
    calls = [c for c in self._corners() if c[0] == 'rect']
    for i, p in enumerate(calls):
      for q in calls[i + 1:]:
        self.assertFalse(self._overlap(p, q), (p, q))

  def test_tails_leave_no_gap_at_the_arc(self):
    # the join must reach the arc's fractional end, in both directions: rounding it the
    # same way for both left a 1 px unlit column on the right-hand and bottom corners
    for path in corner_paths(rl.Rectangle(0, 0, W, H)):
      for end in path.ends:
        for c in self._capture(lambda: path.draw_half(end, 1.0, EGPU_COLOR_OK)):
          if c[0] != 'rect':
            continue
          _, x, y, w, h, _ = c
          lo, hi, at = (x, x + w, path.center.x) if h == UI_BORDER_SIZE else (y, y + h, path.center.y)
          self.assertLessEqual(lo, at + 1e-6)
          self.assertGreaterEqual(hi, at - 1e-6)
          self.assertTrue(lo <= at <= hi, f"tail {lo}..{hi} does not reach the arc end at {at}")

  def test_nothing_reaches_the_side_strips(self):
    strip_top, strip_bottom = 4 * UI_BORDER_SIZE, H - 4 * UI_BORDER_SIZE
    for c in self._corners():
      x0, y0, x1, y1 = self._box(c)
      on_side = x0 < UI_BORDER_SIZE or x1 > W - UI_BORDER_SIZE
      if on_side:
        self.assertTrue(y1 <= strip_top or y0 >= strip_bottom, f"{c[0]} y{y0}..{y1} reaches the strips")

  def test_side_tails_are_cut_short_to_keep_clear_of_strips(self):
    # a tall screen leaves room for a side tail; it still stops before the strip band
    for c in self._corners(h=2 * H):
      if c[0] == 'rect' and c[3] == UI_BORDER_SIZE:
        self.assertLessEqual(c[2] + c[4], 4 * UI_BORDER_SIZE)

  def test_progress_grows_from_the_middle_of_each_corner(self):
    dim, half = self._corners(), self._corners(progress=0.5)
    bright = half[len(dim):]
    self.assertTrue(bright, "a bright overlay is drawn")
    self.assertTrue(all(rgba(c[-1]) == rgba(EGPU_COLOR_OK) for c in bright))
    for c in bright:
      if c[0] == 'ring':
        self.assertTrue(c[4] % 90 == 45 or c[5] % 90 == 45, "anchored at the middle of the arc")

  def test_full_progress_retraces_the_dim_curve(self):
    dim = self._corners()
    full = self._corners(progress=1.0)[len(dim):]
    strip = lambda cs: [tuple(round(v, 3) if isinstance(v, float) else v for v in c[2:-1]) if c[0] == 'ring' else c[1:-1] for c in cs]
    self.assertEqual(strip(full), strip(dim))

  def test_zero_progress_draws_no_bright_curve(self):
    self.assertEqual(len(self._corners(progress=0.0)), len(self._corners()))

  def test_render_draws_corners_after_strips(self):
    o = DpBorderIndicator()
    ui = fake_ui_state()
    sm = fake_sm(left_bsm=True)  # force a left strip
    with mock.patch.object(bo, 'ui_state', SimpleNamespace(sm=sm, **vars(ui))):
      calls = self._capture(lambda: o.render(rl.Rectangle(0, 0, W, H)))
    self.assertEqual(calls[0][0], 'rect')
    self.assertEqual(calls[0][4], H - 8 * UI_BORDER_SIZE, "the strip must be drawn first")
    self.assertGreater(len(calls), 1, "then the corners")

  def test_render_skips_corners_when_absent(self):
    o = DpBorderIndicator()
    ui = fake_ui_state(usbgpu=False)
    sm = fake_sm(left_bsm=True)
    with mock.patch.object(bo, 'ui_state', SimpleNamespace(sm=sm, **vars(ui))):
      calls = self._capture(lambda: o.render(rl.Rectangle(0, 0, W, H)))
    self.assertEqual([c[0] for c in calls], ['rect'], "strip only, no corners")

if __name__ == "__main__":
  unittest.main()
