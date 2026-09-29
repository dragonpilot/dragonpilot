from dragonpilot.settings import tr

ITEMS = [
  {
    "section": "Device",
    "key": "dp_dev_chestnut_model_dl",
    "type": "toggle_item",
    "title": lambda: tr("Download eGPU Model"),
    "description": lambda: tr("Fetches the large driving model for the eGPU in the background while parked. "
                              "The standard model keeps working until the download finishes."),
    "flags": "PERSISTENT",
    "param_type": "BOOL",
    "default": "1",
  },
  {
    "section": "Device",
    "key": "dp_dev_chestnut_model_status",
    "type": "text_display_item",
    "title": lambda: tr("eGPU Model"),
    "flags": "PERSISTENT",
    "param_type": "STRING",
    "default": "",
  },
]
