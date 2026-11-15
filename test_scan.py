"""Tests for the consented look-around (scan.py, the review flow, profile commands, the server). Run with:  python test_scan.py

No Ollama, microphone or internet needed. The computer is replaced by fakes and temporary folders.
"""

import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import computer  # noqa: E402
import memory  # noqa: E402
import model_config  # noqa: E402
import module_host  # noqa: E402
import onboarding  # noqa: E402
import records  # noqa: E402
import scan  # noqa: E402
import service as service_module  # noqa: E402
import settings  # noqa: E402
import speech_text  # noqa: E402
import startup_check  # noqa: E402
import ui_spec  # noqa: E402
import userprofile  # noqa: E402
from events import EventBus  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from server import WebApprover, create_app  # noqa: E402
from service import JarvisService  # noqa: E402

work = Path(tempfile.mkdtemp(prefix="jarvis_scan_"))
os.chdir(work)
memory.MEMORY_FILE = str(work / "memory.json")
records.RECORDS_FILE = work / "records.jsonl"
model_config.MODELS_FILE = work / "models.json"
settings.SETTINGS_FILE = work / "settings.json"
speech_text.PRONUNCIATIONS_FILE = work / "pronunciations.json"
computer.CONFIG_FILE = work / "computer.json"
ui_spec.USER_DIR = work / "ui_user"
startup_check.run = lambda: []
service_module.remove_stale = lambda: []
service_module.conversation_learning.learn_from_exchange = lambda q, r: []

passed = failed = 0


def check(label, condition):
    global passed, failed
    if condition:
        passed += 1
        print("PASS", label)
    else:
        failed += 1
        print("FAIL", label)


class FakeEnv:
    """A computer with a League player's things on it. Records what was asked, so tests can see what was NOT read."""

    def __init__(self, **kw):
        self.asked = []
        self.programs = kw.get("programs", ["Spotify", "Steam", "League of Legends", "7-Zip", "Notepad", "My Secret Diary App"])
        self.library = kw.get("library", {"Steam": ["Counter-Strike 2", "Steamworks Common Redistributables", "Hades"], "Epic": ["Fortnite"], "Riot": ["League of Legends"]})
        self.counts = kw.get("counts", {"images": 120, "videos": 3, "audio": 400, "code": 25})
        self.mode = kw.get("mode", "dark")

    def start_menu_names(self, deadline):
        self.asked.append("apps"); return self.programs

    def games(self, deadline):
        self.asked.append("games"); return self.library

    def file_counts(self, deadline):
        self.asked.append("files"); return self.counts

    def scheme(self):
        self.asked.append("look"); return self.mode


def values(findings, category=None):
    return {(f["kind"], f["value"]) for f in findings if category is None or f["category"] == category}


# ---------- file readers ----------
check("acf: the game name is read", scan.parse_acf('"AppState"\n{\n\t"appid"\t\t"730"\n\t"name"\t\t"Counter-Strike 2"\n\t"installdir"\t"x"\n}') == "Counter-Strike 2")
check("acf: nothing found is empty", scan.parse_acf("junk") == "")
check("vdf: library folders are read", scan.parse_library_paths('"path"\t\t"D:\\\\Games\\\\Steam"\n"path" "E:\\\\Lib"') == ["D:\\Games\\Steam", "E:\\Lib"])
steam = work / "Steam"
(steam / "steamapps").mkdir(parents=True)
(steam / "steamapps" / "appmanifest_730.acf").write_text('"name" "Counter-Strike 2"')
(steam / "steamapps" / "appmanifest_228980.acf").write_text('"name" "Steamworks Common Redistributables"')
(steam / "steamapps" / "appmanifest_1.acf").write_text("broken")
check("steam: games are listed, helper packages and broken files are not", scan.steam_games([steam, steam]) == ["Counter-Strike 2"])
check("steam: a missing folder is fine", scan.steam_games([work / "nope"]) == [])
epic = work / "Manifests"
epic.mkdir()
(epic / "a.item").write_text(json.dumps({"DisplayName": "Fortnite", "InstallLocation": "C:\\secret"}))
(epic / "b.item").write_text("{ broken")
(epic / "c.item").write_text(json.dumps(["x"]))
check("epic: names only, damaged files skipped", scan.epic_games(epic) == ["Fortnite"])
riot = work / "Riot Games"
for d in ("League of Legends", "Riot Client", "VALORANT"):
    (riot / d).mkdir(parents=True)
