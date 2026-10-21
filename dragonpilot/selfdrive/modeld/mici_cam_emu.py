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


def load_small_pkl() -> dict:
  # in-tree path on purpose: the small pkl always is, with or without chestnut's cache
  from openpilot.common.file_chunker import open_file_chunked
  from openpilot.selfdrive.modeld.helpers import load_oob, modeld_pkl_path
  return load_oob(open_file_chunked(modeld_pkl_path(False)))


def borrow_warp(jits: dict, cam_w: int, cam_h: int, usbgpu: bool, load_small=load_small_pkl) -> dict:
  """Give the big model a warp for a frame size its prebuilt pkl was never compiled for.

  The warp only turns a camera frame into the model's input: it depends on the frame
  size and the model input size, not the model's weights, and runs on the QCOM GPU for
  both models. Measured on device, the small and big pkls' 1928x1208 warps return
  byte-identical output, so the small pkl's 1446x906 warp serves the big model as is.
  """
  if usbgpu and (cam_w, cam_h) not in jits:
    jits[(cam_w, cam_h)] = load_small()[(cam_w, cam_h)]
  return jits
