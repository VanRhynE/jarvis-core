"""Computer control: a few safe things Jarvis may do on this PC.

It can create a folder in an allowed place, open an allowed folder, start a program from
the person's approved list, and open a web site from the approved list. Nothing else.

Rules (kept in code, not in the prompt):
  * There is no delete, no rename, no typing keys, no running commands. Starting a program
    never passes arguments and never goes through a shell.
  * Folders can only be created directly inside Desktop, Documents or Downloads (and other
    standard folders only if the person adds them). A name is one plain name: no slashes,
    no '..', no reserved Windows names. An existing folder is never changed.
  * A program can only be started if the person added it to the approved list, with typed
    confirmation. It has to be a Start Menu shortcut or a program in Program Files, and
    never a shell, script host, editor of the registry or similar.
  * A web address must be https and its site must be on the approved list.
  * Each capability is allow, ask or never. Making something stricter happens at once;
    making it looser needs the person's approval. Damaged settings mean the strict defaults.
  * The model never decides any of this; it can only ask. Every result is plain text.
"""

import json
import os
import re
import sys
import tempfile
import threading
import webbrowser
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import urlparse

CONFIG_FILE = Path("computer.json")

LEVELS = ("allow", "ask", "never")
CAPABILITIES = {"create folder": "create_folder", "open folder": "open_folder", "open site": "open_site"}
PLACES = ("desktop", "documents", "downloads", "pictures", "videos", "music")
PLACE_LABEL = {p: p.capitalize() for p in PLACES}
MAX_NAME = 60
MAX_URL = 300
MAX_APPS = 30
MAX_SITES = 20

DEFAULT_CONFIG = {
    "levels": {"create_folder": "ask", "open_folder": "allow", "open_site": "ask"},
    "places": ["desktop", "documents", "downloads"],
    "sites": ["youtube.com", "twitch.tv", "op.gg", "leagueoflegends.com", "spotify.com"],
    "apps": {},
}

SITE_NAMES = {"youtube": "youtube.com", "twitch": "twitch.tv", "opgg": "op.gg", "op.gg": "op.gg",
              "spotify": "spotify.com", "league of legends website": "leagueoflegends.com"}

RESERVED = re.compile(r"^(con|prn|aux|nul|com[1-9]|lpt[1-9])(\..*)?$", re.IGNORECASE)
BAD_NAME_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
APP_NAME = re.compile(r"^[a-z0-9][a-z0-9 '&.+-]{0,39}$")
HOST = re.compile(r"^(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$")
BLOCKED_APP_WORDS = ("powershell", "command prompt", "cmd", "terminal", "regedit", "registry", "python", "wsl",
                     "bash", "script", "installer", "uninstall", "setup", "task scheduler", "services",
                     "remote desktop", "mshta", "rundll", "certutil", "msiexec", "wscript", "cscript", "pwsh")

KNOWN_FOLDER_GUIDS = {
    "desktop": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641",
    "documents": "FDD39AD0-238F-46AF-ADB4-6C85480369C7",
    "downloads": "374DE290-123F-4565-9164-39C4925E467B",
    "pictures": "33E28130-4E1E-4676-835A-98395C3BC3BB",
    "videos": "18989B1D-99B5-455B-841C-AB7C74E4DDFC",
    "music": "4BD8D571-6D19-48D3-BE97-422220080E43",
}

_lock = threading.Lock()


# ---------- the parts that touch the real computer (replaced in tests) ----------
def _known_folder(place):
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        import uuid
        from ctypes import wintypes

        class GUID(ctypes.Structure):
            _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                        ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

        g = uuid.UUID(KNOWN_FOLDER_GUIDS[place])
        guid = GUID(g.time_low, g.time_mid, g.time_hi_version, (ctypes.c_ubyte * 8)(*g.bytes[8:]))
        pointer = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(pointer)) != 0:
            return None
        path = pointer.value
        ctypes.windll.ole32.CoTaskMemFree(pointer)
        return path
    except Exception:  # noqa: BLE001
        return None


def place_path(place: str) -> Path:
    found = _known_folder(place)
    return Path(found) if found else Path.home() / PLACE_LABEL[place]


