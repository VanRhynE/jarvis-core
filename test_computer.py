"""Tests for computer control. Run with:  python test_computer.py

Nothing real is touched: folders, programs, the browser and the Start menu are all replaced by
temporary folders and fakes. No Ollama, microphone or internet needed.
"""

import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import computer  # noqa: E402

work = Path(tempfile.mkdtemp(prefix="jarvis_computer_"))
os.chdir(work)
computer.CONFIG_FILE = work / "computer.json"

PLACES = work / "places"
for p in computer.PLACES:
    (PLACES / p.capitalize()).mkdir(parents=True)
computer.place_path = lambda place: PLACES / place.capitalize()

START = work / "start" / "Programs"
PF = work / "pf"
for rel in ("Riot Games/League of Legends.lnk", "Spotify.lnk", "Steam/Steam.lnk", "Windows PowerShell.lnk",
            "Command Prompt.lnk", "Setup Tools/Game Setup.lnk", "League of Legends (PBE).lnk"):
    f = START / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("shortcut")
(PF / "Tool").mkdir(parents=True)
(PF / "Tool" / "tool.exe").write_text("x")
(PF / "Tool" / "cmd.exe").write_text("x")
OUTSIDE = work / "elsewhere"
OUTSIDE.mkdir()
(OUTSIDE / "game.exe").write_text("x")
(OUTSIDE / "notes.txt").write_text("x")
computer.start_menu_dirs = lambda: [START]
computer.app_roots = lambda: [START, PF]

STARTED = []
computer.start_file = lambda path: STARTED.append(path)
computer.open_url = lambda url: STARTED.append(url)

passed = failed = 0


def check(label, condition):
    global passed, failed
    if condition:
        passed += 1
        print("PASS", label)
    else:
        failed += 1
        print("FAIL", label)


def reset():
    if computer.CONFIG_FILE.exists():
        computer.CONFIG_FILE.unlink()
    STARTED.clear()


# ---------- names ----------
for label, name, fragment in [
    ("a slash", "a/b", "cannot contain"), ("a backslash", "a\\b", "cannot contain"), ("a colon", "C:evil", "cannot contain"),
    ("two dots", "..", "usable"), ("one dot", ".", "usable"), ("a trailing dot", "photos.", "usable"), ("a trailing space", "x ", None),
    ("an empty name", "   ", "needs a name"), ("a reserved name", "CON", "does not allow"), ("a reserved name with an extension", "nul.txt", "does not allow"),
    ("a very long name", "x" * 61, "too long"), ("a control character", "a\x07b", "cannot contain"), ("a wildcard", "a*", "cannot contain"),
    ("not text", 5, "needs a name"),
]:
    clean, problem = computer.safe_name(name)
    if fragment is None:
        check(f"names: {label} is trimmed or refused", clean in (None, "x"))
    else:
        check(f"names: {label} is refused", clean is None and fragment in problem)
check("names: a normal name is kept", computer.safe_name("My Project 2")[0] == "My Project 2")
check("names: quotes around a name are removed", computer.safe_name('"Trip"')[0] == "Trip")
check("names: unusual letters are fine", computer.safe_name("Kaffe en Koek")[0] == "Kaffe en Koek")

# ---------- addresses ----------
for label, url in [("http", "http://op.gg"), ("a password", "https://user:pw@op.gg/x"), ("a port", "https://op.gg:8080/x"),
                   ("an IP address", "https://192.168.0.1/x"), ("a space", "https://op.gg/a b"), ("very long", "https://op.gg/" + "a" * 400),
                   ("javascript", "javascript:alert(1)"), ("a file", "file:///C:/Windows/win.ini"), ("nothing", ""), ("no host", "https://")]:
    check(f"addresses: {label} is refused", computer.check_url(url)[0] is None)
check("addresses: a normal https address is kept", computer.check_url("https://www.op.gg/summoners/euw/x")[1] == "www.op.gg")
check("addresses: port 443 is fine", computer.check_url("https://op.gg:443/")[0] is not None)
check("addresses: a site and its sub-sites match, a look-alike does not",
      computer.host_allowed("www.op.gg", ["op.gg"]) and not computer.host_allowed("op.gg.evil.com", ["op.gg"]) and not computer.host_allowed("notop.gg", ["op.gg"]))

