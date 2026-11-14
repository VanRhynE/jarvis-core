import json
import os

PERMISSIONS_FILE = "permissions.json"
LEVELS = ("observe", "control", "ask", "never")

DEFAULT_PERMISSIONS = {
    "lounge tv": "control",
    "bedroom tv": "control",
    "hallway lights": "control",
    "front door": "ask",
    "air quality sensor": "observe",
    "camera": "never",
}

ALWAYS_ASK_WORDS = ("lock", "alarm", "door")
READ_ACTIONS = ("status",)
SENSITIVE_ACTIONS = ("unlock",)


def save_permissions(permissions: dict) -> None:
    with open(PERMISSIONS_FILE, "w", encoding="utf-8") as f:
        json.dump(permissions, f, indent=2)


def load_permissions() -> dict:
    if not os.path.exists(PERMISSIONS_FILE):
        save_permissions(DEFAULT_PERMISSIONS)
        return dict(DEFAULT_PERMISSIONS)
    with open(PERMISSIONS_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def set_level(device: str, level: str) -> bool:
    permissions = load_permissions()
    if device not in permissions or level not in LEVELS:
        return False
    permissions[device] = level
    save_permissions(permissions)
    return True


def check(device: str, action: str) -> str:
    """Returns 'allow', 'ask', 'deny' or 'unknown'. The model never decides this."""
    level = load_permissions().get(device)
    if level is None:
        return "unknown"
    if level == "never":
        return "deny"
    if action in READ_ACTIONS:
        return "allow"
    if level == "observe":
        return "deny"
    if level == "ask":
        return "ask"
    if any(word in device for word in ALWAYS_ASK_WORDS):
        return "ask"
    return "allow"


def needs_typed_confirmation(action: str) -> bool:
    return action in SENSITIVE_ACTIONS