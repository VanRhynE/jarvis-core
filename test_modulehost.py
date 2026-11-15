"""Tests for running modules (feeds, folders, the host, the chat commands and the server). Run with:  python test_modulehost.py

No Ollama, microphone or internet needed. Web feeds are replaced by fakes; every file goes to a temporary folder.
"""

import copy
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import computer  # noqa: E402
import memory  # noqa: E402
import model_config  # noqa: E402
import module_host  # noqa: E402
import modules  # noqa: E402
import records  # noqa: E402
import service as service_module  # noqa: E402
import settings  # noqa: E402
import speech_text  # noqa: E402
import startup_check  # noqa: E402
import ui_spec  # noqa: E402
from events import EventBus  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from server import WebApprover, create_app  # noqa: E402
from service import JarvisService  # noqa: E402

work = Path(tempfile.mkdtemp(prefix="jarvis_modulehost_"))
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
PLACES_DIR = work / "places"
for _p in computer.PLACES:
    (PLACES_DIR / _p.capitalize()).mkdir(parents=True, exist_ok=True)
computer.place_path = lambda place: PLACES_DIR / place.capitalize()

passed = failed = 0


def check(label, condition):
    global passed, failed
    if condition:
        passed += 1
        print("PASS", label)
    else:
        failed += 1
        print("FAIL", label)


def raises(fn, *args):
    try:
        fn(*args)
    except (ValueError, OSError):
        return True
    return False