(riot / "stray.txt").write_text("x")
check("riot: game folders, not the client or files", sorted(scan.riot_games(riot)) == ["League of Legends", "VALORANT"])
menu = work / "Start Menu" / "Programs"
(menu / "Spotify Folder").mkdir(parents=True)
(menu / "Spotify.lnk").write_text("x")
(menu / "Spotify Folder" / "Lightroom Classic.lnk").write_text("x")
(menu / "readme.txt").write_text("x")
import time as _t  # noqa: E402
check("start menu: shortcut names only", sorted(scan.start_menu_names([str(menu)], _t.monotonic() + 5)) == ["Lightroom Classic", "Spotify"])
PLACES = work / "places"
for p in computer.PLACES:
    (PLACES / p.capitalize()).mkdir(parents=True, exist_ok=True)
computer.place_path = lambda place: PLACES / place.capitalize()
pics = PLACES / "Pictures"
for i in range(60):
    (pics / f"holiday{i}.JPG").write_text("not read")
(pics / "sub" / "deeper" / "toodeep").mkdir(parents=True)
(pics / "sub" / "a.png").write_text("x")
(pics / "sub" / "deeper" / "toodeep" / "b.png").write_text("x")
for i in range(25):
    (PLACES / "Documents" / f"s{i}.py").write_text("print('secret')")
counts = scan.count_kinds(("pictures", "documents", "downloads"), _t.monotonic() + 5)
check("files: kinds are counted two levels deep, not deeper", counts["images"] == 61 and counts["code"] == 25 and counts["videos"] == 0)
check("files: a place that does not exist is fine", scan.count_kinds(("windows",), _t.monotonic() + 5)["images"] in range(0, 1000))
if os.name != "nt":
    try:
        (PLACES / "Music" / "link").symlink_to(pics, target_is_directory=True)
        check("files: links are not followed", scan.count_kinds(("music",), _t.monotonic() + 5)["images"] == 0)
    except OSError:
        pass

# ---------- findings ----------
check("nothing picked reads nothing", scan.run([], FakeEnv()) == [] and scan.run("apps", FakeEnv()) == [] and scan.run(None, FakeEnv()) == [])
for pick in ("apps", "games", "files", "look"):
    env = FakeEnv()
    scan.run([pick], env)
    check(f"consent: picking only {pick} reads only {pick}", env.asked == [pick])
env = FakeEnv()
scan.run(["bogus", "apps"], env)
check("consent: an unknown category is ignored", env.asked == ["apps"])
apps = scan.run(["apps"], FakeEnv())
check("apps: only recognised programs are listed, never the rest", values(apps, "apps") >= {("app", "Spotify"), ("app", "Steam"), ("app", "League of Legends")} and all("Notepad" not in f["value"] and "Secret" not in f["value"] and "7-Zip" not in f["value"] for f in apps))
check("apps: they suggest interests and say why", ("interest", "league of legends") in values(apps) and ("interest", "music") in values(apps) and any(f["value"] == "gaming" and "Steam" in f["detail"] for f in apps))
games = scan.run(["games"], FakeEnv())
check("games: names from every library", values(games, "games") >= {("app", "Counter-Strike 2"), ("app", "Hades"), ("app", "Fortnite")} and ("app", "Steamworks Common Redistributables") not in values(games))
check("games: League of Legends is found once", sum(f["value"] == "League of Legends" and f["kind"] == "app" for f in games) == 1 and ("interest", "league of legends") in values(games))
check("games: gaming is suggested with the count", any(f["value"] == "gaming" and "game" in f["detail"] for f in games))
many = scan.run(["games"], FakeEnv(library={"Steam": [f"Game {i}" for i in range(80)]}))
check("games: no more than the limit are listed", sum(f["kind"] == "app" for f in many) == scan.MAX_GAMES)
files = scan.run(["files"], FakeEnv())
check("files: thresholds turn counts into interests, with the count", values(files) == {("interest", "photography"), ("interest", "music"), ("interest", "coding"), ("work", "developer")} and any("120" in f["detail"] for f in files))
check("files: a few files suggest nothing", scan.run(["files"], FakeEnv(counts={"images": 5, "videos": 2, "audio": 1, "code": 0})) == [])
check("files: no file names or paths are in the findings", "holiday" not in json.dumps(scan.run(["files"], FakeEnv())) and "secret" not in json.dumps(files).lower())
look = scan.run(["look"], FakeEnv(mode="light"))
check("look: light or dark", values(look) == {("style", "scheme:light")} and scan.run(["look"], FakeEnv(mode="")) == [])
allf = scan.run(list(scan.CATEGORIES), FakeEnv())
check("ids are chosen here and are unique", len({f["id"] for f in allf}) == len(allf) and all(f["id"].startswith("s") for f in allf))
check("order is stable", [f["id"] for f in scan.run(list(scan.CATEGORIES), FakeEnv())] == [f["id"] for f in allf])
class Broken(FakeEnv):
    def start_menu_names(self, d): raise OSError("no")
    def games(self, d): raise RuntimeError("no")
    def file_counts(self, d): raise ValueError("no")
    def scheme(self): raise KeyError("no")