# ---------- settings ----------
reset()
cfg = computer.load()
check("settings: the defaults are cautious", cfg["levels"] == {"create_folder": "ask", "open_folder": "allow", "open_site": "ask"} and cfg["apps"] == {})
check("settings: only Desktop, Documents and Downloads are allowed at first", cfg["places"] == ["desktop", "documents", "downloads"])
computer.CONFIG_FILE.write_text("{ broken")
check("settings: a damaged file means the cautious defaults", computer.load() == computer.DEFAULT_CONFIG)
computer.CONFIG_FILE.write_text(json.dumps({"levels": {"create_folder": "yolo", "open_site": "allow"}, "places": ["desktop", "system32", "desktop"],
                                            "sites": ["ok.com", "bad site", "127.0.0.1"], "apps": {"x": {"path": "p", "level": "allow"}, "BAD NAME!": {"path": "p", "level": "allow"}, "y": {"path": 5, "level": "allow"}}}))
cfg = computer.load()
check("settings: a bad level is ignored, a good one is kept", cfg["levels"]["create_folder"] == "ask" and cfg["levels"]["open_site"] == "allow")
check("settings: made-up places are dropped and repeats removed", cfg["places"] == ["desktop"])
check("settings: bad site names are dropped", cfg["sites"] == ["ok.com"])
check("settings: bad program entries are dropped", list(cfg["apps"]) == ["x"])
reset()
computer.save({"levels": {"create_folder": "allow"}})
check("settings: saving fills in the rest and leaves no temporary files", computer.load()["levels"]["create_folder"] == "allow" and not [f for f in os.listdir(work) if f.startswith(".computer-")])

# ---------- plans and permissions ----------
reset()
plan, problem = computer.make_plan("create_folder", {"name": "Projects"})
check("plan: a folder defaults to the desktop", plan == {"kind": "create_folder", "place": "desktop", "name": "Projects"})
check("plan: a made-up place is refused", computer.make_plan("create_folder", {"place": "windows", "name": "x"})[0] is None)
check("plan: a bad name is refused at once", computer.make_plan("create_folder", {"name": "a/b"})[0] is None)
check("plan: an unknown kind is refused", computer.make_plan("delete_everything", {})[0] is None)
check("plan: opening a place needs a real place", computer.make_plan("open_folder", {"place": "c:\\"})[0] is None)
check("plan: a site name becomes an address", computer.make_plan("open_site", {"site": "youtube"})[0]["url"] == "https://youtube.com")
check("check: creating a folder asks by default", computer.check(plan) == ("ask", ""))
check("check: opening a folder is allowed by default", computer.check({"kind": "open_folder", "place": "desktop"})[0] == "allow")
check("check: a place that is not on the list is refused with the way to add it", "allow place pictures" in computer.check({"kind": "open_folder", "place": "pictures"})[1])
check("check: a site that is not on the list is refused", computer.check({"kind": "open_site", "url": "https://evil.com", "host": "evil.com"})[0] == "deny")
check("check: an approved site asks by default", computer.check({"kind": "open_site", "url": "https://op.gg", "host": "op.gg"})[0] == "ask")
check("check: a program that is not on the list is refused", computer.check({"kind": "launch_app", "app": "league of legends"})[0] == "deny")
check("check: an unknown kind is refused", computer.check({"kind": "format_disk"})[0] == "deny")
check("check: a hand-made plan with no kind is refused", computer.check({})[0] == "deny")
check("describe: it says what will happen in plain words", computer.describe(plan) == "create a folder called Projects on the Desktop"
      and computer.describe({"kind": "create_folder", "place": "documents", "name": "Notes"}) == "create a folder called Notes in Documents")