def start_file(path: str) -> None:
    if sys.platform != "win32":
        raise OSError("Starting programs only works on Windows.")
    os.startfile(path)  # noqa: S606 - a path only, never a command line


def open_url(url: str) -> None:
    if not webbrowser.open(url):
        raise OSError("No web browser could be opened.")


def start_menu_dirs():
    out = []
    for var in ("ProgramData", "APPDATA"):
        base = os.environ.get(var)
        if base:
            out.append(Path(base) / "Microsoft" / "Windows" / "Start Menu" / "Programs")
    return out


def app_roots():
    out = list(start_menu_dirs())
    for var in ("ProgramFiles", "ProgramFiles(x86)"):
        if os.environ.get(var):
            out.append(Path(os.environ[var]))
    if os.environ.get("LOCALAPPDATA"):
        out.append(Path(os.environ["LOCALAPPDATA"]) / "Programs")
    return out


# ---------- settings ----------
def _strict_copy():
    return json.loads(json.dumps(DEFAULT_CONFIG))


def _clean(data):
    """Rebuilds the settings from whatever is on disk, never looser than the file says."""
    cfg = _strict_copy()
    if not isinstance(data, dict):
        return cfg
    levels = data.get("levels")
    if isinstance(levels, dict):
        for key in cfg["levels"]:
            if levels.get(key) in LEVELS:
                cfg["levels"][key] = levels[key]
    places = data.get("places")
    if isinstance(places, list):
        cfg["places"] = [p for p in dict.fromkeys(places) if p in PLACES]
    sites = data.get("sites")
    if isinstance(sites, list):
        cfg["sites"] = [s for s in dict.fromkeys(sites) if isinstance(s, str) and HOST.match(s)][:MAX_SITES]
    apps = data.get("apps")
    if isinstance(apps, dict):
        for name, entry in list(apps.items())[:MAX_APPS]:
            if (isinstance(name, str) and APP_NAME.match(name) and isinstance(entry, dict)
                    and isinstance(entry.get("path"), str) and entry.get("level") in LEVELS):
                cfg["apps"][name] = {"path": entry["path"], "label": str(entry.get("label") or name)[:60],
                                     "level": entry["level"]}
    return cfg


