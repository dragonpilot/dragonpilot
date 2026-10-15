import unittest

import numpy as np

from openpilot.common.transformations.camera import DEVICE_CAMERAS
from openpilot.common.transformations.model import get_warp_matrix
from dragonpilot.selfdrive.modeld.mici_cam_emu import scale_device_camera

TIZI = DEVICE_CAMERAS[("tizi", "ox03c10")]
MICI = DEVICE_CAMERAS[("mici", "os04c10")]


class TestCamScale(unittest.TestCase):
  def test_off_path_is_upstream(self):
    # native width in: the very same object out, so modeld behaves exactly as upstream
    self.assertIs(scale_device_camera(TIZI, 1928), TIZI)
    self.assertIs(scale_device_camera(MICI, 1344), MICI)

  def test_three_quarter_frame(self):
    dc = scale_device_camera(TIZI, 1446)
    for cam, native in ((dc.narrow_road, TIZI.narrow_road), (dc.wide_road, TIZI.wide_road)):
      self.assertEqual(cam.size, (1446, 906))
      self.assertAlmostEqual(cam.focal_length, native.focal_length * 0.75)
    # wide focal lands exactly on the comma four's
    self.assertAlmostEqual(dc.wide_road.focal_length, MICI.wide_road.focal_length)

  def test_cabin_untouched(self):
    self.assertIs(scale_device_camera(TIZI, 1446).cabin, TIZI.cabin)

  def test_warp_samples_the_same_scene_point(self):
    # a model pixel must land on the same scene point in both frames, i.e. native = scaled / 0.75
    euler = np.array([0.0, 0.02, -0.01])
    dc = scale_device_camera(TIZI, 1446)
    for bigmodel, native, scaled in ((False, TIZI.narrow_road, dc.narrow_road), (True, TIZI.wide_road, dc.wide_road)):
      m_native = get_warp_matrix(euler, native.intrinsics, bigmodel)
      m_scaled = get_warp_matrix(euler, scaled.intrinsics, bigmodel)
      for px in ((0, 0), (256, 128), (511, 255)):
        p = np.array([*px, 1.0])
        a, b = m_native @ p, m_scaled @ p
        np.testing.assert_allclose(a[:2] / a[2], b[:2] / b[2] / 0.75, rtol=1e-6)


if __name__ == "__main__":
  unittest.main()
