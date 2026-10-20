# Ported from ARS510 radar for openpilot, https://github.com/ds-sebastian/ars510-radar
# (upstream/ars510_acc_target.py and upstream/toyota_tss2_ars510.dbc), by Seb (@ds-sebastian),
# adapted for dragonpilot. The original licence applies to this file and toyota_ars510.dbc:
#
# MIT License
#
# Copyright (c) 2026 ARS510 radar contributors
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.
"""dp - Continental ARS510, the front radar of the radar-ACC Toyotas (RAV4 2022-25, C-HR 2021-22, Yaris).

Upstream treats these cars as radarless: the radar's object list is a segmented ISO-TP record, not the fixed
per-track layout of toyota_tss2_adas. But on the private radar-camera link (bus 1) the radar also sends the one
target its own ACC follows, already tracked and filtered, as plain 50 Hz frames. That target is published as the
only radar point; every other car still comes from the camera through radard.

Decoding by Seb (@ds-sebastian) in ars510-radar, proposed upstream as commaai/opendbc#3860. Drop this branch once that
merges. Read-only on bus 1: nothing is sent, and openpilot's alpha-long radar disable (UDS 0x28 to 0x750) silences
only the radar's car-bus output, so the target keeps arriving with openpilot longitudinal too.
"""
from opendbc.can import CANParser
from opendbc.car.structs import RadarData

RADAR_BUS = 1
ACC_TARGET_2 = 0x237
# The radar reports every 60 ms (6 updates at card's 100 Hz). Longer silence means it is still booting (its frames
# start up to ~1.7 s after first CAN, later than fingerprinting ends, so detection is not attempted) or bus 1 does
# not carry it: report as upstream's radarless interface does, so radarState stays valid and leads come from vision.
SILENT_UPDATES = 10

# ACC_TARGET_2's CHECK_BYTE is a CRC-8 over the frame's signals, linear in the payload bits: one column per bit (byte 1
# bit 7 first) and a constant 0xFE. When LAT_DIST has wrapped, the remainder is the hidden 13th bit's column 0x14.
LAT_CHECK = bytes.fromhex("0f89ca6599c261be5fa1de6fb9d269ba5d0a058c46239fc1ee77b5d46a35944a259c4e279dc06030180c06038f272c2eefef9898771d3a74")
LAT_WRAP_M = 40.96

TARGET_PRESENT = 5  # ACC_TARGET_1.STATE: 1 = idle, with every field zero


def lat_dist_wrapped(dat: bytes) -> bool:
  """LAT_DIST holds the low 12 bits of a 13-bit value, so a target more than 20.95 m to the left (turns, junctions)
  reads 40.96 m too far right. CANParser gives signals, not the payload, so the check byte is read from the raw frame."""
  crc = 0xFE ^ dat[0]
  for i, column in enumerate(LAT_CHECK):
    crc ^= column if dat[1 + i // 8] >> (7 - i % 8) & 1 else 0
  return crc == 0x14


class Ars510:
  def __init__(self):
    self.rcp = CANParser("toyota_ars510", [("ACC_TARGET_1", 50), ("ACC_TARGET_2", 50), ("ACC_TARGET_3", 50)], RADAR_BUS)
    self.updated_messages = set()
    self.cycle = 0
    self.lat_wrapped = False
    self.frame = 0
    self.last_report = 0

  def update(self, can_strings):
    self.frame += 1
    self.updated_messages.update(self.rcp.update(can_strings))
    for _, frames in can_strings:
      for address, dat, src in frames:
        if address == ACC_TARGET_2 and src == RADAR_BUS and len(dat) == 8:
          self.lat_wrapped = lat_dist_wrapped(dat)
    # the frames repeat at 50 Hz but change once per 60 ms radar cycle: report once per cycle, which also keeps
    # liveTracks inside radard's frequency window
    cycle = self.rcp.vl["ACC_TARGET_3"]["TIMESTAMP"]
    if ACC_TARGET_2 not in self.updated_messages or cycle == self.cycle:
      if self.frame - self.last_report >= SILENT_UPDATES and self.frame % 5 == 0:
        return RadarData()  # RadarInterfaceBase's radarless 20 Hz
      return None
    self.cycle = cycle
    self.last_report = self.frame
    self.updated_messages.clear()

    ret = RadarData()
    if not self.rcp.can_valid:
      ret.errors.canError = True
      return ret

    target, position = self.rcp.vl["ACC_TARGET_1"], self.rcp.vl["ACC_TARGET_2"]
    if target["STATE"] == TARGET_PRESENT and position["PRESENT"]:
      pt = RadarData.RadarPoint()
      pt.trackId = int(target["TARGET_ID"])  # the radar's own track number: changes when it switches target
      pt.dRel = position["LONG_DIST"]
      pt.yRel = position["LAT_DIST"] + LAT_WRAP_M * self.lat_wrapped
      pt.vRel = target["REL_SPEED"]
      ret.points = [pt]
    return ret