# ---------- making folders ----------
out = computer.execute(plan)
check("folder: it is created", (PLACES / "Desktop" / "Projects").is_dir() and out.startswith("Done."))
out = computer.execute(plan)
check("folder: one that already exists is left alone", "left it alone" in out)
(PLACES / "Desktop" / "afile").write_text("keep me")
out = computer.execute({"kind": "create_folder", "place": "desktop", "name": "afile"})
check("folder: a file with that name is not replaced", (PLACES / "Desktop" / "afile").read_text() == "keep me" and "left it alone" in out)
out = computer.execute({"kind": "create_folder", "place": "desktop", "name": "../escape"})
check("folder: a hand-made plan with a path in the name is refused", not (PLACES / "escape").exists() and "I did not do that" in out)
out = computer.execute({"kind": "create_folder", "place": "pictures", "name": "Trip"})
check("folder: a place that is not allowed is refused even if the plan was made earlier", not (PLACES / "Pictures" / "Trip").exists() and "not on the list" in out)
computer.apply_level("create_folder", "never")
out = computer.execute({"kind": "create_folder", "place": "desktop", "name": "Later"})
check("folder: a setting changed after the plan was made is respected", not (PLACES / "Desktop" / "Later").exists() and "do not allow" in out)
computer.apply_level("create_folder", "ask")
before = sorted(p.name for p in (PLACES / "Desktop").iterdir())
computer.execute({"kind": "create_folder", "place": "desktop", "name": "a"})
check("folder: only one folder is made per request and nothing is nested", sorted(p.name for p in (PLACES / "Desktop").iterdir()) == sorted(before + ["a"]))
holder = computer.place_path
computer.place_path = lambda place: PLACES / "Missing"
check("folder: a missing place gives a plain message", "could not find" in computer.execute({"kind": "create_folder", "place": "desktop", "name": "z"}))
computer.place_path = holder
check("folder: the real code has no way to delete or rename", not any(hasattr(computer, n) for n in ("delete", "remove_folder", "rmdir", "rename", "unlink")))

# ---------- opening things ----------
STARTED.clear()
out = computer.execute({"kind": "open_folder", "place": "documents"})
check("open folder: it asks Windows to open the folder", STARTED == [str(PLACES / "Documents")] and out == "Okay, I opened Documents.")
STARTED.clear()
computer.execute({"kind": "open_site", "url": "https://www.op.gg/x", "host": "www.op.gg"})
check("open site: an approved site opens", STARTED == ["https://www.op.gg/x"])
STARTED.clear()
out = computer.execute({"kind": "open_site", "url": "http://op.gg", "host": "op.gg"})
check("open site: an http address is refused even if the plan says it is fine", STARTED == [] and "https" in out)
out = computer.execute({"kind": "open_site", "url": "https://evil.com", "host": "op.gg"})
check("open site: a plan that lies about its host does not get past the check", STARTED == [] and "not on my list" in out)

# ---------- programs ----------
reset()
found = computer.discover("league of legends")
check("programs: the Start menu is searched by words", sorted(p.stem for p in found) == ["League of Legends", "League of Legends (PBE)"])
check("programs: shells and similar are never offered", computer.discover("powershell") == [] and computer.discover("command prompt") == [] and computer.discover("setup") == [])
check("programs: nothing found gives an empty list", computer.discover("zzz") == [])
check("programs: a shortcut inside the Start menu is acceptable", computer.app_path_ok(str(START / "Spotify.lnk"))[0])
check("programs: a program in Program Files is acceptable", computer.app_path_ok(str(PF / "Tool" / "tool.exe"))[0])
check("programs: a program outside the install folders is refused", "not in the Start menu" in computer.app_path_ok(str(OUTSIDE / "game.exe"))[1])
check("programs: a text file is refused", "shortcuts and programs" in computer.app_path_ok(str(OUTSIDE / "notes.txt"))[1])
check("programs: cmd.exe is refused even in Program Files", "never started" in computer.app_path_ok(str(PF / "Tool" / "cmd.exe"))[1])
check("programs: PowerShell is refused", not computer.app_path_ok(str(START / "Windows PowerShell.lnk"))[0])
check("programs: a path that does not exist is refused", not computer.app_path_ok(str(START / "Ghost.lnk"))[0])
traversal = str(START / ".." / ".." / "elsewhere" / "game.exe")
check("programs: a path that climbs out of the Start menu is refused", not computer.app_path_ok(traversal)[0])
msg = computer.add_app("league of legends", str(START / "Riot Games" / "League of Legends.lnk"))
cfg = computer.load()
check("programs: adding one puts it on the list set to ask", "approved list" in msg and cfg["apps"]["league of legends"]["level"] == "ask")
check("programs: adding a refused path changes nothing", computer.add_app("game", str(OUTSIDE / "game.exe")) and "game" not in computer.load()["apps"])
check("programs: a bad name is refused", "usable name" in computer.add_app("<script>", str(START / "Spotify.lnk")))
check("programs: a name is found by its first word", computer.find_app("league")[0] == "league of legends")
check("programs: and by any word, ignoring 'the' and 'my'", computer.find_app("the legends")[0] == "league of legends" and computer.find_app("my league of legends")[0] == "league of legends")
computer.add_app("league of legends pbe", str(START / "League of Legends (PBE).lnk"))
check("programs: an ambiguous name asks which one", "Which one" in computer.find_app("league")[1])
check("programs: an exact name is never ambiguous", computer.find_app("league of legends")[0] == "league of legends")
check("programs: an unknown one is not found", "approved list" in computer.find_app("minecraft")[1])
launch = {"kind": "launch_app", "app": "league of legends"}
check("programs: starting one on 'ask' asks", computer.check(launch)[0] == "ask")
STARTED.clear()
out = computer.execute(launch)
check("programs: it is started by path only (no arguments, no command line)", STARTED == [str(START / "Riot Games" / "League of Legends.lnk")] and "asked Windows" in out)
os.unlink(START / "Riot Games" / "League of Legends.lnk")
STARTED.clear()
out = computer.execute(launch)
check("programs: if the shortcut has gone it is not started and the person is told", STARTED == [] and "add app" in out)
(START / "Riot Games" / "League of Legends.lnk").write_text("shortcut")
computer.apply_level("app:league of legends", "never")
STARTED.clear()
computer.execute(launch)
check("programs: 'never' stops it", STARTED == [])
check("programs: removing one takes it off the list", "removed" in computer.remove_app("league of legends pbe") and "league of legends pbe" not in computer.load()["apps"])
cfg = computer.load()
cfg["apps"]["league of legends"]["path"] = str(OUTSIDE / "game.exe")
computer.save(cfg)
computer.apply_level("app:league of legends", "allow")
STARTED.clear()
out = computer.execute(launch)
check("programs: an entry edited by hand to point somewhere unsafe is not started", STARTED == [] and "not in the Start menu" in out)