def load() -> dict:
    try:
        return _clean(json.loads(CONFIG_FILE.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return _strict_copy()


def save(cfg: dict) -> None:
    cfg = _clean(cfg)
    fd, tmp = tempfile.mkstemp(dir=str(CONFIG_FILE.resolve().parent), prefix=".computer-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
        os.replace(tmp, CONFIG_FILE)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass


# ---------- checking things ----------
def safe_name(name):
    """Returns (clean name, None) or (None, why not)."""
    if not isinstance(name, str):
        return None, "A folder needs a name."
    name = name.strip().strip("\"'").strip()
    if not name:
        return None, "A folder needs a name."
    if len(name) > MAX_NAME:
        return None, f"That name is too long (the limit is {MAX_NAME} characters)."
    if BAD_NAME_CHARS.search(name):
        return None, "A folder name cannot contain slashes, colons or other special characters."
    if name in (".", "..") or name.endswith((" ", ".")) or set(name) <= {"."}:
        return None, "That is not a usable folder name."
    if RESERVED.match(name):
        return None, "Windows does not allow that name."
    return name, None


def check_url(url):
    """Returns (clean url, host, None) or (None, None, why not). Does not look at the approved list."""
    if not isinstance(url, str) or not url.strip() or len(url.strip()) > MAX_URL or re.search(r"\s|[\x00-\x1f]", url.strip()):
        return None, None, "That is not a usable web address."
    parsed = urlparse(url.strip())
    if parsed.scheme != "https":
        return None, None, "I only open https addresses."
    if parsed.username or parsed.password:
        return None, None, "Addresses with a name or password in them are refused."
    try:
        port = parsed.port
    except ValueError:
        return None, None, "That is not a usable web address."
    if port not in (None, 443):
        return None, None, "Addresses with a port number are refused."
    host = (parsed.hostname or "").lower()
    if not HOST.match(host):
        return None, None, "That is not a plain web site name."
    return url.strip(), host, None


def host_allowed(host, sites):
    return any(host == s or host.endswith("." + s) for s in sites)


def app_path_ok(path):
    """Is this a Start Menu shortcut or a program in an installation folder, and not something dangerous?"""
    try:
        p = Path(path)
    except (TypeError, ValueError):
        return False, "That is not a usable path."
    if p.suffix.lower() not in (".lnk", ".exe"):
        return False, "Only shortcuts and programs can be added."
    stem = p.stem.lower()
    if any(re.search(rf"\b{re.escape(w)}\b", stem) for w in BLOCKED_APP_WORDS):
        return False, "That kind of program is never started by Jarvis."
    try:
        real = p.resolve()
    except OSError:
        return False, "I could not find that program."
    if not real.is_file():
        return False, "I could not find that program."
    for root in app_roots():
        try:
            real.relative_to(root.resolve())
            return True, None
        except (ValueError, OSError):
            continue
    return False, "That program is not in the Start menu or an installation folder."


def normalise_app(name):
    name = re.sub(r"\s+", " ", str(name).lower().replace("_", " ")).strip(" .!?\"'")
    name = re.sub(r"^(?:the|my)\s+", "", name)
    return name


def find_app(name, cfg=None):
    """Returns (registered name, None) or (None, why not)."""
    cfg = cfg or load()
    wanted = normalise_app(name)
    if wanted in cfg["apps"]:
        return wanted, None
    words = wanted.split()
    if not words:
        return None, "Which program?"
    matches = [n for n in cfg["apps"] if all(w in n.split() or n.startswith(w) for w in words)]
    if len(matches) == 1:
        return matches[0], None
    if len(matches) > 1:
        return None, "That could be " + " or ".join(matches) + ". Which one?"
    return None, f"{wanted} is not on my approved list."


def discover(name, limit=5):
    """Start Menu shortcuts whose name contains every word of the name."""
    words = normalise_app(name).split()
    if not words:
        return []
    found = []
    for base in start_menu_dirs():
        if not base.is_dir():
            continue
        try:
            for path in sorted(base.rglob("*.lnk")):
                stem = path.stem.lower()
                if all(w in stem for w in words) and app_path_ok(str(path))[0]:
                    found.append(path)
        except OSError:
            continue
    seen, out = set(), []
    for path in found:
        key = path.stem.lower()
        if key not in seen:
            seen.add(key)
            out.append(path)
    return out[:limit]


# ---------- plans ----------
def make_plan(kind, args):
    """Returns (plan, None) or (None, a plain message). Checks the shape only, not permission."""
    cfg = load()
    if kind == "create_folder":
        place = str(args.get("place") or "desktop").lower()
        if place not in PLACES:
            return None, f"I can only use these places: {', '.join(PLACES)}."
        name, problem = safe_name(args.get("name"))
        if problem:
            return None, problem
        return {"kind": kind, "place": place, "name": name}, None
    if kind == "open_folder":
        place = str(args.get("place") or "").lower()
        if place not in PLACES:
            return None, f"I can only open these places: {', '.join(PLACES)}."
        return {"kind": kind, "place": place}, None
    if kind == "launch_app":
        app, problem = find_app(args.get("app", ""), cfg)
        if problem:
            return None, problem
        return {"kind": kind, "app": app}, None
    if kind == "open_site":
        url = args.get("url")
        if not url and args.get("site"):
            host = SITE_NAMES.get(str(args["site"]).lower().strip(), str(args["site"]).lower().strip())
            url = f"https://{host}"
        clean, host, problem = check_url(url)
        if problem:
            return None, problem
        return {"kind": kind, "url": clean, "host": host}, None
    return None, "I cannot do that."


def check(plan):
    """Returns (verdict, why): 'allow', 'ask' or 'deny'."""
    cfg = load()
    kind = plan.get("kind")
    if kind in ("create_folder", "open_folder"):
        if plan.get("place") not in cfg["places"]:
            return "deny", f"The {PLACE_LABEL.get(plan.get('place'), 'that')} folder is not on the list of places I may use. Say 'allow place {plan.get('place')}' to add it."
        level = cfg["levels"][kind]
    elif kind == "open_site":
        _, host, problem = check_url(plan.get("url"))   # the address decides, never what the plan says about it
        if problem:
            return "deny", problem
        if not host_allowed(host, cfg["sites"]):
            return "deny", f"{host} is not on my list of sites. Say 'allow site {host}' to add it."
        level = cfg["levels"]["open_site"]
    elif kind == "launch_app":
        entry = cfg["apps"].get(plan.get("app"))
        if not entry:
            return "deny", "That program is not on my approved list."
        level = entry["level"]
    else:
        return "deny", "I cannot do that."
    if level == "never":
        return "deny", "Your settings do not allow that."
    return ("ask" if level == "ask" else "allow"), ""


def describe(plan):
    kind = plan.get("kind")
    if kind == "create_folder":
        return f"create a folder called {plan['name']} on the {PLACE_LABEL[plan['place']]}" if plan["place"] == "desktop" else \
            f"create a folder called {plan['name']} in {PLACE_LABEL[plan['place']]}"
    if kind == "open_folder":
        return f"open the {PLACE_LABEL[plan['place']]} folder"
    if kind == "launch_app":
        entry = load()["apps"].get(plan["app"], {})
        return f"start {entry.get('label', plan['app'])}"
    if kind == "open_site":
        return f"open {check_url(plan.get('url'))[1] or 'a web page'} in your browser"
    return "do that"


def action_word(plan):
    return plan.get("kind", "do").replace("_", " ")


def target_label(plan):
    kind = plan.get("kind")
    if kind == "create_folder":
        return f"{plan['name']} in {PLACE_LABEL[plan['place']]}"
    if kind == "open_folder":
        return PLACE_LABEL[plan["place"]]
    if kind == "launch_app":
        return load()["apps"].get(plan["app"], {}).get("label", plan["app"])
    if kind == "open_site":
        return check_url(plan.get("url"))[1] or ""
    return ""


def execute(plan):
    """Does it. Checks everything again, so a changed setting or a hand-made plan cannot slip through."""
    verdict, why = check(plan)
    if verdict == "deny":
        return f"I did not do that. {why}"
    kind = plan["kind"]
    try:
        if kind == "create_folder":
            name, problem = safe_name(plan.get("name"))
            if problem:
                return f"I did not do that. {problem}"
            root = Path(os.path.realpath(place_path(plan["place"])))
            if not root.is_dir():
                return f"I could not find your {PLACE_LABEL[plan['place']]} folder."
            target = root / name
            if target.parent != root:
                return "I did not do that. That name is not allowed."
            try:
                os.mkdir(target)
            except FileExistsError:
                return f"There is already something called {name} in {PLACE_LABEL[plan['place']]}, so I left it alone."
            return f"Done. I created the folder {name} in {PLACE_LABEL[plan['place']]}."
        if kind == "open_folder":
            root = place_path(plan["place"])
            if not Path(root).is_dir():
                return f"I could not find your {PLACE_LABEL[plan['place']]} folder."
            start_file(str(root))
            return f"Okay, I opened {PLACE_LABEL[plan['place']]}."
        if kind == "launch_app":
            entry = load()["apps"].get(plan["app"])
            ok, why = app_path_ok(entry["path"])
            if not ok:
                return f"I did not start it. {why} Say 'add app {plan['app']}' to add it again."
            start_file(entry["path"])
            return f"Okay, I asked Windows to start {entry['label']}. It may take a moment."
        if kind == "open_site":
            clean, host, problem = check_url(plan.get("url"))
            if problem:
                return f"I did not open it. {problem}"
            open_url(clean)
            return f"Okay, I opened {host} in your browser."
    except OSError as error:
        return f"That did not work ({error})."
    return "I cannot do that."


# ---------- changing the settings ----------
def set_level(key, level):
    """key: 'create folder', 'open folder', 'open site' or 'app <name>'. Returns (message, loosens)."""
    if level not in LEVELS:
        return f"Use: computer: <what> = {' / '.join(LEVELS)}", False
    cfg = load()
    rank = {"never": 0, "ask": 1, "allow": 2}
    if key in CAPABILITIES:
        name = CAPABILITIES[key]
        loosens = rank[level] > rank[cfg["levels"][name]]
        return (name, level), loosens
    if key.startswith("app "):
        app, problem = find_app(key[4:], cfg)
        if problem:
            return problem, False
        loosens = rank[level] > rank[cfg["apps"][app]["level"]]
        return ("app:" + app, level), loosens
    return "I can set: create folder, open folder, open site, or app <name>.", False


def apply_level(target, level):
    with _lock:
        cfg = load()
        if target.startswith("app:"):
            cfg["apps"][target[4:]]["level"] = level
            label = cfg["apps"][target[4:]]["label"]
        else:
            cfg["levels"][target] = level
            label = target.replace("_", " ")
        save(cfg)
    return f"Okay, {label} is now set to {level}."


def add_app(name, path):
    with _lock:
        cfg = load()
        key = normalise_app(name)
        if not APP_NAME.match(key):
            return "That is not a usable name for a program."
        ok, why = app_path_ok(path)
        if not ok:
            return why
        if len(cfg["apps"]) >= MAX_APPS and key not in cfg["apps"]:
            return "The approved list is full. Remove one first."
        cfg["apps"][key] = {"path": str(path), "label": Path(path).stem, "level": "ask"}
        save(cfg)
    return f"Okay, {Path(path).stem} is on my approved list. I will ask each time. Say 'computer: app {key} = allow' if you want me to just start it."


def remove_app(name):
    with _lock:
        cfg = load()
        app, problem = find_app(name, cfg)
        if problem:
            return problem
        label = cfg["apps"].pop(app)["label"]
        save(cfg)
    return f"Okay, I removed {label} from my approved list."


def set_place(place, on):
    with _lock:
        cfg = load()
        if place not in PLACES:
            return f"I can only use these places: {', '.join(PLACES)}."
        if on and place not in cfg["places"]:
            cfg["places"].append(place)
        if not on and place in cfg["places"]:
            cfg["places"].remove(place)
        save(cfg)
    return f"Okay, I {'may now' if on else 'may no longer'} use the {PLACE_LABEL[place]} folder."


def set_site(host, on):
    with _lock:
        cfg = load()
        host = host.lower().strip()
        if not HOST.match(host):
            return "That is not a plain web site name, like op.gg or youtube.com."
        if on:
            if host not in cfg["sites"]:
                if len(cfg["sites"]) >= MAX_SITES:
                    return "The list of sites is full. Remove one first."
                cfg["sites"].append(host)
        else:
            cfg["sites"] = [s for s in cfg["sites"] if s != host]
        save(cfg)
    return f"Okay, I {'may now' if on else 'may no longer'} open {host}."


def describe_settings():
    cfg = load()
    lines = [f"create folder: {cfg['levels']['create_folder']}", f"open folder: {cfg['levels']['open_folder']}",
             f"open site: {cfg['levels']['open_site']}",
             "places: " + (", ".join(cfg["places"]) or "none"),
             "sites: " + (", ".join(cfg["sites"]) or "none")]
    if cfg["apps"]:
        lines += [f"app {name}: {entry['level']}" for name, entry in cfg["apps"].items()]
    else:
        lines.append("apps: none yet. Say 'add app league of legends' to add one.")
    return "\n".join(lines)


# ---------- understanding what the person said ----------
@dataclass
class Intent:
    kind: str                       # 'reply' (just words), 'plan' (an action), 'change' (needs approval)
    text: str = ""
    plan: Optional[dict] = None
    action: str = ""
    device: str = ""
    question: str = ""
    typed_only: bool = False
    apply: Optional[Callable] = field(default=None, repr=False)


PLACE_WORDS = "|".join(PLACES)
STRONG_LAUNCH = r"(?:launch|boot up|fire up|start up)"


def interpret(text):
    """Turns a plain request into an Intent, or None if it is not about the computer."""
    raw = text.strip()
    lowered = re.sub(r"\s+", " ", raw.lower().strip(" .!?"))
    if not lowered:
        return None

    if lowered in ("computer", "computer permissions", "computer settings"):
        return Intent("reply", describe_settings())
    if lowered in ("my apps", "apps", "approved apps", "list apps", "what apps can you start"):
        cfg = load()
        if not cfg["apps"]:
            return Intent("reply", "I have no programs on my approved list yet. Say 'add app league of legends' to add one.")
        return Intent("reply", "Programs I may start: " + ", ".join(f"{e['label']} ({e['level']})" for e in cfg["apps"].values()) + ".")

    match = re.match(r"^add app (.+)$", lowered)
    if match:
        wanted = match.group(1)
        found = discover(wanted)
        if not found:
            return Intent("reply", f"I could not find a program called {wanted} in your Start menu. Check how it is written there and try again.")
        if len(found) > 1:
            return Intent("reply", "I found several: " + ", ".join(p.stem for p in found) + ". Say 'add app' and the full name of the one you mean.")
        path = found[0]
        exact = normalise_app(path.stem)
        return Intent("change", action="add app", device=path.stem, typed_only=True,
                      question=f"Add {path.stem} to the programs I may start? It is at {path}. I will ask each time. Type confirm to allow it.",
                      apply=lambda p=path, e=exact: add_app(e, str(p)))
    match = re.match(r"^(?:remove|forget) app (.+)$", lowered)
    if match:
        return Intent("reply", remove_app(match.group(1)))

    match = re.match(r"^computer:\s*(.+?)\s*=\s*(\w+)$", lowered)
    if match:
        result, loosens = set_level(match.group(1), match.group(2))
        if isinstance(result, str):
            return Intent("reply", result)
        target, level = result
        if not loosens:
            return Intent("reply", apply_level(target, level))
        label = target[4:] if target.startswith("app:") else target.replace("_", " ")
        question = (f"Let me use '{label}' without asking each time?" if level == "allow"
                    else f"Change '{label}' to {level}?")
        return Intent("change", action="allow more", device=label, question=question,
                      apply=lambda t=target, l=level: apply_level(t, l))
    match = re.match(r"^allow place (\w+)$", lowered)
    if match:
        place = match.group(1)
        if place not in PLACES:
            return Intent("reply", f"I can only use these places: {', '.join(PLACES)}.")
        return Intent("change", action="allow place", device=PLACE_LABEL[place],
                      question=f"Let me create and open things in your {PLACE_LABEL[place]} folder?",
                      apply=lambda p=place: set_place(p, True))
    match = re.match(r"^(?:remove|stop using) place (\w+)$", lowered)
    if match:
        return Intent("reply", set_place(match.group(1), False))
    match = re.match(r"^allow site (\S+)$", lowered)
    if match:
        host = match.group(1)
        if not HOST.match(host):
            return Intent("reply", "That is not a plain web site name, like op.gg or youtube.com.")
        return Intent("change", action="allow site", device=host, question=f"Let me open {host} in your browser?",
                      apply=lambda h=host: set_site(h, True))
    match = re.match(r"^(?:remove|stop opening) site (\S+)$", lowered)
    if match:
        return Intent("reply", set_site(match.group(1), False))

    # ----- things to do -----
    match = re.match(rf"^(?:(?:please|can you|could you) )*(?:create|make|add|new) (?:a |an |new )*folder"
                     rf"(?: (?:called|named))?\s+(.+?)(?: (?:on|in|into) (?:my |the )?({PLACE_WORDS})(?: folder)?)?$", lowered)
    if match:
        original = re.search(r"folder(?: (?:called|named))?\s+(.+?)(?:\s+(?:on|in|into)\s+(?:my |the )?(?:" + PLACE_WORDS + r")(?: folder)?)?\s*[.!?]*$",
                             raw, re.IGNORECASE)
        name = (original.group(1) if original else match.group(1)).strip()
        if name.lower().startswith("for "):
            return None
        plan, problem = make_plan("create_folder", {"place": match.group(2) or "desktop", "name": name})
        return Intent("plan", plan=plan) if plan else Intent("reply", problem)
    match = re.match(rf"^(?:(?:please|can you|could you) )*(?:open|show) (?:me )?(?:my |the )?({PLACE_WORDS})(?: folder)?$", lowered)
    if match:
        plan, problem = make_plan("open_folder", {"place": match.group(1)})
        return Intent("plan", plan=plan) if plan else Intent("reply", problem)
    url = re.search(r"https://\S+", raw)
    match = re.match(r"^(?:(?:please|can you|could you) )*(?:open|go to|show me|take me to) (?:the )?(.+)$", lowered)
    if match and re.search(r"\bhttp://\S+", raw):
        return Intent("reply", "I only open https addresses.")
    if match and (url or match.group(1) in SITE_NAMES or HOST.match(match.group(1).replace(" ", ""))):
        if url:
            plan, problem = make_plan("open_site", {"url": url.group(0).rstrip(".,!?)")})
        else:
            plan, problem = make_plan("open_site", {"site": match.group(1).replace(" ", "") if HOST.match(match.group(1).replace(" ", "")) else match.group(1)})
        if plan or problem:
            return Intent("plan", plan=plan) if plan else Intent("reply", problem)
    match = re.match(rf"^(?:(?:please|can you|could you) )*(?:(?:{STRONG_LAUNCH})|start|open|run) (?:up )?(?:my |the )?(.+?)(?: for me)?$", lowered)
    if match:
        wanted = match.group(1)
        strong = bool(re.match(rf"^(?:(?:please|can you|could you) )*{STRONG_LAUNCH}", lowered))
        app, problem = find_app(wanted)
        if app:
            return Intent("plan", plan={"kind": "launch_app", "app": app})
        if strong and "approved list" in (problem or ""):
            return Intent("reply", f"I do not have {normalise_app(wanted)} on my approved list yet. Say 'add app {normalise_app(wanted)}' and I will look for it.")
        if problem and not problem.endswith("approved list."):
            return Intent("reply", problem)
    return None


# ---------- the agent's tool ----------
def tool_description():
    cfg = load()
    apps = ", ".join(e["label"] for e in cfg["apps"].values()) or "none yet"
    return ("Do something on the user's computer. Only these things are possible: create a folder in an allowed place "
            "(action create_folder, with place and name), open an allowed folder (open_folder, with place), start an "
            "approved program (launch_app, with app), open an approved web site (open_site, with url or site). "
            f"Places: {', '.join(cfg['places']) or 'none'}. Approved programs: {apps}. "
            f"Approved sites: {', '.join(cfg['sites']) or 'none'}. Nothing can be deleted or changed. "
            "The user's settings decide whether it happens, is refused, or needs their approval first.")


def tool_parameters():
    return {"type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["create_folder", "open_folder", "launch_app", "open_site"]},
                "place": {"type": "string", "enum": list(PLACES), "description": "For create_folder and open_folder"},
                "name": {"type": "string", "description": "The folder name, for create_folder"},
                "app": {"type": "string", "description": "The program, for launch_app"},
                "url": {"type": "string", "description": "A full https address, for open_site"},
                "site": {"type": "string", "description": "A site name such as youtube, for open_site"},
            },
            "required": ["action"]}


def run_tool(args):
    """For the agent. Returns {'text', 'ok', 'evidence', 'pending'}."""
    plan, problem = make_plan(args.get("action", ""), args)
    if plan is None:
        return {"text": problem, "ok": False, "evidence": {"action": args.get("action")}, "pending": {}}
    verdict, why = check(plan)
    evidence = {"action": plan["kind"], "verdict": verdict}
    if verdict == "deny":
        return {"text": f"Refused: {why}", "ok": False, "evidence": evidence, "pending": {}}
    if verdict == "ask":
        return {"text": "The user has been asked to approve this. Say nothing more about it.", "ok": True,
                "evidence": evidence,
                "pending": {"action": action_word(plan), "device": target_label(plan), "plan": plan,
                            "question": f"Do you want me to {describe(plan)}?"}}
    text = execute(plan)
    return {"text": text, "ok": not text.startswith(("I did not", "That did not", "I could not")), "evidence": evidence, "pending": {}}
