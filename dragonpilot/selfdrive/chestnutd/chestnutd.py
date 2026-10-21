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

dp - keep the chestnut big model cached, outside BASEDIR.

The compiled big model is ~1.7 GB, so dragonpilot ships a metafile describing the chunks
(dragonpilot/tools/chestnut_model_meta.py) instead of the bytes themselves. This daemon
reconciles the on-device cache against that metafile: it keeps chunks whose hash already
matches, fetches the rest - resuming partial ones - and writes the chunkmanifest last.

What decides is in plan.py, what fetches is in fetch.py; this file is the daemon that
orders them and reports. Two invariants live here, because both are orderings and both
are easy to break later:

  * usbgpu_compiled() tests ONLY the manifest, so the manifest is removed before anything
    is touched and written back only once every chunk verifies. The model is therefore
    either absent or complete, never half-loaded.
  * the cache cannot live under BASEDIR. updated.py finalises an update with
    `git clean -xdff`, which deletes ignored files too, so an in-tree cache would be wiped
    and re-downloaded on every update.

Never over a metered connection. A missing model downloads onroad too, at the lowest CPU
priority; modeld only loads it when it next starts. Onroad, a cache modeld may already be
reading is left alone (plan.may_reconcile). There is deliberately no offroad alert for a
download: the standard model keeps driving fine meanwhile, so a missing model is not a fault.
"""
import hashlib
import json
import os
import shutil
import time
from pathlib import Path

import openpilot.cereal.messaging as messaging
from openpilot.common.basedir import BASEDIR
from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.modeld.helpers import CHESTNUT_CACHE_DIR, usbgpu_present

from dragonpilot.selfdrive.chestnutd import fetch, plan

METAFILE = Path(BASEDIR) / "dragonpilot/selfdrive/modeld/big_model.json"
STATE_FILE = ".dp_reconciled"  # metafile digest we last satisfied, so we re-hash 1.7 GB only when it changes
ENABLE_PARAM = "dp_dev_chestnut_model_dl"
STATUS_PARAM = "dp_dev_chestnut_model_status"

POLL_S = 60.0


class Reporter:
  """Live state on chestnutStateExt, last-known text in a param.

  Both, deliberately. The message is what dashy streams; the param is the value that
  survives chestnutd not running, which is what the settings row reads - a panel widget
  cannot hold a SubMaster.

  Published only on change: a whole download is ~45 messages, not one per loop.
  """
  def __init__(self, params: Params):
    self.params = params
    self.pm = messaging.PubMaster(['chestnutStateExt'])
    self._last: tuple | None = None

  def __call__(self, state: str, text: str = "", done: int = 0, total: int = 0,
               bytes_done: int = 0, bytes_total: int = 0) -> None:
    key = (state, text, done, total, bytes_done, bytes_total)
    if key == self._last:
      return
    self._last = key

    self.params.put(STATUS_PARAM, text)
    msg = messaging.new_message('chestnutStateExt')
    ext = msg.chestnutStateExt
    ext.state = state
    ext.chunksDone = done
    ext.chunksTotal = total
    ext.bytesDone = bytes_done
    ext.bytesTotal = bytes_total
    ext.detail = text
    self.pm.send('chestnutStateExt', msg)


def step(params: Params, report: Reporter) -> None:
  if not params.get_bool(ENABLE_PARAM) or not METAFILE.is_file() or not usbgpu_present():
    report("idle")
    return

  raw = METAFILE.read_bytes()
  meta = json.loads(raw)
  digest = hashlib.sha256(raw).hexdigest()
  chunks, n, total_b = meta["chunks"], len(meta["chunks"]), meta["total_size"]

  cache = CHESTNUT_CACHE_DIR
  manifest = cache / meta["manifest"]
  state = cache / STATE_FILE

  def ready() -> None:
    report("ready", f"ready ({total_b >> 20} MB)", n, n, total_b, total_b)

  if manifest.is_file() and state.is_file() and state.read_text().strip() == digest:
    ready()
    return

  if not plan.may_reconcile(params.get_bool("IsOnroad"), manifest.is_file()):
    report("blocked", "model update waits until parked")
    return

  cache.mkdir(parents=True, exist_ok=True)
  manifest.unlink(missing_ok=True)   # absent or complete, never half-loaded
  state.unlink(missing_ok=True)

  for f in plan.superseded(cache, chunks, keep={STATE_FILE}):
    f.unlink()

  report("checking", "verifying the cached model")
  stale = plan.stale(cache, chunks)
  if stale:
    if params.get_bool("NetworkMetered"):
      report("blocked", "waiting for an unmetered connection")
      return

    short = plan.short_by(cache, stale, shutil.disk_usage(cache).free)
    if short:
      report("blocked", f"not enough space, {short >> 20} MB short")
      cloudlog.error(f"chestnutd: {short >> 20} MB short of the space floor")
      return

    done_b = total_b - sum(c["size"] for c in stale)
    for i, c in enumerate(stale, 1):
      report("downloading", f"downloading {done_b >> 20} MB of {total_b >> 20} MB",
             n - len(stale) + i - 1, n, done_b, total_b)
      fetch.write_empty(c, cache) if c["size"] == 0 else fetch.chunk(c, cache)
      done_b += c["size"]

  if bad := plan.incomplete(cache, chunks):
    report("failed", f"{len(bad)} chunk(s) incomplete, retrying")
    return

  manifest.write_text(str(n))        # written last, once everything verifies
  state.write_text(digest)
  ready()
  cloudlog.event("chestnutd: big model ready", chunks=n, size=total_b)


def main() -> None:
  os.nice(19)  # runs onroad: hashing 1.7 GB must not compete with modeld
  params = Params()
  report = Reporter(params)
  while True:
    try:
      step(params, report)
    except Exception:
      cloudlog.exception("chestnutd")
    time.sleep(POLL_S)


if __name__ == "__main__":
  main()
