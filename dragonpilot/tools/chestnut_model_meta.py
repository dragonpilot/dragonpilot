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

dp - build the chestnut big-model metafile.

The compiled big model is ~1.7 GB. dragonpilot ships only this metafile (a few KB); the
device reconciles its cache against it and downloads whatever does not match. Nothing
large is ever committed to the repo.

Two sources, same output:

  --branch <name>  resolve a release branch tip to a SHA, then use it
  --commit <sha>   discover the chunks at a pinned commit, served from our own
                   fork (comma force-pushes its release branches, so pin a SHA, never a
                   branch name, and keep it alive with a refs/pin/* ref -- see README)
  --dir <path>     hash chunks we compiled ourselves, and serve them from --base-url

The metafile is the cache key: the device compares each chunk's hash, so a release that
does not change the model costs no download, and one that does re-fetches only what
differs. There is deliberately no version field to match on -- the bytes decide.

Chunks pulled from a GitHub commit are keyed by their git blob sha, which the contents API
returns for free, so building the metafile needs no download at all. --sha256 additionally
records a sha256, at the cost of streaming the whole model.
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from urllib.request import Request, urlopen

CHUNK_RE = re.compile(r"^big_driving_tinygrad\.pkl\.chunk(\d+)of(\d+)$")
MANIFEST = "big_driving_tinygrad.pkl.chunkmanifest"
MODELS_PATH = "openpilot/selfdrive/modeld/models"
API = "https://api.github.com/repos/{repo}/contents/{path}?ref={ref}"
COMMIT_API = "https://api.github.com/repos/{repo}/commits/{ref}"
TREE_API = "https://api.github.com/repos/{repo}/git/trees/{ref}"
READ_SZ = 1 << 20
RETRIES = 4
TIMEOUT_S = 60
EMPTY_SHA = hashlib.sha256(b"").hexdigest()

# Default to our own fork, not commaai/openpilot. Both resolve the same SHA and serve
# byte-identical blobs out of the shared fork-network object pool, but comma force-pushes
# its release branches, which would eventually make their copy unreachable and GC-able.
# A refs/pin/* ref in our fork keeps it alive; see the README for how to add one.
DEFAULT_REPO = "dragonpilot/dragonpilot"
UPSTREAM_REPO = "commaai/openpilot"


def validate_set(names):
  """Every chunk must agree on the total and the set must be complete.

  A leftover chunk from an earlier build (different count in the name) would otherwise
  be hashed into the metafile, and the device would faithfully download a mixed set.
  """
  totals = {CHUNK_RE.match(n).group(2) for n in names}
  if len(totals) != 1:
    sys.exit(f"chunks disagree on count: {sorted(totals)}")
  expected = int(totals.pop())
  if len(names) != expected:
    sys.exit(f"found {len(names)} chunks but names say {expected}")
  seen = {int(CHUNK_RE.match(n).group(1)) for n in names}
  if seen != set(range(1, expected + 1)):
    sys.exit(f"chunk numbering has gaps: missing {sorted(set(range(1, expected + 1)) - seen)}")


def sha256_stream(fobj, sink=None):
  h = hashlib.sha256()
  total = 0
  while (buf := fobj.read(READ_SZ)):
    h.update(buf)
    total += len(buf)
    if sink is not None:
      sink.write(buf)
  return h.hexdigest(), total


def list_chunks(repo, ref):
  """One API call: names, sizes and git blob shas, without fetching any content."""
  with urlopen(API.format(repo=repo, path=MODELS_PATH, ref=ref)) as r:
    entries = json.load(r)

  chunks = sorted((e for e in entries if CHUNK_RE.match(e["name"])), key=lambda e: e["name"])
  if not chunks:
    sys.exit(f"no big_driving_tinygrad.pkl.chunk* at {repo}@{ref[:10]}")

  validate_set([c["name"] for c in chunks])
  return chunks


def resolve(repo, branch):
  """Branch tip -> immutable SHA. The metafile only ever records the SHA."""
  req = Request(COMMIT_API.format(repo=repo, ref=branch), headers={"Accept": "application/vnd.github.sha"})
  with urlopen(req) as r:
    return r.read().decode().strip()


def check_tinygrad(repo, commit):
  """Refuse a release built against a different tinygrad.

  The pkl bakes in Ops enum VALUES - Ops is an IntEnum, so it pickles by value, not by
  name. A release whose tinygrad has a different Ops ordering therefore loads with no
  error at all and computes with every operation shifted by one. It is silent, not a
  crash, and the values in practice (2-73) sit inside every recent enum, so nothing even
  raises ValueError.

  comma vendors tinygrad in the same commit as the pkl, so comparing the tree sha is one
  API call and settles it outright. release-chestnut-staging failed this; release-chestnut
  passes.
  """
  local = subprocess.run(["git", "rev-parse", "HEAD:tinygrad_repo"],
                         capture_output=True, text=True)
  if local.returncode != 0:
    print("warning: cannot read local tinygrad_repo tree, skipping the compatibility check")
    return
  ours = local.stdout.strip()
  with urlopen(TREE_API.format(repo=repo, ref=commit)) as r:
    tree = json.load(r)["tree"]
  theirs = next((e["sha"] for e in tree if e["path"] == "tinygrad_repo"), None)
  if theirs is None:
    sys.exit(f"{repo}@{commit[:10]} has no tinygrad_repo; refusing to trust its pkl")
  if theirs != ours:
    sys.exit("\n".join([
      "tinygrad mismatch - refusing.",
      f"  ours:   {ours}",
      f"  theirs: {theirs}  ({repo}@{commit[:10]})",
      "  Their pkl would load WITHOUT error and compute with every op shifted.",
      "  Pick a release whose tinygrad tree matches, or pass --skip-tinygrad-check.",
    ]))
  print(f"tinygrad matches ({ours[:12]})")


def pin(repo, commit):
  """A refs/pin/* ref keeps the commit reachable after comma force-pushes the branch.

  Not a tag: clone and fetch only follow refs/heads/* and refs/tags/*, so a tag would add
  the whole ~1.7 GB to every clone of the repo. Fork networks share one object pool, so
  this transfers nothing.
  """
  ref = f"refs/pin/chestnut-{commit[:8]}"
  cmd = ["gh", "api", "-X", "POST", f"repos/{repo}/git/refs", "-f", f"ref={ref}", "-f", f"sha={commit}"]
  try:
    subprocess.run(cmd, check=True, capture_output=True)
    print(f"pinned {ref} in {repo}")
  except FileNotFoundError:
    print(f"gh not installed; pin it yourself:\n  {' '.join(cmd)}")
  except subprocess.CalledProcessError as e:
    err = e.stderr.decode()
    print(f"{ref} already pinned" if "already exists" in err else f"could not pin: {err.strip()[:200]}")


def load_existing(path):
  try:
    with open(path) as f:
      return json.load(f)
  except (OSError, ValueError):
    return None


def reuse(old, chunks):
  """Carry sha256 over when every git blob is unchanged.

  comma cuts a release whenever anything in the tree moves, so most new chestnut commits
  carry the same model. The contents API hands us the git blob sha for free, so that case
  costs one API call and no download at all -- only the URLs change.
  """
  if not old:
    return None
  prev = {c["name"]: c for c in old.get("chunks", [])}
  if set(prev) != {e["name"] for e in chunks}:
    return None
  out = []
  for e in chunks:
    p = prev[e["name"]]
    if p.get("git_sha") != e["sha"] or p.get("size") != e["size"]:
      return None
    out.append({**p, "url": e["download_url"]})
  return out


def fetch_hash(e):
  """Hash one chunk from the network, retrying truncated reads.

  1.65 GB of sequential fetches will hit a short read sooner or later, and without a retry
  a single blip throws away the whole run. The length check is what catches it: a truncated
  body still hashes happily, it just hashes the wrong bytes.
  """
  err = None
  for attempt in range(1, RETRIES + 1):
    try:
      with urlopen(e["download_url"], timeout=TIMEOUT_S) as r:
        digest, size = sha256_stream(r)
      if size == e["size"]:
        return digest
      err = f"got {size} bytes, API said {e['size']}"
    except Exception as exc:
      err = f"{type(exc).__name__}: {exc}"
    if attempt < RETRIES:
      print(f"        retry {attempt}/{RETRIES - 1}: {err}", flush=True)
      time.sleep(2 * attempt)
  sys.exit(f"{e['name']}: {err} (after {RETRIES} attempts)")


def from_listing(chunks):
  """No download at all.

  A git blob sha IS a content hash - sha1(b"blob %d\\0" % size + content) - and the
  contents API hands it to us for free alongside the name and size. The device can compute
  the same value over what it downloads, so there is nothing to verify by fetching 1.65 GB
  here first.
  """
  return [{"name": e["name"], "size": e["size"], "git_sha": e["sha"], "url": e["download_url"]}
          for e in chunks]


def from_commit(chunks):
  """Stream each chunk to also record a sha256. Only needed with --sha256."""
  out = []
  for i, e in enumerate(chunks, 1):
    # comma's big model ships several empty trailing chunks; the device still has to
    # create them (open_file_chunked opens every chunk the manifest counts) but there is
    # nothing to download or hash.
    if e["size"] == 0:
      print(f"  [{i}/{len(chunks)}] {e['name']} (empty)", flush=True)
      out.append({"name": e["name"], "size": 0, "sha256": EMPTY_SHA,
                  "git_sha": e["sha"], "url": e["download_url"]})
      continue
    print(f"  [{i}/{len(chunks)}] {e['name']} ({e['size'] / 1048576:.0f} MB)", flush=True)
    out.append({"name": e["name"], "size": e["size"], "sha256": fetch_hash(e),
                "git_sha": e["sha"], "url": e["download_url"]})
  return out


def from_dir(path, base_url):
  names = sorted(n for n in os.listdir(path) if CHUNK_RE.match(n))
  if not names:
    sys.exit(f"no big_driving_tinygrad.pkl.chunk* in {path}")
  validate_set(names)
  out = []
  for i, n in enumerate(names, 1):
    with open(os.path.join(path, n), "rb") as f:
      digest, size = sha256_stream(f)
    print(f"  [{i}/{len(names)}] {n} ({size / 1048576:.0f} MB)", flush=True)
    out.append({"name": n, "size": size, "sha256": digest,
                "url": f"{base_url.rstrip('/')}/{n}"})
  return out


def main():
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  src = p.add_mutually_exclusive_group(required=True)
  src.add_argument("--commit", help="commit SHA to pull the chunks from")
  src.add_argument("--branch", help="resolve this branch's tip in --upstream, then use it (e.g. release-chestnut)")
  src.add_argument("--dir", help="directory of locally compiled chunks")
  p.add_argument("--repo", default=DEFAULT_REPO,
                 help=f"repo whose raw URLs the device fetches, and where --pin writes (default {DEFAULT_REPO})")
  p.add_argument("--upstream", default=UPSTREAM_REPO,
                 help=f"repo to resolve --branch against (default {UPSTREAM_REPO})")
  p.add_argument("--base-url", help="URL prefix the device fetches from (required with --dir)")
  p.add_argument("-o", "--output", default="dragonpilot/selfdrive/modeld/big_model.json")
  p.add_argument("--if-changed", action="store_true",
                 help="do nothing when the metafile is already current (safe to run from a build)")
  p.add_argument("--sha256", action="store_true",
                 help="also record a sha256 per chunk; costs a full download of the model")
  p.add_argument("--skip-tinygrad-check", action="store_true",
                 help="do not verify the release was built against our tinygrad (dangerous)")
  p.add_argument("--pin", action="store_true",
                 help="also create refs/pin/chestnut-<short> so the commit survives a force-push")
  args = p.parse_args()

  if args.dir and not args.base_url:
    p.error("--dir requires --base-url")

  old = load_existing(args.output) if args.if_changed else None

  if args.branch:
    args.commit = resolve(args.upstream, args.branch)
    print(f"{args.upstream}@{args.branch} -> {args.commit}")

  if args.commit:
    if not re.fullmatch(r"[0-9a-f]{7,40}", args.commit):
      p.error("--commit must be a SHA, not a branch: release branches are force-pushed")
    source = {"repo": args.repo, "commit": args.commit}
    if old and old.get("source") == source:
      print(f"{args.output} already describes {args.repo}@{args.commit[:10]}, nothing to do")
      if args.pin:
        pin(args.repo, args.commit)
      return
    if not args.skip_tinygrad_check:
      check_tinygrad(args.repo, args.commit)
    entries = list_chunks(args.repo, args.commit)
    if (chunks := reuse(old, entries)) is not None:
      print(f"model unchanged since {old['source']['commit'][:10]}, re-pointing URLs")
    elif args.sha256:
      chunks = from_commit(entries)
    else:
      chunks = from_listing(entries)
      print(f"{len(chunks)} chunks, verified by git blob sha (no download)")
  else:
    chunks = from_dir(args.dir, args.base_url)
    source = {"dir": os.path.abspath(args.dir)}
    if old and old.get("chunks") == chunks:
      print(f"{args.output} is already current, leaving it alone")
      return

  meta = {
    "model": "big_driving_tinygrad.pkl",
    "manifest": MANIFEST,
    "chunks": chunks,
    "total_size": sum(c["size"] for c in chunks),
    "source": source,
  }
  os.makedirs(os.path.dirname(args.output) or ".", exist_ok=True)
  with open(args.output, "w") as f:
    json.dump(meta, f, indent=2)
    f.write("\n")
  print(f"\nwrote {args.output}: {len(chunks)} chunks, {meta['total_size'] / 1048576:.0f} MB")
  if args.pin and args.commit:
    pin(args.repo, args.commit)


if __name__ == "__main__":
  main()