# ---------- understanding what people say ----------
reset()
computer.add_app("league of legends", str(START / "Riot Games" / "League of Legends.lnk"))
computer.add_app("spotify", str(START / "Spotify.lnk"))


def intent(text):
    return computer.interpret(text)


i = intent("Create a folder called Project Alpha on the desktop")
check("words: create a folder on the desktop", i.kind == "plan" and i.plan == {"kind": "create_folder", "place": "desktop", "name": "Project Alpha"})
i = intent("make a new folder named Taxes in my documents folder")
check("words: the place can be documents", i.plan == {"kind": "create_folder", "place": "documents", "name": "Taxes"})
check("words: the name keeps its capital letters", intent("make a folder called MyGames").plan["name"] == "MyGames")
check("words: no place means the desktop", intent("new folder Stuff").plan["place"] == "desktop")
check("words: a folder name with a slash comes back as a message, not an action", intent("create a folder called a/b").kind == "reply")
check("words: 'a folder for my project' is left to the assistant", intent("create a folder for my project") is None)
check("words: please and can you are fine", intent("Can you please create a folder called X").kind == "plan")
check("words: open the desktop", intent("open the desktop").plan == {"kind": "open_folder", "place": "desktop"})
check("words: show me my downloads", intent("show me my downloads folder").plan == {"kind": "open_folder", "place": "downloads"})
check("words: launch a listed program", intent("launch league of legends").plan == {"kind": "launch_app", "app": "league of legends"})
check("words: boot up works", intent("boot up league of legends").plan["app"] == "league of legends")
check("words: a short name works", intent("start league").plan["app"] == "league of legends")
check("words: 'for me' is ignored", intent("open spotify for me").plan["app"] == "spotify")
check("words: an unlisted program with a strong verb gets a helpful answer", "add app minecraft" in intent("launch minecraft").text)
check("words: an unlisted program with a weak verb is left to the assistant", intent("open the news") is None and intent("start a conversation") is None)
check("words: opening a site", intent("open op.gg").plan == {"kind": "open_site", "url": "https://op.gg", "host": "op.gg"})
check("words: opening youtube", intent("open youtube").plan["host"] == "youtube.com")
check("words: opening a full address", intent("open https://www.op.gg/summoners/euw/Name-123").plan["host"] == "www.op.gg")
check("words: an http address is refused with a message", intent("open http://op.gg").kind != "plan")
check("words: ordinary chat is not taken", intent("what is the weather") is None and intent("tell me a joke") is None and intent("open") is None)
check("words: my apps lists them", "League of Legends (ask)" in intent("my apps").text)
check("words: computer shows the settings", "create folder: ask" in intent("computer").text and "app league of legends: ask" in intent("computer").text)

