import unittest
from unittest import mock

from openpilot.system.hardware import power_monitoring as pm_mod
from openpilot.system.hardware.power_monitoring import PowerMonitoring, DELAY_SHUTDOWN_TIME_S, MAX_TIME_OFFROAD_S

NOW = 100_000.  # monotonic now; offroad timestamps are relative to it


class FakeParams:
  def __init__(self, **values):
    self.values = values

  def get(self, key, *args, **kwargs):
    return self.values.get(key)

  def get_bool(self, key, *args, **kwargs):
    return bool(self.values.get(key, False))


class TestAutoShutdown(unittest.TestCase):
  def pm(self, **params):
    with mock.patch.object(pm_mod, "Params", return_value=FakeParams(**params)):
      return PowerMonitoring()

  def shutdown(self, pm, offroad_s, ignition=False, in_car=True, started_seen=True):
    with mock.patch("time.monotonic", return_value=NOW):
      return pm.should_shutdown(ignition, in_car, NOW - offroad_s, started_seen)

  def test_off_path_is_upstream(self):
    # missing param and -5 both mean off: nothing shuts down before upstream's own 30h limit
    for pm in (self.pm(), self.pm(dp_dev_auto_shutdown_in=-5)):
      self.assertFalse(self.shutdown(pm, MAX_TIME_OFFROAD_S - 1))
      self.assertTrue(self.shutdown(pm, MAX_TIME_OFFROAD_S + 1))

  def test_timer(self):
    pm = self.pm(dp_dev_auto_shutdown_in=10)
    self.assertFalse(self.shutdown(pm, 10 * 60 - 1))
    self.assertTrue(self.shutdown(pm, 10 * 60 + 1))

  def test_zero_is_not_off(self):
    # `or -5` used to turn 0 into off; 0 now shuts down as soon as upstream's delay allows
    pm = self.pm(dp_dev_auto_shutdown_in=0)
    self.assertFalse(self.shutdown(pm, DELAY_SHUTDOWN_TIME_S - 1))
    self.assertTrue(self.shutdown(pm, DELAY_SHUTDOWN_TIME_S + 1))

  def test_change_applies_without_restart(self):
    pm = self.pm(dp_dev_auto_shutdown_in=-5)
    self.assertFalse(self.shutdown(pm, 60 * 60))
    pm.params.values["dp_dev_auto_shutdown_in"] = 30
    self.assertTrue(self.shutdown(pm, 60 * 60))

  def test_upstream_guards_still_apply(self):
    pm = self.pm(dp_dev_auto_shutdown_in=5)
    self.assertFalse(self.shutdown(pm, 60 * 60, ignition=True))  # force-offroad / blocked startup: car running
    self.assertFalse(self.shutdown(pm, 60 * 60, in_car=False))   # bench
    self.assertFalse(self.shutdown(pm, 60 * 60, started_seen=False))
    pm.params.values["DisablePowerDown"] = True
    self.assertFalse(self.shutdown(pm, 60 * 60))


if __name__ == "__main__":
  unittest.main()
