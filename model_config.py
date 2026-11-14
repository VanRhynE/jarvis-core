"""Which model does which job.

The names live in data (models.json), not in program files, so they can be changed
by hand or by hardware_profile.py without editing any code. If models.json is
missing or damaged, a safe default is used and Jarvis keeps working.
"""

import json
import os
from pathlib import Path

MODELS_FILE = Path(__file__).resolve().parent / "models.json"

DEFAULTS = {
    "thinking": {
        "model": "qwen3:8b",
        "fallback": "",
        "reasoning": False,  # False = switch thinking off (faster); None = leave to the model
        "temperature": 0,
        "chat_max_tokens": 300,
    }
}


def load_models() -> dict:
    """The whole models.json, or an empty dict if it is missing or damaged."""
    try:
        with open(MODELS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def role(name: str) -> dict:
    """The settings for one job, with defaults filled in."""
    merged = dict(DEFAULTS.get(name, {}))
    roles = load_models().get("roles")
    if isinstance(roles, dict) and isinstance(roles.get(name), dict):
        merged.update(roles[name])
    if not isinstance(merged.get("model"), str) or not merged["model"].strip():
        merged["model"] = DEFAULTS.get(name, {}).get("model", "")
    return merged


def thinking_kwargs() -> dict:
    """Arguments for ChatOllama for the main thinking model."""
    cfg = role("thinking")
    kwargs = {"model": cfg["model"], "temperature": cfg.get("temperature", 0)}
    if cfg.get("reasoning") is not None:
        kwargs["reasoning"] = cfg["reasoning"]
    return kwargs


def chat_max_tokens() -> int:
    try:
        return int(role("thinking").get("chat_max_tokens", 300))
    except (TypeError, ValueError):
        return 300


def save_role(name: str, values: dict) -> None:
    """Update one job in models.json, keeping everything else in the file."""
    data = load_models()
    if MODELS_FILE.exists() and not data:
        # The file exists but could not be read: keep a copy instead of overwriting it.
        try:
            os.replace(MODELS_FILE, str(MODELS_FILE) + ".broken")
        except OSError:
            pass
    roles = data.get("roles") if isinstance(data.get("roles"), dict) else {}
    current = dict(roles.get(name, {})) if isinstance(roles.get(name), dict) else {}
    current.update(values)
    roles[name] = current
    data["roles"] = roles
    tmp = str(MODELS_FILE) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, MODELS_FILE)
