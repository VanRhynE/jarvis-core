"""Switches you can change while Jarvis runs, kept in settings.json.

    agent     False = the standard workers (default), True = Jarvis chooses its own tools
    ui_theme  "auto" (follow the system), "dark" or "light"
    ui_mode   "simple" (default) or "expert" (shows the tool trace and raw evidence)
    speech    "full" (default: the whole answer is spoken) or "brief" (the first sentences; the rest stays on screen)
    ui_adapt  True (default): the screen adapts spacing, text size and motion to the device it is on

A missing or damaged file means the defaults. A damaged file is kept as settings.json.broken.
"""

import json
import os
from pathlib import Path

SETTINGS_FILE = Path(__file__).resolve().parent / "settings.json"
DEFAULTS = {"agent": False, "ui_theme": "auto", "ui_mode": "simple", "ui_adapt": True, "speech": "full"}


def load_settings() -> dict:
    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        try:
            os.replace(SETTINGS_FILE, str(SETTINGS_FILE) + ".broken")
        except OSError:
            pass
        return {}
    return data if isinstance(data, dict) else {}


def get(key: str, default=None):
    return load_settings().get(key, DEFAULTS.get(key, default))


def set_value(key: str, value) -> None:
    data = load_settings()
    data[key] = value
    temp = str(SETTINGS_FILE) + ".tmp"
    with open(temp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(temp, SETTINGS_FILE)
