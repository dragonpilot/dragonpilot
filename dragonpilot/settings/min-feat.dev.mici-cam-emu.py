from dragonpilot.settings import tr

ITEMS = [
  {
    "section": "Device",
    "key": "dp_dev_mici_cam_emu",
    "type": "toggle_item",
    "title": lambda: tr("Downscale Road Cameras"),
    "description": lambda: tr("The camera hardware shrinks the road and wide frames to 3/4 size (1446x906), keeping the full field of view. "
                              "Prepares comma 3/3X for eGPU models that take full frames. The eGPU model is not used while this is on. "
                              "Takes effect on the next drive."),
    "condition": "not MICI",
    "flags": "PERSISTENT",
    "param_type": "BOOL",
    "default": "0",
  },
]
