"""The interface is described by data. This module loads and checks that data.

Files (all optional; a missing or broken file means the built-in default):
    ui/spec/layout.json           which panels exist, where they sit, which profile fits which width
    ui/spec/themes/<name>.json    design tokens (CSS custom properties) for one theme
    ui/spec/settings_schema.json  the settings screen, drawn from this list

Nothing here can reach the protected parts. The approval card, the alert layer and the
kill switch are drawn by the renderer itself and are not part of the spec, so no spec
file can hide, restyle or answer them.

Your own changes (made in the Customise window or by the Engineer, once it exists) are stored
separately in ui_user/, so updating Jarvis never overwrites them:
    ui_user/layout.json           your layout (replaces ui/spec/layout.json when present)
    ui_user/themes/<name>.json    your themes (add to or replace the built-in ones)
    ui_user/history/*.json        a restore point is saved before every change
Safe mode ignores ui_user/ completely, so a bad customisation can never lock you out.

A broken file is never an error: it is kept as <name>.broken, the default is used, and
the problem is returned as a note a client can show.
"""

import json
import os
import re
from pathlib import Path

UI_DIR = Path(__file__).resolve().parent / "ui"
SPEC_DIR = UI_DIR / "spec"
USER_DIR = Path(__file__).resolve().parent / "ui_user"
SPEC_VERSION = 1
MAX_PAYLOAD_BYTES = 64 * 1024
HISTORY_KEEP = 30
MAX_PANELS = 30
MAX_THEME_TOKENS = 40

KNOWN_WIDGETS = ("chat", "evidence", "status", "face", "settings", "text", "module")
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
        "--bg": "#0f1317", "--panel": "#161b21", "--panel-edge": "#252d36", "--fg": "#e6e9ed",
        "--fg-quiet": "#8a94a2", "--accent": "#7ccfc2", "--accent-fg": "#06211d", "--good": "#6fcf97",
        "--warn": "#e3b25c", "--bad": "#f08080", "--user-bubble": "#1f2d36",
        "--font": "'Segoe UI Variable Text', 'Segoe UI', system-ui, sans-serif",
        "--radius": "14px", "--density": "1",
    },
    "light": {
        "--bg": "#f6f7f5", "--panel": "#ffffff", "--panel-edge": "#dfe3e0", "--fg": "#1b2226",
        "--fg-quiet": "#5c6770", "--accent": "#0f766e", "--accent-fg": "#ffffff", "--good": "#1f8a57",
        "--warn": "#9a6a08", "--bad": "#c23a3a", "--user-bubble": "#e3efec",
        "--font": "'Segoe UI Variable Text', 'Segoe UI', system-ui, sans-serif",
        "--radius": "14px", "--density": "1",
    },
}

