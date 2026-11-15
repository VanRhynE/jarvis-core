"""Tests for first-run setup (answers, the generator, applying a layout, the server). Run with:  python test_onboarding.py

No Ollama, microphone or internet needed. Every file goes to a temporary folder.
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

work = Path(tempfile.mkdtemp(prefix="jarvis_onboarding_"))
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


def fresh_host(name):
    return module_host.ModuleHost(HERE / "modules", work / name, fetch=lambda u, d: b"<rss/>")


# ---------- answers ----------
a, problems = onboarding.clean_answers({
    "interests": ["league of legends", "photography", "nonsense", "photography", 5], "work": ["student", "dictator", "a", "b"],
    "extra": ["  Deep sea fishing  ", "x", "<b>hack</b>", "y" * 80, "fishing", "fishing", "a1", "b2", "c3", "d4"],
    "mood": "calm", "busy": "full"})
check("answers: only listed chips are kept, once each", a["interests"] == ["league of legends", "photography"] and a["work"] == ["student"])
check("answers: free text is cleaned, short and limited", a["extra"][0] == "deep sea fishing" and "x" not in a["extra"] and all("<" not in e and len(e) <= 40 for e in a["extra"]) and len(a["extra"]) <= 5 and a["extra"].count("fishing") == 1)
check("answers: mood and busy are checked", a["mood"] == "calm" and a["busy"] == "full")
b, _ = onboarding.clean_answers({"mood": "evil", "busy": "extreme"})
check("answers: a bad mood is empty and a bad busy is balanced", b["mood"] == "" and b["busy"] == "balanced")
check("answers: garbage input is harmless", onboarding.clean_answers("x")[0]["interests"] == [] and onboarding.clean_answers(None)[0]["busy"] == "balanced")
many, notes = onboarding.clean_answers({"work": ["student", "developer", "writer", "farmer"]})
check("answers: too many are cut with a note", len(many["work"]) == 3 and notes)

# ---------- storing ----------
profile = userprofile.Profile(work / "profile.json")
state = onboarding.Onboarding(profile, work / "onboarding.json")
check("state: not done at the start", not state.done)
state.save_answers({"interests": ["gaming", "league of legends"], "work": ["student"], "extra": ["sea fishing"], "mood": "calm", "busy": "minimal"})
vals = {(f["kind"], f["value"]) for f in profile.facts()}
check("state: answers become facts marked as stated", ("interest", "gaming") in vals and ("interest", "sea fishing") in vals and ("work", "student") in vals and ("style", "mood:calm") in vals and ("style", "busy:minimal") in vals)
check("state: every fact says it came from the person", all("stated" in f["sources"] for f in profile.facts()))
profile.add("interest", "chess", "chat")
state.save_answers({"interests": ["music"], "busy": "full"})
vals = {(f["kind"], f["value"]) for f in profile.facts()}
check("state: answering again replaces the earlier answers but not other facts", ("interest", "gaming") not in vals and ("interest", "music") in vals and ("interest", "chess") in vals and ("style", "busy:minimal") not in vals)
state.mark_done()
check("state: done is remembered", onboarding.Onboarding(profile, work / "onboarding.json").done)
(work / "onboarding.json").write_text("{ broken")
check("state: a damaged file means not done, no crash", not state.done and state.answers() == {})

# ---------- generating ----------
host = fresh_host("m1")
gamer = [{"kind": "interest", "value": "league of legends", "weight": 1.0}, {"kind": "interest", "value": "gaming", "weight": 1.0},
         {"kind": "style", "value": "mood:bold", "weight": 1.0}, {"kind": "style", "value": "busy:balanced", "weight": 1.0}]
photographer = [{"kind": "interest", "value": "photography", "weight": 1.0}, {"kind": "work", "value": "photographer", "weight": 1.0},
                {"kind": "style", "value": "mood:calm", "weight": 1.0}, {"kind": "style", "value": "busy:full", "weight": 1.0}]
sea = [{"kind": "interest", "value": "ocean", "weight": 1.0}, {"kind": "style", "value": "mood:calm", "weight": 1.0}]
blank = []
g1 = onboarding.generate(gamer, host.catalogue, host.ready, 0)
g2 = onboarding.generate(gamer, host.catalogue, host.ready, 0)
check("generate: three previews", len(g1["previews"]) == 3)
check("generate: the same input gives the same output", json.dumps(g1, sort_keys=True) == json.dumps(g2, sort_keys=True))
check("generate: a different shuffle gives different previews", json.dumps(onboarding.public(g1), sort_keys=True) != json.dumps(onboarding.public(onboarding.generate(gamer, host.catalogue, host.ready, 1)), sort_keys=True))
check("generate: the three previews differ from each other", len({(p["theme"], p["style"]) for p in g1["previews"]}) == 3)
check("generate: a gamer gets the League news module with a reason", all(any(m["family"] == "league-news" for m in p["modules"]) for p in g1["previews"]) and "league of legends" in g1["previews"][0]["modules"][0]["reason"].lower())
check("generate: a reason never repeats a word", all(len(set(m["because"])) == len(m["because"]) for p in g1["previews"] for m in p["modules"]))
check("generate: a gamer's top look is Arcade", "arcade" in [p["theme"] for p in g1["previews"]])
gp = onboarding.generate(photographer, host.catalogue, host.ready, 0)
check("generate: a photographer gets the photos module and the studio look", any(m["family"] == "photos" for p in gp["previews"] for m in p["modules"]) and "studio" in [p["theme"] for p in gp["previews"]])
gs = onboarding.generate(sea, host.catalogue, host.ready, 0)
check("generate: someone who likes the sea gets the ocean look even with no matching module", "ocean" in [p["theme"] for p in gs["previews"]] and gs["unmatched"])
gb = onboarding.generate(blank, host.catalogue, host.ready, 0)
check("generate: with no answers there are still three valid previews", len(gb["previews"]) == 3 and gb["unmatched"])
check("generate: modules that cannot show real data yet are never offered",
      all(m["family"] not in ("video-feed", "music", "calendar", "mail-digest", "weather-news") for g in (g1, gp, gs, gb) for p in g["previews"] for m in p["modules"]))
for label, g in (("gamer", g1), ("photographer", gp), ("sea", gs), ("blank", gb)):
    for p in g["previews"]:
        layout, notes = ui_spec.validate_layout(p["layout"])
        tokens, tnotes = ui_spec.validate_theme(p["tokens"])
        check(f"valid: {label} preview {p['index']} layout passes the screen's own checks", not notes and len(layout["panels"]) == len(p["layout"]["panels"]) and all(x["known"] for x in layout["panels"]))
        check(f"valid: {label} preview {p['index']} theme passes the screen's own checks", not tnotes and tokens == p["tokens"])
        check(f"valid: {label} preview {p['index']} keeps the conversation visible", any(x["type"] == "chat" and not x.get("hidden") for x in p["layout"]["panels"]))
        check(f"valid: {label} preview {p['index']} is saveable", not ui_spec.check_layout_for_save(p["layout"]))
full = onboarding.generate(photographer + [{"kind": "interest", "value": "league of legends", "weight": 1.0}], host.catalogue, host.ready, 0)
mini = onboarding.generate([dict(f) for f in gamer if f["value"] != "busy:balanced"] + [{"kind": "style", "value": "busy:minimal", "weight": 1.0}], host.catalogue, host.ready, 0)
check("generate: minimal shows no more than two panels", all(len(p["modules"]) <= 2 for p in mini["previews"]))
check("generate: the focus layout hides the extras", all(any(x["id"] == "face" and x.get("hidden") for x in p["layout"]["panels"]) for p in g1["previews"] if p["style"] == "focus"))
check("generate: busy sets the spacing", all(p["tokens"]["--density"] == "0.85" for p in gp["previews"]) and all(p["tokens"]["--density"] == "1.2" for p in mini["previews"]))
check("generate: a bad seed is treated as zero", onboarding.generate(gamer, host.catalogue, host.ready, "x")["seed"] == 0 and onboarding.generate(gamer, host.catalogue, host.ready, True)["seed"] == 0)

# locks
locked = onboarding.generate(gamer, host.catalogue, host.ready, 3, {"theme": "forest", "style": "even", "modules": ["launcher"]})
check("locks: a kept look is in all three", all(p["theme"] == "forest" for p in locked["previews"]))
check("locks: a kept arrangement is in all three", all(p["style"] == "even" for p in locked["previews"]))
check("locks: a kept module is in all three and says so", all(any(m["family"] == "launcher" for m in p["modules"]) and "launcher" in p["kept"] for p in locked["previews"]))
bad = onboarding.generate(gamer, host.catalogue, host.ready, 0, {"theme": "../../x", "style": "evil", "modules": ["nope", "video-feed", 5]})
check("locks: unknown or not-ready values are ignored", bad["locks"] == {"theme": None, "style": None, "modules": []})
pub = onboarding.public(g1)
check("public: the screen gets sketches only, no tokens or layouts", "tokens" not in json.dumps(pub) and "layout" not in pub["previews"][0] and pub["previews"][0]["wire"])

# ---------- applying (through the service) ----------
COUNTER = [0]
sources = []


def make_service(answer=True):
    COUNTER[0] += 1
    n = COUNTER[0]
    bus = EventBus()
    asked = []

    holder = []

    def approver(action, device, typed_only):
        asked.append((action, device))
        sources.append(holder[0].current_source if holder else None)
        return answer(device) if callable(answer) else answer
    persona = {"name": "Jarvis", "tone": "friendly", "voice": {"provider": "none", "speed": 1.0}, "location": None}
    mh = fresh_host(f"mh{n}")
    prof = userprofile.Profile(work / f"p{n}.json")
    svc = JarvisService(bus, persona=persona, invoke=lambda s: {"answer": "hi", "route": "chat", "pending": {}, "evidence": []},
                        approver=approver, save_persona_fn=lambda p: None, modules_host=mh, profile=prof,
                        onboarding_file=work / f"o{n}.json")
    holder.append(svc)
    svc.start()
    return svc, bus, asked


svc, bus, asked = make_service()
check("service: setup is needed at the start", svc.setup_info()["needed"] and len(svc.setup_info()["cards"]) == 4)
svc.setup_answers({"interests": ["league of legends", "gaming"], "mood": "bold", "busy": "balanced"})
prev = svc.setup_previews(0, {})
check("service: previews come back for the saved answers", len(prev["previews"]) == 3 and any(m["family"] == "league-news" for p in prev["previews"] for m in p["modules"]))
ok, message = svc.setup_apply(0, {}, 7)
check("service: a bad index is refused", not ok)
ok, message = svc.setup_apply(0, {}, "0")
check("service: a non-number index is refused", not ok)
pick = prev["previews"][0]
needs = [m["title"] for m in pick["modules"] if m["needs_approval"]]
ok, message = svc.setup_apply(0, {}, 0)
layout, _ = ui_spec.load_layout()
check("apply: it worked and says what it chose", ok and pick["name"] in message)
check("apply: the layout was saved with the module panels", [p["id"] for p in layout["panels"] if p["type"] == "module"] == ["mod-" + m["family"] for m in pick["modules"]])
check("apply: the conversation is visible", any(p["type"] == "chat" and not p.get("hidden") for p in layout["panels"]))
check("apply: the look was saved and chosen", (work / "ui_user" / "themes" / (pick["theme"] + ".json").replace("/", "_")).exists() and settings.get("ui_theme") == pick["theme"])
check("apply: the modules are on", all(m["family"] in svc.modules.enabled() for m in pick["modules"]))
check("apply: approvals were asked for exactly the ones that need it", [d for _, d in asked] == needs)
check("apply: questions are asked on the screen, not at the keyboard", sources and all(s == "ui" for s in sources) and svc.current_source == "text")
check("apply: setup is done and the screen was told", not svc.setup_info()["needed"] and any(e["type"] == "ui.changed" for e in bus.history(0)))
check("apply: it left a restore point", len(ui_spec.list_history()) >= 1)
check("apply: every question was closed", sum(e["type"] == "approval.resolved" for e in bus.history(0)) == len(needs))

svc2, bus2, asked2 = make_service(answer=False)
svc2.setup_answers({"interests": ["photography"], "work": ["photographer"], "mood": "calm", "busy": "full"})
prev2 = svc2.setup_previews(0, {})
pick2 = prev2["previews"][0]
declined = [m for m in pick2["modules"] if m["needs_approval"]]
ok, message = svc2.setup_apply(0, {}, 0)
layout2, _ = ui_spec.load_layout()
check("decline: saying no leaves the module out but still sets up", ok and declined and all(("mod-" + m["family"]) not in [p["id"] for p in layout2["panels"]] for m in declined) and "Left out" in message)
check("decline: a declined module is not turned on", all(m["family"] not in svc2.modules.enabled() for m in declined))

svc3, bus3, _ = make_service()
svc3.setup_skip()
check("skip: marks it done without changing the layout", not svc3.setup_info()["needed"])
svc4, bus4, _ = make_service()
svc4.handle("setup")
check("command: 'setup' asks the screen to open it", any(e["type"] == "onboarding.open" for e in bus4.history(0)))
svc4.handle("skip setup")
check("command: 'skip setup' skips", not svc4.setup_info()["needed"])
svc4.handle("run setup again")
check("command: it can be run again", sum(e["type"] == "onboarding.open" for e in bus4.history(0)) == 2)

# ---------- the server ----------
TOKEN, PORT = "t" * 20, 8766
AUTH = {"host": f"127.0.0.1:{PORT}", "x-jarvis-token": TOKEN}
svc5, bus5, _ = make_service()
client = TestClient(create_app(svc5, WebApprover(bus5, timeout=1.0), TOKEN, PORT))
for method, path in (("get", "/api/onboarding"), ("post", "/api/onboarding/answers"), ("post", "/api/onboarding/previews"),
                     ("post", "/api/onboarding/apply"), ("post", "/api/onboarding/skip")):
    r = getattr(client, method)(path, headers={"host": AUTH["host"]})
    check(f"server: {path} needs the token", r.status_code == 401)
r = client.get("/api/onboarding", headers=AUTH)
check("server: the cards come back", r.status_code == 200 and r.json()["needed"] and [c["id"] for c in r.json()["cards"]] == ["interests", "work", "mood", "busy"])
r = client.post("/api/onboarding/answers", headers=AUTH, content=json.dumps({"interests": ["gaming", "<script>"], "mood": "bold"}))
check("server: answers are checked", r.status_code == 200 and r.json()["answers"]["interests"] == ["gaming"])
r = client.post("/api/onboarding/previews", headers=AUTH, content=json.dumps({"seed": 2, "locks": {"theme": "ocean"}}))
check("server: previews come back with the locks", r.status_code == 200 and all(p["theme"] == "ocean" for p in r.json()["previews"]) and r.json()["seed"] == 2)
r = client.post("/api/onboarding/previews", headers=AUTH, content=json.dumps({"seed": -5, "locks": "x"}))
check("server: a bad seed and locks are harmless", r.status_code == 200 and r.json()["seed"] == 0)
r = client.post("/api/onboarding/previews", headers=AUTH, content="not json")
check("server: bad JSON is refused", r.status_code == 400)
r = client.post("/api/onboarding/apply", headers=AUTH, content=json.dumps({"index": 99}))
check("server: a bad index is refused", r.status_code == 400 and not r.json()["ok"])
r = client.post("/api/onboarding/apply", headers=AUTH, content=json.dumps({"layout": {"panels": []}, "index": 99}))
check("server: a layout sent by the screen is ignored", r.status_code == 400)
r = client.post("/api/onboarding/skip", headers=AUTH)
check("server: skip works", r.status_code == 200 and not svc5.setup_info()["needed"])

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
