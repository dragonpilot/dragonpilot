from openpilot.system.manager.process import PythonProcess
from openpilot.system.manager.process_config import always_run

# dp - reconcile the chestnut big-model cache (see dragonpilot/selfdrive/chestnutd).
# Onroad too: the window between parking and power-off is too short for 1.7 GB, and
# modeld only picks the model up when it next starts, so a download mid-drive is safe.
PROCS = [
  PythonProcess("chestnutd", "dragonpilot.selfdrive.chestnutd.chestnutd", always_run),
]