check("a broken computer gives an empty list, not a crash", scan.run(list(scan.CATEGORIES), Broken()) == [])
check("control characters and markup are cleaned", "<" not in scan.clean("a\x00<b>x</b>\n y", 20) and "\x00" not in scan.clean("a\x00b", 20) and "\n" not in scan.clean("a\nb", 20))

# ---------- the review flow (service) ----------
COUNTER = [0]


def make_service(env=None):
    COUNTER[0] += 1
    n = COUNTER[0]
    bus = EventBus()
    persona = {"name": "Jarvis", "tone": "friendly", "voice": {"provider": "none", "speed": 1.0}, "location": None}
    prof = userprofile.Profile(work / f"p{n}.json")
    svc = JarvisService(bus, persona=persona, invoke=lambda s: {"answer": "hi", "route": "chat", "pending": {}, "evidence": []},
                        approver=lambda a, d, t: False, save_persona_fn=lambda p: None,
                        modules_host=module_host.ModuleHost(HERE / "modules", work / f"mh{n}", fetch=lambda u, d: b"<rss/>"),
                        profile=prof, onboarding_file=work / f"o{n}.json")
    svc.scan_env = env or FakeEnv()
    svc.start()
    return svc, bus, prof


def replies(bus):
    return [e["data"]["text"] for e in bus.history(0) if e["type"] == "command.reply"]


svc, bus, prof = make_service()
info = svc.scan_info()
check("service: the categories come with plain-words help", [c["id"] for c in info["categories"]] == list(scan.CATEGORIES) and all(c["help"] for c in info["categories"]))
out = svc.scan_start(["apps", "games"])
check("service: a scan returns findings and saves nothing", out["ok"] and out["findings"] and prof.facts() == [])
check("service: the screen is told the scan finished", any(e["type"] == "scan.done" and e["data"]["count"] == len(out["findings"]) for e in bus.history(0)))
keep = [f["id"] for f in out["findings"] if f["value"] not in ("Hades", "Spotify")]
res = svc.scan_commit(keep)
saved = {(f["kind"], f["value"]): f for f in prof.facts()}
check("commit: kept findings are saved", res["added"] == len(keep) and ("app", "League of Legends") in saved and ("interest", "gaming") in saved)
check("commit: removed findings are not saved", ("app", "Hades") not in saved and ("app", "Spotify") not in saved)
check("commit: each fact says it came from the look-around, with a lower weight", all(f["sources"][0].startswith("scan:") and f["weight"] == scan.WEIGHT for f in prof.facts()))
check("commit: each fact keeps its reason", saved[("interest", "gaming")]["note"].startswith("Because of"))
check("commit: nothing left to commit twice", svc.scan_commit(keep)["added"] == 0)
svc.scan_start(["apps"])
res = svc.scan_commit(["s1", "evil-id", "s999", 5, None])
check("commit: only ids from the last scan count", res["added"] == 1)
svc.scan_start(["apps"])
res = svc.scan_commit({"keep": "everything"})
check("commit: a bad list saves nothing", res["added"] == 0)
svc.scan_start(["games"])
svc.scan_cancel()
check("cancel: findings are discarded", svc.scan_commit(["s1"])["added"] == 0)
check("saved facts merge with ones the person stated", prof.add("interest", "gaming", "stated")[0] and (lambda f: "stated" in f["sources"] and any(x.startswith("scan:") for x in f["sources"]))(next(f for f in prof.facts() if f["value"] == "gaming")))

