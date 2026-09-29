# dp - force car model via FINGERPRINT env (model-selector)

# dp - model selector: if a car model has been selected, force it and skip the FW query
# (uses stock openpilot FINGERPRINT/SKIP_FW_QUERY env vars - no opendbc/card patch needed).
# AGNOS-only, so the params path is always /data/params/d.
set_model_fingerprint() {
  local model rc
  model=$(cat /data/params/d/dp_dev_model_selected 2>/dev/null)
  [ -n "$model" ] && [ "$model" != "0" ] || return 0

  # dp - a stale name is fatal three processes downstream and gives no hint where it came
  # from: car_helpers.py takes FINGERPRINT verbatim, then does a bare interfaces[candidate]
  # lookup, so card dies with KeyError, never writes CarParams, and selfdrived blocks
  # forever on "openpilot Unavailable / Waiting to start". 0.11.2 is the release that
  # dropped MG_ZS, so any device still holding that selection hits exactly this.
  #
  # Fail OPEN: reject only on exit 1, which means the name was positively checked and is
  # not a platform. Any other status (import failure, no python yet) accepts the value, so
  # a broken check can never silently discard a valid selection and strand the car on the
  # FW-query path instead.
  python3 -c 'import sys
from opendbc.car.values import PLATFORMS
sys.exit(1 if sys.argv[1] not in PLATFORMS else 0)' "$model" 2>/dev/null
  rc=$?
  if [ "$rc" -eq 1 ]; then
    echo "dp: dp_dev_model_selected='$model' is not a known platform, ignoring it"
    return 0
  fi

  export FINGERPRINT="$model"
  export SKIP_FW_QUERY=1
}
DP_LAUNCH_HOOKS="$DP_LAUNCH_HOOKS set_model_fingerprint"
