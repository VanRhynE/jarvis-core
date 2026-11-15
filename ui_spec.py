"""The interface is described by data. This module loads and checks that data.

Files (all optional; a missing or broken file means the built-in default):
    ui/spec/layout.json           which panels exist, where they sit, which profile fits which width
    ui/spec/themes/<name>.json    design tokens (CSS custom properties) for one theme
    ui/spec/settings_schema.json  the settings screen, drawn from this list

Nothing here can reach the protected parts. The approval card, the alert layer and the
kill switch are drawn by the renderer itself and are not part of the spec, so no spec
file can hide, restyle or answer them.

A broken file is never an error: it is kept as <name>.broken, the default is used, and
the problem is returned as a note a client can show.
"""

import json
import os
import re
from pathlib import Path

UI_DIR = Path(__file__).resolve().parent / "ui"
SPEC_DIR = UI_DIR / "spec"
SPEC_VERSION = 1

KNOWN_WIDGETS = ("chat", "evidence", "status", "face", "settings", "text")
SLOTS = ("top", "main", "side")
MODES = ("simple", "expert")

DEFAULT_LAYOUT = {
    "version": SPEC_VERSION,
    "panels": [
        {"id": "status", "type": "status", "title": "Status", "slot": "top"},
        {"id": "face", "type": "face", "title": "Face", "slot": "side"},
        {"id": "chat", "type": "chat", "title": "Conversation", "slot": "main"},
        {"id": "evidence", "type": "evidence", "title": "How I answered", "slot": "side"},
        {"id": "settings", "type": "settings", "title": "Settings", "slot": "side"},
    ],
    "profiles": {
        "wide": {"min_width": 900, "columns": "minmax(0, 2fr) minmax(0, 1fr)"},
        "compact": {"min_width": 0, "columns": "minmax(0, 1fr)"},
    },
}

DEFAULT_THEMES = {
    "dark": {
        "--bg": "#14161a", "--panel": "#1c1f25", "--panel-edge": "#2c313a", "--fg": "#e8eaed",
        "--fg-quiet": "#9aa3b0", "--accent": "#5aa9ff", "--accent-fg": "#07121f", "--good": "#4cc38a",
        "--warn": "#e6b450", "--bad": "#ff6b6b", "--user-bubble": "#27406a", "--font": "system-ui, sans-serif",
        "--radius": "10px", "--density": "1",
    },
    "light": {
        "--bg": "#f4f5f7", "--panel": "#ffffff", "--panel-edge": "#d9dde3", "--fg": "#1b1f24",
        "--fg-quiet": "#59626e", "--accent": "#1a6fd4", "--accent-fg": "#ffffff", "--good": "#1f8f5a",
        "--warn": "#a8740a", "--bad": "#c93030", "--user-bubble": "#d7e6fb", "--font": "system-ui, sans-serif",
        "--radius": "10px", "--density": "1",
    },
}

DEFAULT_SETTINGS_SCHEMA = [
    {"key": "agent", "type": "toggle", "label": "Agent mode",
     "help": "Jarvis chooses its own tools (weather, search, news, calculator, devices). Falls back to the standard workers if anything fails.",
     "advanced": False},
    {"key": "ui_theme", "type": "choice", "label": "Theme", "options": ["auto", "dark", "light"],
     "help": "Auto follows your system setting.", "advanced": False},
    {"key": "ui_mode", "type": "choice", "label": "Detail level", "options": list(MODES),
     "help": "Expert adds the tool trace and raw evidence to 'How I answered'.", "advanced": False},
]

_TOKEN_NAME = re.compile(r"^--[a-z0-9-]{1,40}$")
_TOKEN_VALUE = re.compile(r"^[A-Za-z0-9#%.,()\s'\"/_+-]{0,120}$")  # no ; { } url( or script
_COLUMNS = re.compile(r"^[a-z0-9.,()%\s-]{1,80}$")
_ID = re.compile(r"^[a-z][a-z0-9_-]{0,40}$")


