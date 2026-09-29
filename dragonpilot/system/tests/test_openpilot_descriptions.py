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

dp - the inlined openpilot description strings must match upstream.

dragonpilot/settings/openpilot.*.py inline upstream's DESCRIPTIONS rather than
importing them, because importing the layout modules constructs gui_app and blocks
a headless serverd. The cost of that is drift, and drift in these strings is
invisible: the panel simply shows outdated copy.

So compare them here. Our settings modules are imported directly - they are pure
by construction, which is the property the inlining bought. Upstream's are read
with AST instead, so this test never initializes the native UI either.
"""
import ast
import importlib.util
import unittest
from pathlib import Path

from openpilot.common.basedir import BASEDIR

PAIRS = [
  ("dragonpilot/settings/openpilot.toggles.py", "_TOGGLES_DESC",
   "openpilot/selfdrive/ui/layouts/settings/toggles.py"),
  ("dragonpilot/settings/openpilot.developer.py", "_DEV_DESC",
   "openpilot/selfdrive/ui/layouts/settings/developer.py"),
]


def load_ours(rel, name):
  spec = importlib.util.spec_from_file_location("dp_settings_probe", Path(BASEDIR) / rel)
  mod = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(mod)
  return getattr(mod, name)


def _text(node):
  """Evaluate a description value: a literal, "a" + "b", or tr_noop(...) around either."""
  if isinstance(node, ast.Call) and getattr(node.func, "id", None) in ("tr_noop", "tr"):
    return _text(node.args[0])
  if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
    left, right = _text(node.left), _text(node.right)
    return None if left is None or right is None else left + right
  if isinstance(node, ast.Constant) and isinstance(node.value, str):
    return node.value
  return None


def upstream_descriptions(rel):
  """Pull DESCRIPTIONS out of upstream by AST - importing it constructs gui_app."""
  tree = ast.parse((Path(BASEDIR) / rel).read_text())
  for node in tree.body:
    if isinstance(node, ast.Assign) and any(
        isinstance(t, ast.Name) and t.id == "DESCRIPTIONS" for t in node.targets):
      out = {}
      for k, v in zip(node.value.keys, node.value.values, strict=False):
        text = _text(v)
        if text is not None:
          out[ast.literal_eval(k)] = text
      return out
  return {}


class TestOpenpilotDescriptions(unittest.TestCase):
  def test_inlined_strings_match_upstream(self):
    for rel, attr, up_rel in PAIRS:
      with self.subTest(file=rel):
        ours = load_ours(rel, attr)
        theirs = upstream_descriptions(up_rel)
        self.assertTrue(theirs, f"no literal DESCRIPTIONS found in {up_rel}")
        for key, text in ours.items():
          if key not in theirs:
            continue    # upstream dropped it; the mirror test covers stale keys
          msg = "\n".join([
            f"{rel}: {key} has drifted from {up_rel}.",
            f"  ours:     {text}",
            f"  upstream: {theirs[key]}",
          ])
          self.assertEqual(text, theirs[key], msg)

  def test_our_settings_modules_import_without_the_native_ui(self):
    """The whole point of inlining: these must be importable headless."""
    import sys
    before = set(sys.modules)
    for rel, attr, _ in PAIRS:
      load_ours(rel, attr)
    pulled_in = {m for m in set(sys.modules) - before if "ui.layouts" in m}
    self.assertEqual(pulled_in, set(),
                     f"settings schema pulled in native UI modules: {sorted(pulled_in)}")


if __name__ == "__main__":
  unittest.main()
