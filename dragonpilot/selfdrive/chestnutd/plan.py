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

dp - what the chestnut cache needs, decided without touching the network.

Reads the metafile and the cache directory and answers questions; it never
downloads, never writes and never mutates. That is the whole point of the split:
the hard part - which chunks count as present, what is superseded, whether there
is room - is testable with a temp directory and no server.
"""
import hashlib
from pathlib import Path

from openpilot.system.loggerd.deleter import MIN_BYTES

READ_SZ = 1 << 20


def expected(c: dict) -> str:
  """The hash the metafile keys this chunk by."""
  return c.get("git_sha") or c["sha256"]


def digest(path: Path, c: dict) -> str:
  """Hash a cached chunk the same way the metafile keyed it.

  Chunks that came from a GitHub commit are keyed by their git blob sha - which is
  just sha1(b"blob <size>\\0" + content). GitHub's contents API returns that for
  free, so the metafile can be built without downloading the model at all. Chunks
  we compiled ourselves have no git object, so those fall back to sha256.
  """
  h = hashlib.sha1(b"blob %d\0" % c["size"]) if "git_sha" in c else hashlib.sha256()
  with open(path, "rb") as f:
    while (buf := f.read(READ_SZ)):
      h.update(buf)
  return h.hexdigest()


def stale(cache: Path, chunks: list[dict]) -> list[dict]:
  """Chunks whose cached copy does not match the metafile.

  Size is checked first because it is free; a zero-length chunk (comma's big model
  ships several) is complete as soon as it exists, so it is never hashed.
  """
  out = []
  for c in chunks:
    f = cache / c["name"]
    try:
      if f.stat().st_size != c["size"]:
        out.append(c)
      elif c["size"] and digest(f, c) != expected(c):
        out.append(c)
    except OSError:
      out.append(c)
  return out


def superseded(cache: Path, chunks: list[dict], keep: set[str]) -> list[Path]:
  """Files in the cache that this metafile does not ask for.

  Chunks from a model we no longer describe only waste space. A `.part` whose
  finished name is still wanted is kept, so an interrupted download can resume.
  """
  wanted = {c["name"] for c in chunks}
  return [f for f in cache.iterdir()
          if f.name not in keep
          and f.name not in wanted
          and f.name.removesuffix(".part") not in wanted]


def may_reconcile(onroad: bool, manifest_present: bool) -> bool:
  """Whether this pass may touch the cache at all.

  Reconciling starts by removing the manifest and superseded chunks. Onroad, a cache
  that has a manifest may be the one modeld is reading right now, so an update to it
  waits until parked. A cache with no manifest is invisible to modeld - that is the
  missing-model case, and it downloads whenever.
  """
  return not (onroad and manifest_present)


def short_by(cache: Path, need: list[dict], free: int) -> int:
  """Bytes we would be short after fetching `need`, keeping the deleter's floor.

  Zero means there is room. The floor is what stops a model download quietly
  eating drive footage.
  """
  want = sum(c["size"] for c in need)
  return max(0, MIN_BYTES + want - free)


def incomplete(cache: Path, chunks: list[dict]) -> list[str]:
  """Names still missing or the wrong size after a fetch pass.

  Cheap on purpose: every chunk that was fetched has already been verified by
  hash, so this only has to catch what never arrived.
  """
  return [c["name"] for c in chunks
          if not (cache / c["name"]).is_file()
          or (cache / c["name"]).stat().st_size != c["size"]]