# ---------- reading files ----------
def _read_json(path: Path):
    """Returns (data, note). A damaged file is kept as .broken and reported."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f), None
    except FileNotFoundError:
        return None, None
    except (OSError, ValueError) as error:
        try:
            os.replace(path, str(path) + ".broken")
        except OSError:
            pass
        return None, f"{path.name} could not be read ({type(error).__name__}); the built-in default is used. The damaged file was kept as {path.name}.broken."


# ---------- layout ----------
def validate_layout(data):
    """Returns (clean layout, notes). Never raises; anything unusable falls back to the default."""
    notes = []
    if not isinstance(data, dict) or not isinstance(data.get("panels"), list):
        return json.loads(json.dumps(DEFAULT_LAYOUT)), ["The layout was not in the expected shape; the built-in layout is used."]
    version = data.get("version", SPEC_VERSION)
    if not isinstance(version, int) or version > SPEC_VERSION:
        notes.append(f"The layout is for a newer version ({version}); unknown parts are ignored.")
    panels, seen = [], set()
    for item in data["panels"]:
        if not isinstance(item, dict):
            notes.append("A panel entry was not an object and was skipped.")
            continue
        panel_id = item.get("id")
        if not isinstance(panel_id, str) or not _ID.match(panel_id):
            notes.append("A panel without a usable id was skipped.")
            continue
        if panel_id in seen:
            notes.append(f"The panel id '{panel_id}' was used twice; the second one was skipped.")
            continue
        seen.add(panel_id)
        kind = item.get("type") if isinstance(item.get("type"), str) else ""
        slot = item.get("slot") if item.get("slot") in SLOTS else "main"
        panel = {
            "id": panel_id,
            "type": kind,
            "title": str(item.get("title", panel_id))[:60],
            "slot": slot,
            "known": kind in KNOWN_WIDGETS,
        }
        if item.get("mode") in MODES:
            panel["mode"] = item["mode"]
        if isinstance(item.get("options"), dict):
            panel["options"] = item["options"]
        if not panel["known"]:
            notes.append(f"The panel '{panel_id}' has the type '{kind}', which this version does not have; a placeholder is shown.")
        panels.append(panel)
    if not any(p["known"] for p in panels):
        return json.loads(json.dumps(DEFAULT_LAYOUT)), notes + ["The layout had no usable panels; the built-in layout is used."]
    profiles = {}
    raw_profiles = data.get("profiles") if isinstance(data.get("profiles"), dict) else {}
    for name, profile in raw_profiles.items():
        if not (isinstance(name, str) and _ID.match(name) and isinstance(profile, dict)):
            continue
        width, columns = profile.get("min_width"), profile.get("columns")
        if isinstance(width, int) and 0 <= width <= 10000 and isinstance(columns, str) and _COLUMNS.match(columns):
            profiles[name] = {"min_width": width, "columns": columns}
    if "compact" not in profiles:
        profiles["compact"] = DEFAULT_LAYOUT["profiles"]["compact"]
    if "wide" not in profiles:
        profiles["wide"] = DEFAULT_LAYOUT["profiles"]["wide"]
    return {"version": SPEC_VERSION, "panels": panels, "profiles": profiles}, notes


def load_layout():
    data, note = _read_json(SPEC_DIR / "layout.json")
    if data is None:
        layout, notes = validate_layout(DEFAULT_LAYOUT)
    else:
        layout, notes = validate_layout(data)
    return layout, ([note] if note else []) + notes


# ---------- themes ----------
def validate_theme(tokens):
    """Keep only well-formed design tokens. Returns (clean tokens, notes)."""
    if not isinstance(tokens, dict):
        return {}, ["A theme was not an object."]
    clean, notes = {}, []
    for name, value in tokens.items():
        if not (isinstance(name, str) and _TOKEN_NAME.match(name)):
            notes.append(f"The theme token '{str(name)[:30]}' was skipped (not a valid name).")
            continue
        if not isinstance(value, str) or not _TOKEN_VALUE.match(value) or "url(" in value.lower():
            notes.append(f"The theme token '{name}' was skipped (not a plain colour, size or font).")
            continue
        clean[name] = value
    return clean, notes


def load_themes():
    """Built-in themes, overridden or extended by files in ui/spec/themes/. Returns (themes, notes)."""
    themes = {name: dict(tokens) for name, tokens in DEFAULT_THEMES.items()}
    notes = []
    folder = SPEC_DIR / "themes"
    if folder.is_dir():
        for path in sorted(folder.glob("*.json")):
            name = path.stem
            if not _ID.match(name):
                continue
            data, note = _read_json(path)
            if note:
                notes.append(note)
            if data is None:
                continue
            clean, problems = validate_theme(data)
            notes += [f"{path.name}: {p}" for p in problems]
            if clean:
                base = themes.get(name, themes["dark"])
                themes[name] = {**base, **clean}
    return themes, notes


# ---------- settings screen ----------
def validate_settings_schema(data):
    if not isinstance(data, list):
        return [dict(item) for item in DEFAULT_SETTINGS_SCHEMA], ["The settings list was not in the expected shape; the built-in list is used."]
    clean, notes = [], []
    for item in data:
        if not (isinstance(item, dict) and isinstance(item.get("key"), str) and _ID.match(item["key"].replace(".", "_"))):
            notes.append("A setting without a usable key was skipped.")
            continue
        kind = item.get("type")
        if kind not in ("toggle", "choice"):
            notes.append(f"The setting '{item['key']}' has the type '{kind}', which this version cannot draw; it was skipped.")
            continue
        entry = {"key": item["key"], "type": kind, "label": str(item.get("label", item["key"]))[:60],
                 "help": str(item.get("help", ""))[:240], "advanced": bool(item.get("advanced", False))}
        if kind == "choice":
            options = item.get("options")
            if not (isinstance(options, list) and options and all(isinstance(o, str) for o in options)):
                notes.append(f"The setting '{item['key']}' has no options and was skipped.")
                continue
            entry["options"] = options[:20]
        clean.append(entry)
    return clean, notes


def load_settings_schema():
    data, note = _read_json(SPEC_DIR / "settings_schema.json")
    schema, notes = validate_settings_schema(DEFAULT_SETTINGS_SCHEMA if data is None else data)
    return schema, ([note] if note else []) + notes


def check_setting(key: str, value, schema=None):
    """Is this a change the settings screen offers? Returns (ok, message)."""
    schema = schema if schema is not None else load_settings_schema()[0]
    for item in schema:
        if item["key"] != key:
            continue
        if item["type"] == "toggle":
            return (True, "") if isinstance(value, bool) else (False, f"'{item['label']}' is on or off.")
        if item["type"] == "choice":
            return (True, "") if value in item["options"] else (False, f"'{item['label']}' must be one of: {', '.join(item['options'])}.")
    return False, f"There is no setting called '{key}'."


# ---------- everything a client needs ----------
def load_spec():
    layout, notes_a = load_layout()
    themes, notes_b = load_themes()
    schema, notes_c = load_settings_schema()
    return {"version": SPEC_VERSION, "layout": layout, "themes": themes, "settings_schema": schema,
            "notes": notes_a + notes_b + notes_c}