DEFAULT_SETTINGS_SCHEMA = [
    {"key": "agent", "type": "toggle", "label": "Agent mode",
     "help": "Jarvis chooses its own tools (weather, search, news, calculator, devices). Falls back to the standard workers if anything fails.",
     "advanced": False},
    {"key": "ui_theme", "type": "choice", "label": "Theme", "options": ["auto", "dark", "light"],
     "help": "Auto follows your system setting.", "advanced": False},
    {"key": "speech", "type": "choice", "label": "Spoken answers", "options": ["full", "brief"],
     "help": "Full reads the whole answer. Brief says the first sentences and leaves the rest on the screen.", "advanced": False},
    {"key": "ui_adapt", "type": "toggle", "label": "Adapt to this device",
     "help": "Adjusts spacing for touch screens, text size for very large screens and motion for slow or low-memory computers. It never moves panels.",
     "advanced": False},
    {"key": "ui_mode", "type": "choice", "label": "Detail level", "options": list(MODES),
     "help": "Expert adds the tool trace and request details to \"How I answered\".", "advanced": False},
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
        if item.get("hidden") is True:
            panel["hidden"] = True
        if isinstance(item.get("options"), dict):
            panel["options"] = item["options"]
        if not panel["known"]:
            notes.append(f"The panel '{panel_id}' has the type '{kind}', which this version does not have; a placeholder is shown.")
        panels.append(panel)
    if not any(p["known"] for p in panels):
        return json.loads(json.dumps(DEFAULT_LAYOUT)), notes + ["The layout had no usable panels; the built-in layout is used."]
    if not any(p["known"] and p["type"] == "chat" and not p.get("hidden") for p in panels):
        # Never a dead end: without a visible conversation there is no way to talk to Jarvis.
        return json.loads(json.dumps(DEFAULT_LAYOUT)), notes + ["The layout had no visible conversation panel; the built-in layout is used."]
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


def load_layout(safe: bool = False):
    notes = []
    data = None
    if not safe:
        data, note = _read_json(USER_DIR / "layout.json")
        if note:
            notes.append(note)
    if data is None:
        data, note = _read_json(SPEC_DIR / "layout.json")
        if note:
            notes.append(note)
    layout, problems = validate_layout(DEFAULT_LAYOUT if data is None else data)
    return layout, notes + problems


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


def _merge_theme_folder(folder: Path, themes: dict, notes: list, user_names: set = None) -> None:
    if not folder.is_dir():
        return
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
            themes[name] = {**themes.get(name, themes["dark"]), **clean}
            if user_names is not None:
                user_names.add(name)


def load_themes(safe: bool = False, user_names: set = None):
    """Built-in themes, then ui/spec/themes/, then (unless safe) ui_user/themes/. Returns (themes, notes)."""
    themes = {name: dict(tokens) for name, tokens in DEFAULT_THEMES.items()}
    notes = []
    _merge_theme_folder(SPEC_DIR / "themes", themes, notes)
    if not safe:
        _merge_theme_folder(USER_DIR / "themes", themes, notes, user_names)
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


def _with_theme_options(schema: list, themes: dict) -> list:
    """The theme choice always lists the themes that exist, including your own."""
    result = []
    for item in schema:
        item = dict(item)
        if item["key"] == "ui_theme" and item["type"] == "choice":
            item["options"] = ["auto"] + sorted(themes)[:19]
        result.append(item)
    return result


def check_setting(key: str, value, schema=None):
    """Is this a change the settings screen offers? Returns (ok, message)."""
    if schema is None:
        themes, _ = load_themes()
        schema = _with_theme_options(load_settings_schema()[0], themes)
    for item in schema:
        if item["key"] != key:
            continue
        if item["type"] == "toggle":
            return (True, "") if isinstance(value, bool) else (False, f"'{item['label']}' is on or off.")
        if item["type"] == "choice":
            return (True, "") if value in item["options"] else (False, f"'{item['label']}' must be one of: {', '.join(item['options'])}.")
    return False, f"There is no setting called '{key}'."


# ---------- your own changes: save, reset, restore points ----------
_HISTORY_ID = re.compile(r"^\d{8}-\d{6}-\d{3}-[a-z-]{1,20}$")   # date-time-counter-label; sorts oldest first


def _history_files(folder: Path) -> list:
    """Restore points, oldest first (the name starts with the time and a counter for the same second)."""
    return sorted(p for p in folder.glob("*.json") if _HISTORY_ID.match(p.stem))


def _atomic_write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def _read_user_state() -> dict:
    layout = None
    try:
        with open(USER_DIR / "layout.json", "r", encoding="utf-8") as f:
            layout = json.load(f)
    except (OSError, ValueError):
        pass
    themes = {}
    folder = USER_DIR / "themes"
    if folder.is_dir():
        for path in sorted(folder.glob("*.json")):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    themes[path.stem] = json.load(f)
            except (OSError, ValueError):
                continue
    return {"layout": layout, "themes": themes}


def _snapshot(label: str) -> str:
    """Save what is there now as a restore point. Returns its id."""
    from datetime import datetime

    folder = USER_DIR / "history"
    folder.mkdir(parents=True, exist_ok=True)
    moment = datetime.now().strftime("%Y%m%d-%H%M%S")
    same_second = sum(1 for p in folder.glob(moment + "-*.json"))
    candidate = f"{moment}-{same_second + 1:03d}-{label}"
    while (folder / (candidate + ".json")).exists():
        same_second += 1
        candidate = f"{moment}-{same_second + 1:03d}-{label}"
    _atomic_write(folder / (candidate + ".json"), _read_user_state())
    for old in _history_files(folder)[:-HISTORY_KEEP]:
        try:
            old.unlink()
        except OSError:
            pass
    return candidate


def check_layout_for_save(data):
    """Stricter than loading: a layout that would be replaced by the default is refused with the reason."""
    if not isinstance(data, dict) or not isinstance(data.get("panels"), list):
        return ["The layout must be an object with a list called 'panels'."]
    if len(data["panels"]) > MAX_PANELS:
        return [f"A layout can have at most {MAX_PANELS} panels."]
    if len(json.dumps(data)) > MAX_PAYLOAD_BYTES:
        return ["The layout is too large."]
    _, notes = validate_layout(data)
    return [n for n in notes if "built-in layout is used" in n]


def save_user_layout(data):
    """Returns (ok, message, notes)."""
    errors = check_layout_for_save(data)
    if errors:
        return False, errors[0], errors
    layout, notes = validate_layout(data)
    _snapshot("layout")
    _atomic_write(USER_DIR / "layout.json", layout)
    return True, "Layout saved.", notes


def reset_user_layout():
    _snapshot("reset")
    try:
        (USER_DIR / "layout.json").unlink()
    except FileNotFoundError:
        pass
    return True, "Back to the standard layout."


def save_user_theme(name, tokens):
    if not (isinstance(name, str) and _ID.match(name)):
        return False, "A theme name uses lowercase letters, numbers, - and _ (up to 40), starting with a letter.", []
    if not isinstance(tokens, dict) or len(tokens) > MAX_THEME_TOKENS:
        return False, f"A theme has at most {MAX_THEME_TOKENS} settings.", []
    clean, notes = validate_theme(tokens)
    if not clean:
        return False, "That theme had no usable colours or sizes.", notes
    _snapshot("theme")
    _atomic_write(USER_DIR / "themes" / (name + ".json"), clean)
    return True, f"Theme '{name}' saved.", notes


def delete_user_theme(name):
    if not (isinstance(name, str) and _ID.match(name)):
        return False, "That is not a theme name."
    path = USER_DIR / "themes" / (name + ".json")
    if not path.exists():
        return False, f"You have no saved theme called '{name}'."
    _snapshot("theme")
    path.unlink()
    return True, f"Theme '{name}' deleted."


def list_history():
    folder = USER_DIR / "history"
    if not folder.is_dir():
        return []
    entries = []
    for path in reversed(_history_files(folder)):
        stem = path.stem
        day, clock, label = stem[:8], stem[9:15], stem[20:]
        entries.append({"id": stem, "time": f"{day[:4]}-{day[4:6]}-{day[6:]} {clock[:2]}:{clock[2:4]}:{clock[4:]}",
                        "label": label.split("-")[0]})
    return entries


def restore_history(point_id):
    if not (isinstance(point_id, str) and _HISTORY_ID.match(point_id)):
        return False, "That is not a restore point."
    path = USER_DIR / "history" / (point_id + ".json")
    try:
        with open(path, "r", encoding="utf-8") as f:
            state = json.load(f)
    except (OSError, ValueError):
        return False, "That restore point could not be read."
    _snapshot("before-restore")
    layout_path = USER_DIR / "layout.json"
    if isinstance(state.get("layout"), dict):
        _atomic_write(layout_path, state["layout"])
    elif layout_path.exists():
        layout_path.unlink()
    folder = USER_DIR / "themes"
    if folder.is_dir():
        for old in folder.glob("*.json"):
            old.unlink()
    for name, tokens in (state.get("themes") or {}).items():
        if isinstance(name, str) and _ID.match(name) and isinstance(tokens, dict):
            _atomic_write(folder / (name + ".json"), tokens)
    return True, "Restored."


# ---------- everything a client needs ----------
def load_spec(safe: bool = False):
    layout, notes_a = load_layout(safe)
    user_themes = set()
    themes, notes_b = load_themes(safe, user_themes)
    schema, notes_c = load_settings_schema()
    has_layout = (not safe) and (USER_DIR / "layout.json").exists()
    return {"version": SPEC_VERSION, "layout": layout, "themes": themes,
            "settings_schema": _with_theme_options(schema, themes),
            "safe": safe, "user": {"layout": has_layout, "themes": sorted(user_themes)},
            "notes": notes_a + notes_b + notes_c}
