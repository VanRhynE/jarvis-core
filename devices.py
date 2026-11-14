import json
import os

STATE_FILE = "devices_state.json"

ACTIONS = {
    "lounge tv": ("on", "off", "status"),
    "bedroom tv": ("on", "off", "status"),
    "hallway lights": ("on", "off", "status"),
    "front door": ("lock", "unlock", "status"),
    "air quality sensor": ("status",),
    "camera": ("status",),
}

DEFAULT_STATE = {
    "lounge tv": "off",
    "bedroom tv": "off",
    "hallway lights": "off",
    "front door": "locked",
    "air quality sensor": "normal (PM2.5 8, CO2 620 ppm)",
    "camera": "idle",
}

RESULT_STATE = {"on": "on", "off": "off", "lock": "locked", "unlock": "unlocked"}


def _load() -> dict:
    if not os.path.exists(STATE_FILE):
        _save(DEFAULT_STATE)
        return dict(DEFAULT_STATE)
    with open(STATE_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def _save(state: dict) -> None:
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)


def device_names() -> list:
    return list(ACTIONS)


def valid_action(device: str, action: str) -> bool:
    return action in ACTIONS.get(device, ())


def execute(device: str, action: str) -> str:
    state = _load()
    if action == "status":
        return f"The {device} is {state.get(device, 'unknown')}. (simulated)"
    state[device] = RESULT_STATE[action]
    _save(state)
    return f"Done. The {device} is now {state[device]}. (simulated)"