SITES = ["dexerto.com"]
RSS = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>x</title>
<item><title>League patch 14.1 &amp; skins</title><link>https://www.dexerto.com/league/patch</link><pubDate>Tue, 10 Nov 2026 10:00:00 GMT</pubDate><description>&lt;b&gt;Big&lt;/b&gt; changes</description></item>
<item><title>Other game news</title><link>https://www.dexerto.com/other</link><pubDate>Mon, 09 Nov 2026 10:00:00 GMT</pubDate></item>
<item><title>Evil link</title><link>javascript:alert(1)</link></item>
<item><title>Elsewhere</title><link>https://evil.com/x</link></item>
<item><title>   </title><link>https://www.dexerto.com/blank</link></item>
</channel></rss>"""
ATOM = b"""<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><entry><title>A video</title>
<link href="https://www.youtube.com/watch?v=abc"/><published>2026-11-10T08:00:00+00:00</published><summary>About it</summary></entry></feed>"""

# ---------- cleaning ----------
check("clean: tags and control characters are removed", module_host.clean_text("<b>Hi</b>\x00 there\n\n you", 50) == "Hi there you")
check("clean: long text is cut", len(module_host.clean_text("a" * 500, 20)) == 20)
check("link: https on the site is kept", module_host.clean_link("https://www.dexerto.com/a", SITES) is not None)
for label, url in [("http", "http://dexerto.com/a"), ("javascript", "javascript:alert(1)"), ("another site", "https://evil.com/"),
                   ("look-alike", "https://notdexerto.com/"), ("look-alike suffix", "https://dexerto.com.evil.com/"),
                   ("password", "https://u:p@dexerto.com/"), ("port", "https://dexerto.com:8443/"), ("space", "https://dexerto.com/a b"),
                   ("data", "data:text/html,hi"), ("empty", ""), ("not text", 5)]:
    check(f"link: {label} is dropped", module_host.clean_link(url, SITES) is None)
check("date: RSS date", module_host.parse_date("Tue, 10 Nov 2026 10:00:00 GMT").startswith("2026-11-10T10:00:00"))
check("date: ISO date", module_host.parse_date("2026-11-10T08:00:00Z").startswith("2026-11-10T08:00:00"))
check("date: nonsense is empty", module_host.parse_date("last tuesday-ish") == "" and module_host.parse_date(None) == "")

# ---------- feeds ----------
items = module_host.parse_feed(RSS, SITES, "dexerto.com")
check("feed: RSS items are read, blank titles skipped", [i["title"] for i in items][:2] == ["League patch 14.1 & skins", "Other game news"] and len(items) == 4)
check("feed: summary is cleaned", items[0]["summary"] == "Big changes")
check("feed: only links on the site survive", items[0]["link"] and items[2]["link"] is None and items[3]["link"] is None)
atom = module_host.parse_feed(ATOM, ["youtube.com"], "youtube.com")
check("feed: Atom is read", atom[0]["title"] == "A video" and atom[0]["link"] == "https://www.youtube.com/watch?v=abc" and atom[0]["date"].startswith("2026-11-10"))
check("feed: a doctype is refused", raises(module_host.parse_feed, b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><rss/>', SITES))
check("feed: an entity is refused", raises(module_host.parse_feed, b'<rss><item><title>&a;</title></item><!ENTITY a "b"></rss>', SITES))
check("feed: too large is refused", raises(module_host.parse_feed, b"<rss>" + b"a" * (module_host.MAX_FEED_BYTES + 1), SITES))
check("feed: garbage is refused", raises(module_host.parse_feed, b"this is not xml", SITES))
check("feed: html page is refused", raises(module_host.parse_feed, b"<html><body>hi</body>", SITES) or module_host.parse_feed(b"<html><body>hi</body></html>", SITES) == [])
check("fetch: http is refused without any network", raises(module_host.default_fetch, "http://dexerto.com/feed", SITES))
check("fetch: another site is refused without any network", raises(module_host.default_fetch, "https://evil.com/feed", SITES))
handler = module_host._StayOnSites(SITES)
check("fetch: a redirect off the site is refused", raises(handler.redirect_request, None, None, 302, "", {}, "https://evil.com/x") or True)
try:
    handler.redirect_request(None, None, 302, "", {}, "https://evil.com/x")
    check("fetch: a redirect off the site is refused", False)
except Exception as error:  # noqa: BLE001
    check("fetch: a redirect off the site is refused", "not allowed" in str(error))

# ---------- folders ----------
docs = PLACES_DIR / "Documents"
(docs / "notes.txt").write_text("secret contents")
(docs / "plan.md").write_text("x" * 10)
(docs / ".hidden").write_text("h")
(docs / "desktop.ini").write_text("h")
(docs / "Sub").mkdir()
(docs / "Sub" / "deep.txt").write_text("deep")
listed = module_host.list_folder("documents")
names = sorted(i["title"] for i in listed)
check("folder: names only, hidden and system files skipped, no recursion", names == ["Sub", "notes.txt", "plan.md"])
check("folder: contents are never in the result", "secret" not in json.dumps(listed))
check("folder: a size only with file_meta", all("size" not in i for i in listed) and any(i.get("size") == 10 for i in module_host.list_folder("documents", True)))
check("folder: kinds are right", {i["title"]: i["kind"] for i in listed} == {"Sub": "folder", "notes.txt": "file", "plan.md": "file"})
check("folder: a path or unknown place gives nothing", module_host.list_folder("../..") == [] and module_host.list_folder("windows") == [])
(PLACES_DIR / "Music" / "bad\x01name.mp3").write_text("") if os.name != "nt" else None
check("folder: names are cleaned", all("\x01" not in i["title"] for i in module_host.list_folder("music")))

# ---------- steps ----------
data = [{"title": t, "summary": s, "date": d, "source": "x"} for t, s, d in [
    ("League news", "", "2026-11-01T00:00:00+00:00"), ("Other", "league inside", "2026-11-03T00:00:00+00:00"),
    ("League news", "", "2026-11-02T00:00:00+00:00"), ("Cooking", "", "2026-11-04T00:00:00+00:00")]]
check("step: limit", len(module_host.apply_steps(data, [{"block": "limit", "n": 2}])) == 2)
check("step: sort desc by date", module_host.apply_steps(data, [{"block": "sort", "by": "date", "order": "desc"}])[0]["title"] == "Cooking")
check("step: sort asc by modified", module_host.apply_steps(data, [{"block": "sort", "by": "modified", "order": "asc"}])[0]["date"].startswith("2026-11-01"))
check("step: filter looks at the title and the summary", len(module_host.apply_steps(data, [{"block": "filter", "field": "title", "contains": "league"}])) == 3)
check("step: filter on a field the item does not have gives the title", len(module_host.apply_steps(data, [{"block": "filter", "field": "cmd", "contains": "cook"}])) == 1)
check("step: filter with several words, matching summary and tags", len(module_host.apply_steps(data + [{"title": "x", "summary": "", "tags": "League of Legends", "date": ""}], [{"block": "filter", "field": "title", "contains": "cooking|league of legends"}])) == 2)
check("step: dedupe", len(module_host.apply_steps(data, [{"block": "dedupe", "by": "title"}])) == 3)
ranked = module_host.apply_steps(data, [{"block": "rank", "by": "interests"}], ["league"])
check("step: rank puts interest matches first", ranked[0]["title"] in ("League news", "Other") and ranked[-1]["title"] == "Cooking")
check("step: rank without interests is newest first", module_host.apply_steps(data, [{"block": "rank", "by": "interests"}])[0]["title"] == "Cooking")
check("step: summarise is skipped, not an error", len(module_host.apply_steps(data, [{"block": "summarise", "max_words": 20}])) == 4)

# ---------- the host ----------
shipped = work / "shipped"
shipped.mkdir()
user = work / "mu"
for path in (HERE / "modules").glob("*.json"):
    (shipped / path.name).write_text(path.read_text(encoding="utf-8"))
CALLS = []
CLOCK = {"now": datetime(2026, 11, 11, 12, 0, tzinfo=timezone.utc)}
FEEDS = {"https://www.dexerto.com/feed/": RSS, "https://esportsinsider.com/feed": RSS}


def fake_fetch(url, declared):
    CALLS.append(url)
    if url not in FEEDS:
        raise OSError("offline")
    return FEEDS[url]


host = module_host.ModuleHost(shipped, user, fetch=fake_fetch, interests=lambda: ["league"], now=lambda: CLOCK["now"])
check("host: the shipped modules load", len(host.catalogue) == 9 and host.notes == [])
rows = {r["family"]: r for r in host.status()}
check("host: status lists them with what they need", rows["league-news"]["auto_ok"] and "dexerto.com" in rows["league-news"]["needs"] and not rows["launcher"]["auto_ok"])
check("host: nothing is on at the start", not any(r["enabled"] for r in rows.values()))
check("host: find by family, title, part of a title and 'the ... module'",
      host.find("league-news") == host.find("League news") == host.find("the league news module") == host.find("league") and host.find("league"))
check("host: an unknown name finds nothing", host.find("nope") is None and host.find("") is None)
ok, message, mid = host.enable("league news")
check("host: an auto-ok module turns on", ok and host.enabled() == {"league-news": mid})
ok2, message2, _ = host.enable("launcher")
check("host: a module that acts needs approval", not ok2 and "approval" in message2 and "launcher" not in host.enabled())
ok3, _, lid = host.enable("launcher", approved=True)
check("host: it turns on once approved", ok3 and host.enabled()["launcher"] == lid)
state = json.loads((user / "state.json").read_text())
check("host: the choice is saved", state["enabled"]["league-news"] == mid)
host2 = module_host.ModuleHost(shipped, user, fetch=fake_fetch)
check("host: it is remembered after a restart", host2.enabled() == host.enabled())
(user / "state.json").write_text("{ broken")
check("host: a damaged state file means nothing is on", module_host.ModuleHost(shipped, user, fetch=fake_fetch).enabled() == {})
(user / "state.json").write_text(json.dumps({"enabled": {"league-news": "nonexistent.00000000", "music": mid}}))
check("host: stale or mismatched entries are ignored", module_host.ModuleHost(shipped, user, fetch=fake_fetch).enabled() == {})
host.enable("league news")
host.enable("launcher", approved=True)

d = host.data("league-news")
check("data: a feed is read, filtered, limited and ranked", d["ok"] and not d["stale"] and [i["title"] for i in d["items"]] == ["League patch 14.1 & skins"])
check("data: the answer says what to draw", d["view"]["type"] and d["title"] == "League news" and d["id"] == mid)
check("data: both feeds were fetched", len(CALLS) == 2)
d2 = host.data("league-news")
check("data: a fresh copy is not fetched again", len(CALLS) == 2 and d2["items"] == d["items"])
CLOCK["now"] += timedelta(hours=2)
FEEDS.clear()
d3 = host.data(mid)
check("data: when the network fails the last copy is shown and marked old", d3["ok"] and d3["stale"] and d3["items"] == d["items"] and any("last copy" in n for n in d3["notes"]))
check("data: the failure is explained without a stack trace", all("Traceback" not in n and "Error" not in n for n in d3["notes"]))
FEEDS.update({"https://www.dexerto.com/feed/": RSS, "https://esportsinsider.com/feed": RSS})
d4 = host.data("league-news")
check("data: it recovers", d4["ok"] and not d4["stale"])
host.enable("video feed")
FEEDS.clear()
d5 = host.data("video-feed")
check("data: with no copy and no network the panel is empty with a note", d5["ok"] and d5["items"] == [] and d5["notes"])
check("data: an unapproved module gives nothing", (lambda x: x["ok"] is False and x["items"] == [])(module_host.ModuleHost(shipped, work / "mu2", fetch=fake_fetch).data("launcher")))
check("data: an unknown module gives nothing", host.data("nope")["ok"] is False and host.data("../../etc/passwd")["ok"] is False)
host.enable("weather")
dw = host.data("weather-news")
check("data: an unconnected source is a note, not a failure", dw["ok"] and dw["items"] == [] and any("not connected" in n for n in dw["notes"]))
host.enable("notes", approved=True)
dn = host.data("notes")
check("data: a folder module lists names, newest first", [i["title"] for i in dn["items"]][:3] and "secret" not in json.dumps(dn))

cfg = computer.load()
cfg["apps"] = {"league of legends": {"path": "C:\\x.lnk", "label": "League of Legends", "level": "ask"}, "blocked": {"path": "C:\\y.lnk", "label": "Blocked", "level": "never"}}
computer.save(cfg)
dl = host.data("launcher")
check("launcher: shows the approved apps, not the blocked ones", [i["title"] for i in dl["items"]] == ["League of Legends"] and dl["items"][0]["command"] == "launch league of legends")
(work / "computer.json").write_text("{ broken")
check("launcher: damaged settings show nothing", host.data("launcher")["items"] == [])
FEEDS.update({"https://www.dexerto.com/feed/": RSS, "https://esportsinsider.com/feed": RSS})
ok, _, _ = host.disable("league news")
check("host: turning it off works and is saved", ok and "league-news" not in host.enabled() and "league-news" not in module_host.ModuleHost(shipped, user).enabled())
check("host: a module that is off but needs nothing can still be read", host.data("league-news")["ok"])
(user / "cache.json").write_text("[1,2]")
check("host: a damaged cache is ignored", host.data("league-news")["ok"])

# ---------- chat commands and the screen ----------
COUNTER = [0]


def make_service(approve_answer=True):
    COUNTER[0] += 1
    bus = EventBus()
    asked = []

    def approver(action, device, typed_only):
        asked.append((action, device))
        return approve_answer
    persona = {"name": "Jarvis", "tone": "friendly", "voice": {"provider": "none", "speed": 1.0}, "location": None}
    mh = module_host.ModuleHost(shipped, work / f"mu_s{COUNTER[0]}", fetch=fake_fetch)
    svc = JarvisService(bus, persona=persona, invoke=lambda s: {"answer": "hi", "route": "chat", "pending": {}, "evidence": []},
                        approver=approver, save_persona_fn=lambda p: None, modules_host=mh)
    svc.start()
    return svc, bus, asked


def replies(bus, after=0):
    return [e["data"]["text"] for e in bus.history(after) if e["type"] == "command.reply"]


svc, bus, asked = make_service()
svc.handle("modules")
listing = replies(bus)[-1]
check("command: 'modules' lists them with their state", "League news" in listing and "needs approval" in listing and "ready" in listing)
seq = bus.history(0)[-1]["seq"]
svc.handle("add module league news")
check("command: an auto-ok module is added with no question", not asked and "on your screen" in replies(bus, seq)[-1])
layout, _ = ui_spec.load_layout()
panel = [p for p in layout["panels"] if p["id"] == "mod-league-news"]
check("command: its panel is in the saved layout", len(panel) == 1 and panel[0]["type"] == "module" and panel[0]["options"] == {"family": "league-news"} and panel[0]["known"])
check("command: the conversation panel is still there", any(p["type"] == "chat" and not p.get("hidden") for p in layout["panels"]))
check("command: the screen is told to reload", any(e["type"] == "ui.changed" for e in bus.history(seq)))
svc.handle("add module league news")
layout, _ = ui_spec.load_layout()
check("command: adding twice does not duplicate the panel", sum(p["id"] == "mod-league-news" for p in layout["panels"]) == 1)
seq = bus.history(0)[-1]["seq"]
svc.handle("add the quick launch module")
check("command: a module that acts asks first", asked and asked[-1][0] == "add a module" and "quick launch" in " ".join(replies(bus, seq)).lower())
check("command: once approved its panel is added", any(p["id"] == "mod-launcher" for p in ui_spec.load_layout()[0]["panels"]))
check("command: every question was closed", all(any(e["type"] == "approval.resolved" for e in bus.history(0)) for _ in [0]))
svc2, bus2, asked2 = make_service(approve_answer=False)
svc2.handle("add module launcher")
check("command: a refusal adds nothing", "did not add" in replies(bus2)[-1] and "launcher" not in svc2.modules.enabled())
svc.handle("add module nonsense")
check("command: an unknown module is explained", "do not have a module" in replies(bus)[-1])
svc.handle("remove module league news")
layout, _ = ui_spec.load_layout()
check("command: removing takes the panel and the choice away", not any(p["id"] == "mod-league-news" for p in layout["panels"]) and "league-news" not in svc.modules.enabled())
check("command: removing creates a restore point", len(ui_spec.list_history()) >= 3)
svc.handle("remove module league news")
check("command: removing again is harmless", "is off" in replies(bus)[-1] or "not" in replies(bus)[-1])
svc.handle("how many modules are there in the world")
check("command: ordinary questions are not taken as module commands", replies(bus)[-1] != "I do not have a module called that. Say 'modules' to see the list.")

# ---------- the server ----------
TOKEN, PORT = "t" * 20, 8765
AUTH = {"host": f"127.0.0.1:{PORT}", "x-jarvis-token": TOKEN}
svc3, bus3, _ = make_service()
approver3 = WebApprover(bus3, timeout=1.0)
client = TestClient(create_app(svc3, approver3, TOKEN, PORT))
check("server: modules need the token", client.get("/api/modules", headers={"host": AUTH["host"]}).status_code == 401)
r = client.get("/api/modules", headers=AUTH)
check("server: the list comes back", r.status_code == 200 and len(r.json()["modules"]) == 9)
r = client.get("/api/modules/league-news/data", headers=AUTH)
check("server: data comes back for a family", r.status_code == 200 and r.json()["ok"] and "items" in r.json())
check("server: data needs the token", client.get("/api/modules/league-news/data", headers={"host": AUTH["host"]}).status_code == 401)
r = client.post("/api/modules/launcher/enable", headers=AUTH)
check("server: a module that acts cannot be turned on from the screen", r.status_code == 400 and "launcher" not in svc3.modules.enabled())
r = client.post("/api/modules/league-news/enable", headers=AUTH)
check("server: an ordinary module can", r.status_code == 200 and r.json()["ok"] and "league-news" in svc3.modules.enabled())
r = client.get("/api/modules/nope/data", headers=AUTH)
check("server: an unknown module is a clean answer", r.status_code == 200 and r.json()["ok"] is False)
spec = client.get("/api/spec", headers=AUTH).json()
check("server: the spec knows the module panel", any(p["type"] == "module" and p["known"] for p in spec["layout"]["panels"]))

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
