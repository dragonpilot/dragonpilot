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

"""Telemetry publisher: the source of the SSE stream.

The stream is one-way (server -> browser), so it's SSE, not a WebSocket. This
one thread polls the dashyState SubMaster and stores the latest frame in shared
app state; each SSE connection (its own request thread, see http.py) streams
that buffer to its client. Both fields are written under stream_cond, and the
readers wait on it, so nobody polls and a reader never sees a torn frame."""

import time

from openpilot.cereal import messaging

from .config import logger


def _publisher_loop(app_state, stop_event):
  # ZMQ sockets are thread-affined: build + poll the SubMaster on this thread.
  try:
    sm = messaging.SubMaster(['dashyState'])
  except Exception as e:
    logger.warning(f"Publisher disabled (SubMaster init failed): {e}")
    return

  logger.info("dashyState publisher loop started")

  while not stop_event.is_set():
    try:
      # Block on the socket rather than poll: dashyd publishes at 1Hz offroad, and
      # a 100Hz poll loop is measurable on a comma three. 100ms bounds the wait so
      # stop_event is still honoured.
      sm.update(100)
      if sm.updated['dashyState']:
        json_data = sm['dashyState'].json
        with app_state['stream_cond']:
          app_state['stream_latest'] = json_data.encode() if isinstance(json_data, str) else json_data
          app_state['stream_seq'] += 1
          app_state['stream_cond'].notify_all()
    except Exception as e:
      # Don't let a transient error tear down the loop silently.
      logger.exception(f"Publisher loop error: {e}")
      time.sleep(0.1)
