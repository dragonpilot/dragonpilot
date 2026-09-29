from openpilot.system.manager.process import PythonProcess
from openpilot.system.manager.process_config import always_run


# dp - dashy. Both halves run unconditionally; what dp_dev_dashy gates is the HUD,
# not the process.
#
# The config panel and the device/eGPU status it shows must work parked, with the
# HUD off, and on a car that never drives - so neither serverd nor dashyd can be
# tied to the HUD toggle or to being onroad. dashyd reads dp_dev_dashy itself and
# only aggregates the driving topics when the HUD is actually up, idling at a low
# rate otherwise (see dashyd.main). A side effect worth having: toggling the HUD
# no longer restarts a process, so it takes effect live.
PROCS = [
  PythonProcess("serverd", "dragonpilot.dashy.serverd", always_run),
  PythonProcess("dashyd", "dragonpilot.dashy.dashyd", always_run),
]
