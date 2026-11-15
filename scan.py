"""A look around this computer, only after the person says yes, only for the parts they pick.

Rules (kept in code, not in the prompt):
  * Nothing is read until the person picks what Jarvis may look at. Nothing is picked by default.
  * Only names and counts are read: program names, game names, how many pictures/videos/songs/code files.
    File contents, file names and paths are never stored. Nothing leaves the computer.
  * A scan only makes a list of findings. Nothing joins the profile until the person has seen the list and
    pressed save, and they can remove any line first. Each saved fact says it came from the scan.
  * Everything is bounded: entries read, depth, time. Links are never followed.
"""

import json
import os
import re
import time
from pathlib import Path

import computer

CATEGORIES = {
    "apps": {"label": "Programs", "help": "Names of programs in your Start Menu, only the ones Jarvis recognises (for example Spotify or Lightroom)."},
    "games": {"label": "Games", "help": "Names of games in your Steam, Epic and Riot folders."},
    "files": {"label": "What kinds of files you keep", "help": "How many pictures, videos, songs and code files are in your Documents, Pictures, Videos, Music and Downloads folders. Never their names or contents."},
    "look": {"label": "Light or dark", "help": "Whether Windows is set to light or dark mode."},
}
WEIGHT = 0.6
MAX_SECONDS = 15
MAX_ENTRIES = 8000
MAX_DEPTH = 2
MAX_GAMES = 25
MAX_APPS = 2000

# (text found in the program name, label to show, interests it suggests, work it suggests)
KNOWN_APPS = [
    ("league of legends", "League of Legends", ("league of legends", "gaming"), ()),
    ("riot client", "Riot Client", ("gaming",), ()),
    ("valorant", "Valorant", ("gaming",), ()),
    ("steam", "Steam", ("gaming",), ()),
    ("epic games launcher", "Epic Games Launcher", ("gaming",), ()),
    ("battle.net", "Battle.net", ("gaming",), ()),
    ("spotify", "Spotify", ("music",), ()),
    ("lightroom", "Lightroom", ("photography",), ("photographer",)),
    ("photoshop", "Photoshop", ("photography",), ()),
    ("capture one", "Capture One", ("photography",), ("photographer",)),
    ("darktable", "darktable", ("photography",), ()),
    ("davinci resolve", "DaVinci Resolve", ("video",), ()),
    ("premiere", "Premiere Pro", ("video",), ()),
    ("obs studio", "OBS Studio", ("video",), ()),
    ("visual studio code", "Visual Studio Code", ("coding",), ("developer",)),
    ("visual studio", "Visual Studio", ("coding",), ("developer",)),
    ("pycharm", "PyCharm", ("coding",), ("developer",)),
    ("android studio", "Android Studio", ("coding",), ("developer",)),
    ("intellij", "IntelliJ IDEA", ("coding",), ("developer",)),
    ("outlook", "Outlook", ("email",), ()),
    ("onenote", "OneNote", ("notes",), ()),
    ("obsidian", "Obsidian", ("notes", "writing"), ()),
    ("notion", "Notion", ("notes",), ()),
]
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".heic", ".raw", ".cr2", ".cr3", ".nef", ".arw", ".dng", ".tif", ".tiff"}
VIDEO_EXT = {".mp4", ".mkv", ".mov", ".avi", ".webm"}
AUDIO_EXT = {".mp3", ".flac", ".wav", ".m4a", ".ogg"}
CODE_EXT = {".py", ".js", ".ts", ".cs", ".cpp", ".c", ".java", ".dart", ".kt", ".rs", ".go", ".html", ".css"}
THRESHOLDS = {"images": 50, "videos": 15, "audio": 40, "code": 20}
FILE_PLACES = ("documents", "pictures", "videos", "music", "downloads")
_SKIP_GAMES = re.compile(r"redistributable|runtime|steamworks|vcredist|directx|proton|easyanticheat|launcher$", re.I)
_CONTROL = re.compile(r"[\x00-\x1f\x7f<>]")


