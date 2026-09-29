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

dp - getting chunk bytes onto disk.

Everything here touches the network or writes files. Nothing here decides what
should happen; plan.py does that.
"""
from pathlib import Path
from urllib.request import Request, urlopen

from dragonpilot.selfdrive.chestnutd.plan import digest, expected

TIMEOUT_S = 30.0
READ_SZ = 1 << 20


def write_empty(c: dict, cache: Path) -> None:
  """Create a zero-length chunk rather than fetching it.

  open_file_chunked() opens every chunk the manifest counts, so the empty trailing
  ones comma ships must exist on disk - they just cost nothing to make.
  """
  (cache / c["name"]).write_bytes(b"")


def chunk(c: dict, cache: Path) -> None:
  """Download one chunk into <name>.part, verify it, then rename.

  A partial .part is resumed with a Range request; a server that ignores Range
  simply restarts the chunk. Nothing is renamed into place until its hash matches,
  so a failed or interrupted fetch can only ever leave a .part behind.
  """
  dest, part = cache / c["name"], cache / (c["name"] + ".part")
  have = part.stat().st_size if part.is_file() else 0
  if have > c["size"]:
    part.unlink()
    have = 0

  req = Request(c["url"])
  if have:
    req.add_header("Range", f"bytes={have}-")
  with urlopen(req, timeout=TIMEOUT_S) as r:
    resuming = have > 0 and r.status == 206
    with open(part, "ab" if resuming else "wb") as f:
      while (buf := r.read(READ_SZ)):
        f.write(buf)

  got = digest(part, c)
  if got != (want := expected(c)):
    part.unlink(missing_ok=True)
    raise ValueError(f"{c['name']}: {got[:12]} != expected {want[:12]}")
  part.rename(dest)