# the layout uses what was found
sv2, _, prof2 = make_service()
sv2.scan_commit([f["id"] for f in sv2.scan_start(["apps", "games", "look"])["findings"]])
pv = sv2.setup_previews(0, {})
check("setup: a League player gets League news from the scan alone", all(any(m["family"] == "league-news" for m in p["modules"]) for p in pv["previews"]))
sv3, _, prof3 = make_service(FakeEnv(mode="light", programs=["Lightroom Classic"], library={}, counts={}))
sv3.scan_commit([f["id"] for f in sv3.scan_start(["apps", "look"])["findings"]])
check("setup: a photographer's apps and light mode suggest photos and a light look", any(m["family"] == "photos" for p in sv3.setup_previews(0, {})["previews"] for m in p["modules"]) and any(p["theme"] in ("studio", "sky") for p in sv3.setup_previews(0, {})["previews"]))

# ---------- commands ----------
svc.handle("my profile")
text = replies(bus)[-1]
check("command: 'my profile' lists facts with ids and where they came from", "League of Legends" in text and "look-around" in text and " f" in text)
svc.handle("forget fact f9999")
check("command: an unknown fact is explained", "do not have a fact" in replies(bus)[-1])
fid = next(f["id"] for f in prof.facts() if f["value"] == "Steam")
svc.handle(f"forget fact {fid}")
check("command: forgetting one fact removes it", "Forgot 'Steam'" in replies(bus)[-1] and all(f["value"] != "Steam" for f in prof.facts()))
svc.handle("forget scan")
check("command: 'forget scan' removes what the look-around added", all(not any(s.startswith("scan:") for s in f["sources"]) for f in prof.facts()) and "Forgot" in replies(bus)[-1])
svc.handle("forget scan")
check("command: forgetting again is harmless", "nothing" in replies(bus)[-1].lower())
left = [f["value"] for f in prof.facts()]
check("command: facts the person stated survive 'forget scan'", "gaming" in left)
svc.handle("scan")
check("command: 'scan' opens the look-around on the screen", any(e["type"] == "scan.open" for e in bus.history(0)))
empty, _, _ = make_service()
empty.handle("what do you know about me")
check("command: an empty profile points to setup and scan", "setup" in " ".join(replies(empty.bus)).lower() and "scan" in " ".join(replies(empty.bus)).lower())

# ---------- the server ----------
TOKEN, PORT = "t" * 20, 8767
AUTH = {"host": f"127.0.0.1:{PORT}", "x-jarvis-token": TOKEN}
sv5, bus5, prof5 = make_service()
client = TestClient(create_app(sv5, WebApprover(bus5, timeout=1.0), TOKEN, PORT))
for method, path in (("get", "/api/scan"), ("post", "/api/scan/start"), ("post", "/api/scan/commit"), ("post", "/api/scan/cancel")):
    check(f"server: {path} needs the token", getattr(client, method)(path, headers={"host": AUTH["host"]}).status_code == 401)
check("server: categories", client.get("/api/scan", headers=AUTH).json()["categories"][0]["id"] == "apps")
r = client.post("/api/scan/start", headers=AUTH, content=json.dumps({"categories": ["apps", 5, "bogus"]}))
check("server: start returns findings", r.status_code == 200 and r.json()["findings"])
check("server: nothing is saved by a scan", prof5.facts() == [])
r = client.post("/api/scan/commit", headers=AUTH, content=json.dumps({"keep": ["s1"], "facts": [{"kind": "interest", "value": "injected"}], "value": "x"}))
check("server: commit saves by id only, ignoring any text sent", r.json()["added"] == 1 and all(f["value"] != "injected" for f in prof5.facts()))
check("server: bad JSON is refused", client.post("/api/scan/start", headers=AUTH, content="x").status_code == 400)
check("server: cancel works", client.post("/api/scan/cancel", headers=AUTH).json()["ok"])
r = client.post("/api/scan/start", headers=AUTH, content=json.dumps({"categories": "apps"}))
check("server: a non-list is treated as nothing picked", r.status_code == 200 and r.json()["findings"] == [])

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