def clean(text, limit=60):
    return " ".join(_CONTROL.sub(" ", str(text)).split())[:limit].strip()


# ---------- reading the computer (small, separate functions so tests can use temp folders) ----------
def parse_acf(text):
    """The game name in a Steam app manifest, or ''."""
    match = re.search(r'"name"\s+"([^"]{1,100})"', text)
    return match.group(1) if match else ""


def parse_library_paths(text):
    """Folders listed in Steam's libraryfolders.vdf."""
    return [m.replace("\\\\", "\\") for m in re.findall(r'"path"\s+"([^"]+)"', text)][:8]


def _read_small(path, limit=65536):
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            return f.read(limit)
    except OSError:
        return ""


def steam_games(steam_dirs):
    names = []
    seen_libs = []
    for base in steam_dirs:
        base = Path(base)
        libs = [base]
        vdf = base / "steamapps" / "libraryfolders.vdf"
        libs += [Path(p) for p in parse_library_paths(_read_small(vdf))]
        for lib in libs:
            if lib in seen_libs:
                continue
            seen_libs.append(lib)
            try:
                for entry in os.scandir(lib / "steamapps"):
                    if entry.name.startswith("appmanifest_") and entry.name.endswith(".acf") and entry.is_file(follow_symlinks=False):
                        name = parse_acf(_read_small(entry.path))
                        if name and not _SKIP_GAMES.search(name):
                            names.append(name)
            except OSError:
                continue
    return names


def epic_games(manifest_dir):
    names = []
    try:
        for entry in os.scandir(manifest_dir):
            if entry.name.endswith(".item") and entry.is_file(follow_symlinks=False):
                try:
                    data = json.loads(_read_small(entry.path, 262144))
                except ValueError:
                    continue
                name = data.get("DisplayName") if isinstance(data, dict) else None
                if isinstance(name, str) and name and not _SKIP_GAMES.search(name):
                    names.append(name)
    except OSError:
        pass
    return names


def riot_games(riot_dir):
    names = []
    try:
        for entry in os.scandir(riot_dir):
            if entry.is_dir(follow_symlinks=False) and entry.name.lower() != "riot client":
                names.append(entry.name)
    except OSError:
        pass
    return names


def start_menu_names(folders, deadline):
    names, seen = [], 0
    for folder in folders:
        for _root, _dirs, files in os.walk(folder):
            for f in files:
                seen += 1
                if f.lower().endswith(".lnk"):
                    names.append(f[:-4])
            if seen > MAX_APPS or time.monotonic() > deadline:
                return names
    return names


def count_kinds(places, deadline):
    """How many files of each kind are in these standard folders (two levels deep). No names are kept."""
    counts = {"images": 0, "videos": 0, "audio": 0, "code": 0}
    budget = [MAX_ENTRIES]

    def walk(folder, depth):
        if depth > MAX_DEPTH or budget[0] <= 0 or time.monotonic() > deadline:
            return
        try:
            with os.scandir(folder) as scan:
                for entry in scan:
                    budget[0] -= 1
                    if budget[0] <= 0:
                        return
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            if not entry.name.startswith(".") and entry.name not in ("node_modules", "AppData"):
                                walk(entry.path, depth + 1)
                            continue
                    except OSError:
                        continue
                    ext = os.path.splitext(entry.name)[1].lower()
                    for key, group in (("images", IMAGE_EXT), ("videos", VIDEO_EXT), ("audio", AUDIO_EXT), ("code", CODE_EXT)):
                        if ext in group:
                            counts[key] += 1
        except OSError:
            return

    for place in places:
        try:
            walk(computer.place_path(place), 0)
        except Exception:  # noqa: BLE001 - one unreadable folder must not stop the scan
            continue
    return counts


