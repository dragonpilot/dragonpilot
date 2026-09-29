"""dp - guard the hand-synced panda_tici health packet boundary.

panda_tici is a vendored fork of an older panda. Upstream panda derives its packet
versions from a content hash of the header:

  HEALTH_PACKET_VERSION = compute_version_hash(BASEDIR/"board/health.h")   # panda

so touching the struct there automatically invalidates old firmware. The fork still uses
hand-numbered versions and a hand-written struct.Struct format, held together by nothing
but a comment in health.h ("When changing these structs, python/__init__.py needs to be
kept up to date!"). Get it wrong and Panda.health() silently misparses -- no exception,
just wrong safety state -- so these tests derive the expected layout from the C header and
make it the single source of truth.

Lives under dragonpilot/ rather than next to the code because .gitignore:103 ignores
dragonpilot/selfdrive/pandad_tici/, and because test_runner only collects
["openpilot", "dragonpilot", "opendbc_repo/opendbc/safety/tests"].
"""
import re
import struct
from pathlib import Path

from openpilot.common.test import OpenpilotTestCase

PANDA_TICI = Path(__file__).resolve().parents[3] / "panda_tici"
HEALTH_H = PANDA_TICI / "board" / "health.h"
PANDA_PY = PANDA_TICI / "python" / "__init__.py"

# C type -> struct format char. Both structs are __attribute__((packed)), so no padding.
CTYPE_FMT = {
  "uint8_t": "B", "int8_t": "b", "bool": "B",
  "uint16_t": "H", "int16_t": "h",
  "uint32_t": "I", "int32_t": "i",
  "uint64_t": "Q", "int64_t": "q",
  "float": "f", "double": "d",
}


def _c_struct_fmt(src: str, struct_re: str) -> str:
  body = re.search(struct_re, src, re.S).group(1)
  fmt = "<"
  for line in body.splitlines():
    line = line.split("//")[0].strip()
    m = re.match(r"(\w+)\s+\w+\s*;", line)
    if m:
      ctype = m.group(1)
      assert ctype in CTYPE_FMT, f"unmapped C type {ctype!r} in panda_tici/board/health.h"
      fmt += CTYPE_FMT[ctype]
  return fmt


def _py_const(src: str, name: str) -> int:
  return int(re.search(rf"^\s+{name}\s*=\s*(\d+)\s*$", src, re.M).group(1))


def _py_struct_fmt(src: str, name: str) -> str:
  return re.search(rf'{name}\s*=\s*struct\.Struct\("([^"]+)"\)', src).group(1)


HEALTH_SRC = HEALTH_H.read_text()
PANDA_SRC = PANDA_PY.read_text()


class TestPandaTiciHealth(OpenpilotTestCase):
  def test_health_packet_version_matches_c(self):
    c = int(re.search(r"#define HEALTH_PACKET_VERSION (\d+)", HEALTH_SRC).group(1))
    self.assertEqual(_py_const(PANDA_SRC, "HEALTH_PACKET_VERSION"), c,
                     "python HEALTH_PACKET_VERSION disagrees with board/health.h; bump both")

  def test_can_health_packet_version_matches_c(self):
    c = int(re.search(r"#define CAN_HEALTH_PACKET_VERSION (\d+)", HEALTH_SRC).group(1))
    self.assertEqual(_py_const(PANDA_SRC, "CAN_HEALTH_PACKET_VERSION"), c,
                     "python CAN_HEALTH_PACKET_VERSION disagrees with board/health.h; bump both")

  def test_health_struct_layout_matches_c(self):
    want = _c_struct_fmt(HEALTH_SRC, r"struct __attribute__\(\(packed\)\) health_t \{(.*?)\n\};")
    got = _py_struct_fmt(PANDA_SRC, "HEALTH_STRUCT")
    self.assertEqual(got, want, "HEALTH_STRUCT does not match health_t in board/health.h")
    self.assertEqual(struct.calcsize(got), struct.calcsize(want))

  def test_can_health_struct_layout_matches_c(self):
    want = _c_struct_fmt(HEALTH_SRC, r"typedef struct __attribute__\(\(packed\)\) \{(.*?)\n\} can_health_t;")
    got = _py_struct_fmt(PANDA_SRC, "CAN_HEALTH_STRUCT")
    self.assertEqual(got, want, "CAN_HEALTH_STRUCT does not match can_health_t in board/health.h")
    self.assertEqual(struct.calcsize(got), struct.calcsize(want))
