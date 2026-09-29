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

Dashy State Aggregation Daemon

Aggregates all cereal topics needed by dashy UI into a single dashyState message.
serverd then forwards that one message over SSE, avoiding per-topic
serialization for every connected client.

Layout: extractors.py turns messages into dicts, units.py owns display units, and
the Aggregator here decides when each extractor runs and what gets published. It is
a pure function of the SubMaster view plus the HUD toggle, so its transitions - HUD
up/down, cache clearing, rate changes - are tested without messaging (test_dashyd.py).

Publishes: dashyState (pre-serialized JSON, 15Hz with the HUD up, 1Hz otherwise)
"""

import json
import openpilot.cereal.messaging as messaging
from openpilot.common.params import Params
from openpilot.common.realtime import Ratekeeper
from openpilot.common.swaglog import cloudlog

from dragonpilot.dashy import extractors as ex
from dragonpilot.dashy import units

# Main loop rate
LOOP_RATE = 15  # Hz
IDLE_LOOP_RATE = 1  # Hz - no HUD to feed, nothing moving to keep up with
PARAMS_REFRESH_S = 2  # how often IsMetric / dp_dev_dashy are re-read

# HUD topics wait for these before the first publish: the HUD is meaningless without them.
HUD_READY_TOPICS = ('carState', 'modelV2', 'selfdriveState')


def read_hud_enabled(params) -> bool:
  """dp_dev_dashy gates the HUD, not this process. Re-read periodically so the
  toggle takes effect without a restart."""
  try:
    return params.get_bool("dp_dev_dashy")
  except Exception:
    return True


def read_car_params(params):
  """carParams from the Params store, so it is available before the topic arrives."""
  try:
    from opendbc.car.structs import car

    cp_bytes = params.get("CarParams")
    if cp_bytes:
      with car.CarParams.from_bytes(cp_bytes) as cp:
        return {'openpilotLongitudinalControl': bool(cp.openpilotLongitudinalControl)}
  except Exception:
    pass
  return {'openpilotLongitudinalControl': False}


TOPICS = {
  # Fast topics - extract every frame when updated
  'carState': {'extractor': ex.extract_car_state, 'rate': 'fast'},
  'selfdriveState': {'extractor': ex.extract_selfdrive_state, 'rate': 'fast'},
  'radarState': {'extractor': ex.extract_radar_state, 'rate': 'fast'},
  'radarTracks': {'extractor': ex.extract_live_tracks, 'rate': 'fast'},
  'modelV2': {'extractor': ex.extract_model_v2, 'rate': 'fast'},
  'longitudinalPlan': {'extractor': ex.extract_longitudinal_plan, 'rate': 'fast'},
  # Slow topics - poll at fixed intervals
  'deviceState': {'extractor': ex.extract_device_state, 'rate': LOOP_RATE // 2, 'scope': 'always'},
  'extrinsicsCalibration': {'extractor': ex.extract_live_calibration, 'rate': LOOP_RATE},
  'carParams': {'extractor': ex.extract_car_params, 'rate': LOOP_RATE * 2},
  # Valid-only topics - just track valid state
  'narrowRoadCameraState': {'rate': 'valid', 'default': False},
  # Subscribe-only topics - subscribed but extracted within other extractors
  'controlsState': {'rate': 'subscribe'},
  # Optional/dragonpilot-specific topics - comment out to disable
  'controlsStateExt': {'extractor': ex.extract_controls_state_ext, 'rate': 'fast', 'default': {'alkaActive': False}},
  # 'fast' here means event-driven, not high rate: the extractor runs only on
  # sm.updated. chestnutd publishes on change, so a whole download is ~45 messages.
  # A numeric rate would be worse on both counts - it polls the extractor on a timer
  # whether or not anything arrived, and delays progress by up to that many frames.
  'chestnutStateExt': {'extractor': ex.extract_chestnut_state_ext, 'rate': 'fast', 'default': None, 'scope': 'always'},
}

# Topics without 'scope' feed the HUD. Their publishers (card, controlsd, modeld,
# plannerd, radard, camerad) only run onroad, and the data is only of use when the HUD
# is up, so they are extracted only while it is. They must also be cleared when it goes
# down: sm.updated stays False once the publishers stop, so the cache would otherwise
# keep serving the previous drive's speed and lead distance as if they were live.
HUD_TOPICS = [t for t, cfg in TOPICS.items()
              if cfg.get('scope') != 'always' and cfg.get('rate') != 'subscribe']


def _available_topics(topics_cfg):
  """Filter TOPICS to only services this cereal schema knows about.

  Lets dragonpilot-specific topics like controlsStateExt drop out
  cleanly on a vanilla openpilot schema instead of crashing SubMaster.
  Topics that drop out keep their default cache value (see 'default'
  in the TOPICS entry), which the frontend already null-checks.
  """
  try:
    from openpilot.cereal.services import SERVICE_LIST as _services
  except ImportError:
    try:
      from openpilot.cereal.services import services as _services
    except ImportError:
      return topics_cfg

  out = {}
  for name, cfg in topics_cfg.items():
    if name in _services:
      out[name] = cfg
    else:
      cloudlog.info(f"dashyd: cereal service '{name}' not available, skipping")
  return out



def hud_topics(topics_cfg):
  """The topics that only mean something with the HUD up (see the note above TOPICS)."""
  return {t for t, cfg in topics_cfg.items() if cfg.get('scope') != 'always' and cfg.get('rate') != 'subscribe'}


class Aggregator:
  """The decision half of dashyd: which extractors run this frame, at what loop
  rate, and whether there is a frame worth publishing.

  `topics` are the subscribed topics; `defaults` (normally the full TOPICS) seeds
  the cache so a topic that dropped out of the schema still ships its default.
  """

  def __init__(self, topics, defaults=None, car_params=None):
    defaults = defaults if defaults is not None else topics
    self.cache = {t: cfg.get('default') for t, cfg in defaults.items() if cfg.get('rate') != 'subscribe'}
    if car_params is not None:
      self.cache['carParams'] = car_params

    hud = hud_topics(topics)
    fast = {t: cfg['extractor'] for t, cfg in topics.items() if cfg.get('rate') == 'fast'}
    slow = {t: (cfg['extractor'], cfg['rate']) for t, cfg in topics.items() if isinstance(cfg.get('rate'), int)}
    # Split once, so the per-frame loops do not re-test scope on every topic.
    self.fast_always = {t: e for t, e in fast.items() if t not in hud}
    self.fast_hud = {t: e for t, e in fast.items() if t in hud}
    self.slow_always = {t: v for t, v in slow.items() if t not in hud}
    self.slow_hud = {t: v for t, v in slow.items() if t in hud}
    self.valid_topics = [t for t, cfg in topics.items() if cfg.get('rate') == 'valid']
    self.hud = hud
    self.defaults = defaults

    self.frame = 0
    self.dirty = True
    self.was_active = None  # None so the first pass sets the rate for however we booted
    self.rate = IDLE_LOOP_RATE
    self.scale = IDLE_LOOP_RATE / LOOP_RATE

  def every(self, seconds) -> bool:
    """True once per `seconds` of wall time at the current loop rate. Dividers are
    written against LOOP_RATE and scaled, so a slower loop keeps the same cadence
    in seconds instead of quietly stretching everything."""
    return self.frame % max(1, round(LOOP_RATE * seconds * self.scale)) == 0

  def _set_active(self, hud_active):
    if not hud_active:
      # sm.updated stays False once the publishers stop, so without this the cache
      # keeps serving the last drive's values and the UI shows them as current.
      for topic in self.hud:
        self.cache[topic] = self.defaults[topic].get('default')
    self.rate = LOOP_RATE if hud_active else IDLE_LOOP_RATE
    self.scale = self.rate / LOOP_RATE
    self.was_active = hud_active
    self.dirty = True

  def step(self, sm, hud_enabled: bool):
    """One frame. Returns the dashyState dict to publish, or None."""
    self.frame += 1

    # The HUD is up only when there is a drive to draw AND the toggle is on. Everything
    # else dashy shows - device temps, eGPU download - is independent of both.
    hud_active = bool(sm['deviceState'].started) and hud_enabled
    if hud_active != self.was_active:
      self._set_active(hud_active)

    # Fast topics - extract when updated. HUD ones only while the HUD is up: their
    # publishers are alive onroad even with the toggle off, and nothing would read them.
    for topic, extractor in ({**self.fast_always, **self.fast_hud} if hud_active else self.fast_always).items():
      if sm.updated[topic]:
        self.cache[topic] = extractor(sm)
        self.dirty = True

    # Slow topics - extract at fixed intervals (ignore sm.updated)
    for topic, (extractor, divider) in ({**self.slow_always, **self.slow_hud} if hud_active else self.slow_always).items():
      if self.frame % max(1, round(divider * self.scale)) == 0:
        self.cache[topic] = extractor(sm)
        self.dirty = True

    # Valid-only topics - just track valid state
    for topic in (self.valid_topics if hud_active else []):
      if sm.updated[topic]:
        new_val = sm.valid[topic]
        if self.cache[topic] != new_val:
          self.cache[topic] = new_val
          self.dirty = True

    if not self.dirty:
      return None
    self.dirty = False

    if hud_active:
      if any(self.cache.get(t) is None for t in HUD_READY_TOPICS):
        return None
      ts = sm.logMonoTime['carState']
    else:
      # The HUD topics never arrive with the HUD down - gating on them would mean
      # publishing nothing at all. deviceState is live, and so is chestnutStateExt.
      ts = sm.logMonoTime['deviceState']

    return {
      'ts': ts,
      'display': {
        'isMetric': units.is_metric(),
        'speedUnit': units.get_speed_unit(),
        'distanceUnit': units.get_distance_unit(),
        # The web client learns the HUD toggle from here (deviceState.started is
        # already on the stream), so it does not have to poll /api/init for it.
        'hudEnabled': hud_enabled,
      },
      **self.cache,
    }


def main():
  cloudlog.info("dashyd: starting")
  params = Params()
  units.refresh_metric_preference(params)
  hud_enabled = read_hud_enabled(params)

  topics = _available_topics(TOPICS)
  sm = messaging.SubMaster(list(topics.keys()))
  pm = messaging.PubMaster(['dashyState'])
  agg = Aggregator(topics, defaults=TOPICS, car_params=read_car_params(params))
  rate = agg.rate
  rk = Ratekeeper(rate)

  while True:
    sm.update(0)

    # dp_dev_dashy is read here rather than gating the process, so toggling the HUD
    # takes effect live.
    if agg.every(PARAMS_REFRESH_S):
      units.refresh_metric_preference(params)
      hud_enabled = read_hud_enabled(params)
      agg.dirty = True  # re-format with the new units

    state = agg.step(sm, hud_enabled)
    if agg.rate != rate:
      rate = agg.rate
      rk = Ratekeeper(rate)

    if state is not None:
      msg = messaging.new_message('dashyState')
      msg.dashyState.json = json.dumps(state).encode()
      pm.send('dashyState', msg)

    rk.keep_time()


if __name__ == "__main__":
  main()