class SystemEnv:
    """The real computer. Tests give the scanner a fake with the same methods."""

    def start_menu_names(self, deadline):
        return start_menu_names([str(p) for p in computer.start_menu_dirs()], deadline)

    def games(self, deadline):
        steam = []
        try:
            import winreg  # Windows only
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
                steam.append(winreg.QueryValueEx(key, "SteamPath")[0])
        except Exception:  # noqa: BLE001
            pass
        for env in ("ProgramFiles(x86)", "ProgramFiles"):
            if os.environ.get(env):
                steam.append(os.path.join(os.environ[env], "Steam"))
        epic = os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), "Epic", "EpicGamesLauncher", "Data", "Manifests")
        return {"Steam": steam_games(steam), "Epic": epic_games(epic), "Riot": riot_games(r"C:\Riot Games")}

    def file_counts(self, deadline):
        return count_kinds(FILE_PLACES, deadline)

    def scheme(self):
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
                return "light" if winreg.QueryValueEx(key, "AppsUseLightTheme")[0] else "dark"
        except Exception:  # noqa: BLE001
            return ""


# ---------- findings ----------
def run(categories, env=None):
    """Returns a list of findings: {id, category, kind, value, detail}. Reads nothing that was not picked."""
    env = env or SystemEnv()
    picked = [c for c in CATEGORIES if c in (categories if isinstance(categories, (list, tuple, set)) else [])]
    deadline = time.monotonic() + MAX_SECONDS
    found = []

    def add(category, kind, value, detail):
        value = clean(value, 100)
        if value:
            found.append({"category": category, "kind": kind, "value": value, "detail": clean(detail, 110)})

    suggested = {}      # interest/work value -> [supporting names]

    def suggest(kind, value, supporter, category):
        entry = suggested.setdefault((kind, value), {"category": category, "by": []})
        if supporter not in entry["by"]:
            entry["by"].append(supporter)

    if "apps" in picked:
        try:
            names = [n.lower() for n in env.start_menu_names(deadline)]
        except Exception:  # noqa: BLE001
            names = []
        seen = set()
        for pattern, label, interests, work in KNOWN_APPS:
            if label in seen or not any(pattern in n for n in names):
                continue
            seen.add(label)
            add("apps", "app", label, "A program on this computer")
            for i in interests:
                suggest("interest", i, label, "apps")
            for w in work:
                suggest("work", w, label, "apps")
    if "games" in picked:
        try:
            libraries = env.games(deadline)
        except Exception:  # noqa: BLE001
            libraries = {}
        count, listed = 0, set()
        for library, names in libraries.items():
            for name in sorted(set(names), key=str.lower):
                if name.lower() in listed or count >= MAX_GAMES or _SKIP_GAMES.search(name):
                    continue
                listed.add(name.lower())
                count += 1
                add("games", "app", name, f"A game in your {library} library")
                if "league of legends" in name.lower():
                    suggest("interest", "league of legends", name, "games")
        if count:
            suggest("interest", "gaming", f"{count} game" + ("s" if count != 1 else ""), "games")
    if "files" in picked:
        try:
            counts = env.file_counts(deadline)
        except Exception:  # noqa: BLE001
            counts = {}
        rules = (("images", "interest", "photography", "pictures"), ("videos", "interest", "video", "videos"),
                 ("audio", "interest", "music", "songs"), ("code", "interest", "coding", "code files"))
        for key, kind, value, noun in rules:
            n = int(counts.get(key, 0) or 0)
            if n >= THRESHOLDS[key]:
                suggest(kind, value, f"about {n} {noun}", "files")
                if key == "code":
                    suggest("work", "developer", f"about {n} {noun}", "files")
    if "look" in picked:
        scheme = ""
        try:
            scheme = env.scheme()
        except Exception:  # noqa: BLE001
            pass
        if scheme in ("light", "dark"):
            add("look", "style", "scheme:" + scheme, f"Windows is set to {scheme} mode")
    for (kind, value), entry in suggested.items():
        add(entry["category"], kind, value, "Because of: " + ", ".join(entry["by"][:3]))
    # stable order and ids chosen here, never by the screen
    order = {c: i for i, c in enumerate(CATEGORIES)}
    found.sort(key=lambda f: (order[f["category"]], f["kind"] != "app", f["value"].lower()))
    for i, f in enumerate(found, 1):
        f["id"] = f"s{i}"
    return found
