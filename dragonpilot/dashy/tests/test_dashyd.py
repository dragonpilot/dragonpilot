# Copyright (c) 2026, Rick Lan
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, and/or sublicense,
# for non-commercial purposes only, subject to the following conditions:
#
# - The above copyright notice and this permission notice shall be included in
#   all copies or substantial portions of the Software.
# - Commercial use (e.g. use in a product, service, or activity intended to
#   generate revenue) is prohibited without explicit written permission from
#   the copyright holder.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED,
# INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A
# PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT
# HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION
# OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE
# SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

"""dashyd: schema drift + the Aggregator's transitions (HUD up/down, cache clearing,
rate changes, publish gating), driven with a stub SubMaster and no messaging."""

from openpilot.common.test import OpenpilotTestCase
from dragonpilot.dashy import dashyd, units

# dragonpilot-specific services owned by other min-feat branches. _available_topics()
# drops these when their branch isn't composed in; see dashyd's docstring.
DP_OPTIONAL_TOPICS = {"controlsStateExt", "chestnutStateExt"}


class _Msg:
  def __init__(self, **kw):
    self.__dict__.update(kw)


class StubSM:
  """The slice of SubMaster the Aggregator reads."""

  def __init__(self, topics):
    self.updated = dict.fromkeys(topics, False)
    self.valid = dict.fromkeys(topics, False)
    self.logMonoTime = dict.fromkeys(topics, 0)
    self.msgs = {t: _Msg() for t in topics}
    self.msgs['deviceState'] = _Msg(started=False)

  def __getitem__(self, topic):
    return self.msgs[topic]

  def frame(self, started, updated=(), ts=1):
    self.msgs['deviceState'].started = started
    for t in self.updated:
      self.updated[t] = t in updated
      self.logMonoTime[t] = ts
    return self


# A miniature TOPICS: one of each kind, with extractors that record their calls.
CALLS = []


def _ex(name):
  def f(sm):
    CALLS.append(name)
    return {'topic': name}
  return f


TOPICS = {
  'carState': {'extractor': _ex('carState'), 'rate': 'fast'},
  'modelV2': {'extractor': _ex('modelV2'), 'rate': 'fast'},
  'selfdriveState': {'extractor': _ex('selfdriveState'), 'rate': 'fast'},
  'deviceState': {'extractor': _ex('deviceState'), 'rate': dashyd.LOOP_RATE // 2, 'scope': 'always'},
  'carParams': {'extractor': _ex('carParams'), 'rate': dashyd.LOOP_RATE * 2},
  'narrowRoadCameraState': {'rate': 'valid', 'default': False},
  'controlsState': {'rate': 'subscribe'},
  'chestnutStateExt': {'extractor': _ex('chestnutStateExt'), 'rate': 'fast', 'default': None, 'scope': 'always'},
}
HUD = ('carState', 'modelV2', 'selfdriveState')


def _agg():
  CALLS.clear()
  return dashyd.Aggregator(TOPICS), StubSM(TOPICS)


class TestDashyd(OpenpilotTestCase):
  def test_topics_are_real_cereal_services(self):
    from openpilot.cereal.services import SERVICE_LIST
    unknown = (set(dashyd.TOPICS) - DP_OPTIONAL_TOPICS) - set(SERVICE_LIST)
    assert not unknown, f"dashyd.TOPICS has unknown cereal service(s): {sorted(unknown)}"

  def test_hud_topics_exclude_always_and_subscribe(self):
    assert dashyd.hud_topics(TOPICS) == {'carState', 'modelV2', 'selfdriveState', 'carParams', 'narrowRoadCameraState'}

  def test_offroad_publishes_at_idle_rate_without_hud_topics(self):
    agg, sm = _agg()
    state = agg.step(sm.frame(started=False), hud_enabled=True)
    assert agg.rate == dashyd.IDLE_LOOP_RATE
    assert state is not None, "offroad must still publish: deviceState and chestnut are live"
    assert state['deviceState'] == {'topic': 'deviceState'}
    assert state['carState'] is None
    assert 'carState' not in CALLS, "HUD extractors must not run with the HUD down"

  def test_hud_up_waits_for_the_ready_topics(self):
    agg, sm = _agg()
    agg.step(sm.frame(started=False), hud_enabled=True)
    assert agg.step(sm.frame(started=True, updated=('carState',)), True) is None
    assert agg.rate == dashyd.LOOP_RATE
    state = agg.step(sm.frame(started=True, updated=HUD, ts=77), True)
    assert state is not None and state['ts'] == 77
    assert all(state[t] == {'topic': t} for t in HUD)

  def test_hud_down_clears_the_last_drive(self):
    agg, sm = _agg()
    sm.valid['narrowRoadCameraState'] = True
    agg.step(sm.frame(started=True, updated=HUD + ('narrowRoadCameraState',)), True)
    assert agg.cache['carState'] is not None and agg.cache['narrowRoadCameraState'] is True
    state = agg.step(sm.frame(started=False), True)
    assert state is not None
    assert all(state[t] is None for t in HUD), "the UI would otherwise show the previous drive's speed as live"
    assert state['narrowRoadCameraState'] is False, "valid-only topics reset to their default too"
    assert agg.rate == dashyd.IDLE_LOOP_RATE

  def test_toggle_off_onroad_behaves_like_offroad(self):
    agg, sm = _agg()
    agg.step(sm.frame(started=True, updated=HUD), hud_enabled=True)
    state = agg.step(sm.frame(started=True, updated=HUD), hud_enabled=False)
    assert agg.rate == dashyd.IDLE_LOOP_RATE
    assert state['carState'] is None and state['display']['hudEnabled'] is False

  def test_nothing_new_means_nothing_published(self):
    agg, sm = _agg()
    agg.step(sm.frame(started=True, updated=HUD), True)
    # frame 2: no topic updated and no slow divider due -> None
    assert agg.step(sm.frame(started=True), True) is None

  def test_slow_cadence_holds_in_seconds_across_rates(self):
    agg, sm = _agg()
    # idle: deviceState divider 7 frames @15Hz ~ 0.5s -> every frame at 1Hz
    for _ in range(3):
      agg.step(sm.frame(started=False), True)
    assert CALLS.count('deviceState') == 3
    assert agg.every(2) is False and agg.every(3) is True  # frame 3 at 1Hz
    CALLS.clear()
    for _ in range(dashyd.LOOP_RATE):  # one second onroad
      agg.step(sm.frame(started=True, updated=HUD), True)
    assert CALLS.count('deviceState') == 2

  def test_display_block_follows_units(self):
    agg, sm = _agg()
    units.set_metric(False)
    try:
      state = agg.step(sm.frame(started=False), True)
      assert state['display'] == {'isMetric': False, 'speedUnit': 'mph', 'distanceUnit': 'mi', 'hudEnabled': True}
    finally:
      units.set_metric(True)

  def test_dropped_topic_keeps_its_default(self):
    topics = {t: c for t, c in TOPICS.items() if t != 'chestnutStateExt'}
    agg = dashyd.Aggregator(topics, defaults=TOPICS)
    state = agg.step(StubSM(topics).frame(started=False), True)
    assert 'chestnutStateExt' in state and state['chestnutStateExt'] is None
