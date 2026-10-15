"""
dp - mici-cam-emu: intrinsics for the road frames camerad actually publishes.

DEVICE_CAMERAS describes each sensor at its native output size. With dp_dev_mici_cam_emu on,
camerad shrinks the comma 3/3X road and wide frames in the IFE (dragonpilot/system/camerad/
dp_mici_cam_emu.h), so the warp needs intrinsics in the smaller frame's pixels. Deriving them from
the received width keeps one source of truth: camerad decides the size, everyone follows it.

The cabin camera is never scaled, so it is passed through.
"""
from openpilot.common.transformations.camera import CameraConfig, DeviceCameraConfig


def scale_device_camera(dc: DeviceCameraConfig, frame_width: int) -> DeviceCameraConfig:
  if frame_width == dc.narrow_road.width:
    return dc
  s = frame_width / dc.narrow_road.width

  def scaled(c: CameraConfig) -> CameraConfig:
    return CameraConfig(frame_width, round(c.height * s), c.focal_length * s)

  return DeviceCameraConfig(scaled(dc.narrow_road), dc.cabin, scaled(dc.wide_road))
