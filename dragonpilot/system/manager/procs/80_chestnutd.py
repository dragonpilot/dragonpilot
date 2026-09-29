from openpilot.system.manager.process import PythonProcess
from openpilot.system.manager.process_config import only_offroad

# dp - reconcile the chestnut big-model cache (see dragonpilot/selfdrive/chestnutd)
PROCS = [
  PythonProcess("chestnutd", "dragonpilot.selfdrive.chestnutd.chestnutd", only_offroad),
]
