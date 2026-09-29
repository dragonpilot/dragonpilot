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

Display units for dashy: the metric flag and the number formatting that depends on
it. All formatting happens here so the web frontend is a pure display layer.
"""

from opendbc.car.common.conversions import Conversions

M_TO_FT = 3.28084
SET_SPEED_NA = 255

_is_metric = True


def refresh_metric_preference(params):
  """Re-read IsMetric (called periodically so the toggle takes effect live)."""
  global _is_metric
  try:
    _is_metric = params.get_bool("IsMetric")
  except Exception:
    _is_metric = True


def set_metric(metric: bool):
  """For tests and callers that already know the answer."""
  global _is_metric
  _is_metric = metric


def is_metric() -> bool:
  return _is_metric


def format_speed(speed_ms: float) -> str:
  """m/s -> whole km/h or mph."""
  if _is_metric:
    return f"{max(0, speed_ms * Conversions.MS_TO_KPH):.0f}"
  return f"{max(0, speed_ms * Conversions.MS_TO_MPH):.0f}"


def get_speed_unit() -> str:
  return "km/h" if _is_metric else "mph"


def get_distance_unit() -> str:
  return "km" if _is_metric else "mi"


def get_cruise_speed(v_cruise_cluster: float) -> int:
  """Set speed in display units, or SET_SPEED_NA when not set."""
  if not (0 < v_cruise_cluster < SET_SPEED_NA):
    return SET_SPEED_NA
  set_speed = v_cruise_cluster
  if not _is_metric:
    set_speed *= Conversions.KPH_TO_MPH
  return round(set_speed)


def format_temp(temp_c: float) -> str:
  if temp_c <= 0:
    return "--"
  return f"{temp_c:.0f}°" if _is_metric else f"{temp_c * 9 / 5 + 32:.0f}°"
