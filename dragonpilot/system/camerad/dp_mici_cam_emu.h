#pragma once

#include <cstdint>

#include "common/params.h"
#include "system/camerad/cameras/hw.h"

// dp - mici-cam-emu: shrink the comma 3/3X road and wide frames to 3/4 in the IFE, keeping the
// full field of view, so full frames cost about what a comma four sends (#38684 moved the warp
// onto the eGPU, after which a 3X ships 7.5MB per frame over USB).
//
// The IFE scaler takes any output size: bench-verified on OX03C10 at 20fps with no drops,
// matching a software resize. modeld scales its intrinsics from the frame width it receives.
//
// Only IFE-processed cameras: the cabin camera goes through the BPS, whose striping blobs are
// precomputed per sensor. Only sensors camerad does not already shrink (out_scale == 1): the
// comma four's OS04C10 already bins to 1344x760.
inline bool dp_mici_cam_emu_applies(bool enabled, SpectraOutputType output_type, int out_scale) {
  return enabled && output_type == ISP_IFE_PROCESSED && out_scale == 1;
}

inline void dp_mici_cam_emu(SpectraOutputType output_type, int out_scale, uint32_t &width, uint32_t &height) {
  if (!dp_mici_cam_emu_applies(Params().getBool("dp_dev_mici_cam_emu"), output_type, out_scale)) return;
  // NV12 needs even dimensions; 1928x1208 -> 1446x906 exactly
  width = (width * 3 / 4) & ~1u;
  height = (height * 3 / 4) & ~1u;
}