# changing settings: stricter is immediate, looser needs a yes
i = intent("add app league")
check("settings by words: adding a program needs typed confirmation", i.kind == "reply" or (i.kind == "change" and i.typed_only))
i = intent("add app spotify")
check("settings by words: adding names the path and asks to type confirm", i.kind == "change" and i.typed_only and "Type confirm" in i.question and "Spotify.lnk" in i.question)
check("settings by words: nothing changes until it is applied", "steam" not in computer.load()["apps"])
i = intent("add app steam")
check("settings by words: adding applies only when told to", i.kind == "change" and "steam" not in computer.load()["apps"])
i.apply()
check("settings by words: and then it is on the list, set to ask", computer.load()["apps"]["steam"]["level"] == "ask")
check("settings by words: an unknown program is not found", "could not find" in intent("add app notepad").text)
check("settings by words: a shell cannot be added", "could not find" in intent("add app powershell").text)
check("settings by words: several matches ask for the full name", "found several" in intent("add app league").text or intent("add app league").kind == "change")
i = intent("computer: create folder = allow")
check("settings by words: loosening needs approval", i.kind == "change" and computer.load()["levels"]["create_folder"] == "ask")
i.apply()
check("settings by words: and applies when approved", computer.load()["levels"]["create_folder"] == "allow")
i = intent("computer: create folder = never")
check("settings by words: tightening is immediate", i.kind == "reply" and computer.load()["levels"]["create_folder"] == "never")
computer.apply_level("create_folder", "ask")
i = intent("computer: app spotify = allow")
check("settings by words: allowing a program needs approval", i.kind == "change" and computer.load()["apps"]["spotify"]["level"] == "ask")
check("settings by words: a made-up setting is explained", "I can set" in intent("computer: wifi = allow").text)
check("settings by words: a made-up level is explained", "Use:" in intent("computer: open site = maybe").text)
i = intent("allow place pictures")
check("settings by words: adding a place needs approval", i.kind == "change" and "pictures" not in computer.load()["places"])
i.apply()
check("settings by words: and then it is allowed", "pictures" in computer.load()["places"])
check("settings by words: a made-up place is refused", "only use these places" in intent("allow place windows").text)
check("settings by words: removing a place is immediate", "no longer" in intent("remove place pictures").text and "pictures" not in computer.load()["places"])
i = intent("allow site twitch.tv")
check("settings by words: adding a site needs approval", i.kind == "change")
check("settings by words: a bad site name is refused", "plain web site name" in intent("allow site not a site").text if intent("allow site not a site") else True)
check("settings by words: removing a site is immediate", "no longer" in intent("remove site youtube.com").text and "youtube.com" not in computer.load()["sites"])
check("settings by words: removing a program is immediate", "removed" in intent("remove app steam").text and "steam" not in computer.load()["apps"])

# ---------- the agent's tool ----------
reset()
computer.add_app("spotify", str(START / "Spotify.lnk"))
out = computer.run_tool({"action": "create_folder", "name": "X"})
check("tool: 'ask' gives a pending action with a question written by code", out["pending"]["question"] == "Do you want me to create a folder called X on the Desktop?" and not (PLACES / "Desktop" / "X").exists())
check("tool: a bad request is explained", computer.run_tool({"action": "create_folder", "name": "a/b"})["ok"] is False)
check("tool: an unknown action is explained", computer.run_tool({"action": "format"})["ok"] is False)
computer.apply_level("create_folder", "allow")
out = computer.run_tool({"action": "create_folder", "name": "Fast"})
check("tool: an allowed action runs and says so", out["ok"] and (PLACES / "Desktop" / "Fast").is_dir() and "Done." in out["text"])
check("tool: a refusal says why", computer.run_tool({"action": "open_folder", "place": "pictures"})["text"].startswith("Refused:"))
check("tool: its description lists the approved programs and places", "Spotify" in computer.tool_description() and "desktop" in computer.tool_description())
check("tool: it offers only the four things", computer.tool_parameters()["properties"]["action"]["enum"] == ["create_folder", "open_folder", "launch_app", "open_site"])

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
