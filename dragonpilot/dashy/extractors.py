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

dashy extractors: one function per cereal topic, each turning the SubMaster view into
the plain dict the web HUD draws. Pure over `sm` (plus the metric flag in units.py) so
they can be exercised with stub messages; the loop that decides *when* to run them is
dashyd.py.
"""

from openpilot.common.swaglog import cloudlog
from opendbc.car.common.conversions import Conversions

from dragonpilot.dashy import units

# Downsample factor for modelV2 arrays (33 points -> 17 points)
DOWNSAMPLE_FACTOR = 2


def downsample(arr):
  """Downsample list by factor."""
  if not arr:
    return []
  return list(arr[::DOWNSAMPLE_FACTOR])


def safe_get(obj, attr, default=None):
  """Safely get attribute from object."""
  try:
    return getattr(obj, attr, default)
  except Exception:
    return default


def extract_car_state(sm):
  """Extract carState fields used by dashy."""
  cs = sm['carState']
  v_ego = float(cs.vEgo)
  v_ego_cluster = float(cs.vEgoCluster)

  # Set speed: prefer carState.vCruiseCluster, fall back to carState.vCruise
  # if the cluster value isn't populated. Both are live on carState in 0.11.1;
  # the old controlsState set-speed fields moved into its deprecated group.
  v_cruise = float(cs.vCruiseCluster)
  if not (0 < v_cruise < units.SET_SPEED_NA):
    v_cruise = float(cs.vCruise)
  set_speed = units.get_cruise_speed(v_cruise)

  return {
    'vEgo': v_ego,
    'vEgoCluster': v_ego_cluster,
    'gearShifter': str(cs.gearShifter),
    'aEgo': float(cs.aEgo),
    'steeringAngleDeg': float(cs.steeringAngleDeg),
    'steeringPressed': bool(cs.steeringPressed),
    'gasPressed': bool(cs.gasPressed),
    'leftBlinker': bool(cs.leftBlinker),
    'rightBlinker': bool(cs.rightBlinker),
    'leftBlindspot': bool(cs.leftBlindspot),
    'rightBlindspot': bool(cs.rightBlindspot),
    'cruiseEnabled': bool(cs.cruiseState.enabled),
    # Pre-formatted display values
    'speedDisplay': units.format_speed(v_ego),
    'speedClusterDisplay': units.format_speed(v_ego_cluster) if v_ego_cluster > 0 else units.format_speed(v_ego),
    'setSpeed': set_speed,  # 255 = not set, otherwise display value
    'speedUnit': units.get_speed_unit(),
  }


def extract_selfdrive_state(sm):
  """Extract selfdriveState fields used by dashy."""
  ss = sm['selfdriveState']
  return {
    'enabled': bool(ss.enabled),
    'activeOverride': int(safe_get(ss, 'activeOverride', 0)),
    'experimentalMode': bool(ss.experimentalMode),
    'alertText1': str(ss.alertText1),
    'alertText2': str(ss.alertText2),
    'alertSize': str(ss.alertSize),
    'alertStatus': str(ss.alertStatus),
  }


def extract_chestnut_state_ext(sm):
  """dp - chestnut big-model download state (chestnutd, offroad only)."""
  e = sm['chestnutStateExt']
  return {
    'state': str(e.state),
    'chunksDone': e.chunksDone,
    'chunksTotal': e.chunksTotal,
    'bytesDone': e.bytesDone,
    'bytesTotal': e.bytesTotal,
    'detail': e.detail,
  }


def extract_device_state(sm):
  """Extract deviceState fields used by dashy."""
  ds = sm['deviceState']
  temp_c = float(safe_get(ds, 'maxTempC', 0))
  return {
    'cpuUsagePercent': list(ds.cpuUsagePercent) if ds.cpuUsagePercent else [],
    'gpuUsagePercent': int(ds.gpuUsagePercent),
    'memoryUsagePercent': int(ds.memoryUsagePercent),
    'freeSpacePercent': float(ds.freeSpacePercent),
    'maxTempC': temp_c,
    'thermalStatus': str(ds.thermalStatus),  # 'green' | 'yellow' | 'red' | 'danger'
    'fanSpeedPercentDesired': int(ds.fanSpeedPercentDesired),
    'powerDrawW': float(safe_get(ds, 'powerDrawW', 0)),
    'deviceType': str(ds.deviceType),
    'tempDisplay': units.format_temp(temp_c),
  }


def extract_lead(lead, sm):
  """Extract lead vehicle data."""
  d_rel = float(lead.dRel)
  v_rel = float(lead.vRel)
  y_rel = float(lead.yRel)
  has_lead = bool(lead.present)

  # Pre-format lead display values. Each metric ships as a
  # (value, unit) pair so the HUD can tabular-align numbers without
  # regex-parsing on the JS side.
  dist_value = "--"
  dist_unit = ""
  speed_value = "--"
  speed_unit_str = ""
  ttc_value = "—"
  ttc_unit = "s"
  ttc_urgent = False
  if has_lead:
    metric = units.is_metric()
    speed_unit_str = "km/h" if metric else "mph"
    dist_unit = "m" if metric else "ft"
    conv = Conversions.MS_TO_KPH if metric else Conversions.MS_TO_MPH
    dist_value = f"{d_rel:.1f}" if metric else f"{d_rel * units.M_TO_FT:.1f}"
    v_ego = float(sm['carState'].vEgo) if sm.valid['carState'] else 0
    # Lead's absolute speed = ego + relative (clamped to 0).
    lead_speed_disp = max(0.0, v_ego + v_rel) * conv
    speed_value = f"{lead_speed_disp:.1f}"
    if v_ego > 0:
      ttc = d_rel / v_ego
      if ttc < 5.0:
        ttc_value = f"{ttc:.1f}"
        ttc_urgent = True

  return {
    'status': has_lead,
    'dRel': d_rel,
    'yRel': y_rel,
    'vRel': v_rel,
    'distValue': dist_value,
    'distUnit': dist_unit,
    'speedValue': speed_value,
    'speedUnit': speed_unit_str,
    'ttcValue': ttc_value,
    'ttcUnit': ttc_unit,
    'ttcUrgent': ttc_urgent,
  }


def extract_radar_state(sm):
  """Extract radarState fields used by dashy."""
  rs = sm['radarState']
  return {
    'leadOne': extract_lead(rs.leadOne, sm),
    'leadTwo': extract_lead(rs.leadTwo, sm),
  }


def extract_live_tracks(sm):
  """Extract radarTracks radar points for bird's eye view.

  Filters out tracks that are already shown as leadOne or leadTwo.
  Uses radarTrackId matching: when radarState matches a radar track to a lead,
  radarTrackId changes from -1 (vision-only) to the track's ID.
  """
  try:
    lt = sm['radarTracks']
    points = []

    # Get lead vehicle radar track IDs to filter them out
    # radarTrackId = -1 means vision-only (no radar match)
    # radarTrackId >= 0 means matched to a radar track
    lead_track_ids = set()
    if sm.valid.get('radarState', False):
      rs = sm['radarState']
      if rs.leadOne.present and rs.leadOne.radarTrackId >= 0:
        lead_track_ids.add(rs.leadOne.radarTrackId)
      if rs.leadTwo.present and rs.leadTwo.radarTrackId >= 0:
        lead_track_ids.add(rs.leadTwo.radarTrackId)

    if hasattr(lt, 'points'):
      for pt in lt.points:
        # Skip if this track is already shown as a lead vehicle
        if pt.trackId in lead_track_ids:
          continue
        # Drop stationary clutter (sign posts, guardrails,
        # parked cars). |vRel| < 0.5 m/s ≈ standing still
        # relative to ego; not relevant traffic.
        if abs(pt.vRel) < 0.5:
          continue

        points.append(
          {
            'd': float(pt.dRel),
            'y': float(pt.yRel),
            'v': float(pt.vRel),
          }
        )
    return {'points': points}
  except Exception as e:
    cloudlog.warning(f"extract_live_tracks error: {e}")
    return {'points': []}


def extract_model_v2(sm):
  """Extract modelV2 fields used by dashy (downsampled)."""
  model = sm['modelV2']

  # Position
  pos = model.position
  position = {
    'x': downsample(list(pos.x)),
    'y': downsample(list(pos.y)),
    'z': downsample(list(pos.z)),
  }

  # Lane lines (4 lines)
  lane_lines = []
  for line in model.laneLines:
    lane_lines.append(
      {
        'x': downsample(list(line.x)),
        'y': downsample(list(line.y)),
        'z': downsample(list(line.z)),
      }
    )

  # Road edges (2 edges)
  road_edges = []
  for edge in model.roadEdges:
    road_edges.append(
      {
        'x': downsample(list(edge.x)),
        'y': downsample(list(edge.y)),
        'z': downsample(list(edge.z)),
      }
    )

  return {
    'position': position,
    'laneLines': lane_lines,
    'laneLineProbs': list(model.laneLineProbs) if hasattr(model, 'laneLineProbs') else [0, 0, 0, 0],
    'roadEdges': road_edges,
    'roadEdgeStds': list(model.roadEdgeStds) if hasattr(model, 'roadEdgeStds') else [1, 1],
  }


def extract_live_calibration(sm):
  """Extract liveCalibration fields used by dashy."""
  cal = sm['extrinsicsCalibration']
  return {
    'rpyCalib': list(cal.rpyCalib) if hasattr(cal, 'rpyCalib') and cal.rpyCalib else [],
    'calStatus': str(cal.calStatus) if hasattr(cal, 'calStatus') else 'uncalibrated',
    'height': list(cal.height) if hasattr(cal, 'height') else [],
  }


def extract_longitudinal_plan(sm):
  """Extract longitudinalPlan fields used by dashy."""
  lp = sm['longitudinalPlan']
  return {
    'allowThrottle': bool(safe_get(lp, 'allowThrottle', True)),
  }


def extract_controls_state_ext(sm):
  """Extract controlsStateExt fields used by dashy."""
  cse = sm['controlsStateExt']
  return {
    'alkaActive': bool(safe_get(cse, 'alkaActive', False)),
  }


def extract_car_params(sm):
  """Extract carParams fields used by dashy."""
  cp = sm['carParams']
  return {
    'openpilotLongitudinalControl': bool(safe_get(cp, 'openpilotLongitudinalControl', False)),
  }
