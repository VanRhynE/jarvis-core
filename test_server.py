"""Tests for the screen's server and spec files. Run with:  python test_server.py

No Ollama, microphone or internet needed; files go to a temporary folder.
"""

import json
import os
import re
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import memory  # noqa: E402
import model_config  # noqa: E402
import records  # noqa: E402
import service as service_module  # noqa: E402
import settings  # noqa: E402
import speech_text  # noqa: E402
import startup_check  # noqa: E402
import ui_proposals  # noqa: E402
import ui_spec  # noqa: E402
from events import EventBus  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from server import MAX_MESSAGE_CHARS, WebApprover, create_app  # noqa: E402
from service import JarvisService  # noqa: E402

work = Path(tempfile.mkdtemp(prefix="jarvis_server_"))
os.chdir(work)
memory.MEMORY_FILE = str(work / "memory.json")
records.RECORDS_FILE = work / "records.jsonl"
model_config.MODELS_FILE = work / "models.json"
settings.SETTINGS_FILE = work / "settings.json"
ui_spec.USER_DIR = work / "ui_user"
speech_text.PRONUNCIATIONS_FILE = work / "pronunciations.json"
startup_check.run = lambda: []
service_module.remove_stale = lambda: []
service_module.needs_typed_confirmation = lambda action: action == "unlock"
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


TOKEN = "t" * 20
PORT = 8765
HOST = {"host": f"127.0.0.1:{PORT}"}
AUTH = {**HOST, "x-jarvis-token": TOKEN}
RESULT = {"value": {"answer": "Hello there.", "route": "chat", "pending": {}, "evidence": [{"kind": "chat"}]}}


def fake_invoke(state):
    return RESULT["value"]


def make():
    bus = EventBus()
    approver = WebApprover(bus, timeout=1.5)
    persona = {"name": "Jarvis", "tone": "friendly", "voice": {"provider": "none", "speed": 1.0}, "location": None}
    svc = JarvisService(bus, persona=persona, invoke=fake_invoke, approver=approver, save_persona_fn=lambda p: None)
    svc.start()
    app = create_app(svc, approver, TOKEN, PORT)
    return svc, bus, approver, TestClient(app, base_url=f"http://127.0.0.1:{PORT}")


def receive_until(ws, wanted, limit=40):
    seen = []
    for _ in range(limit):
        event = json.loads(ws.receive_text())
        seen.append(event)
        if event["type"] == wanted:
            return event, seen
    return None, seen


# ---------- guards ----------
svc, bus, approver, client = make()
check("guard: page loads for the right host", client.get("/", headers=HOST).status_code == 200)
check("guard: wrong host is refused", client.get("/", headers={"host": "evil.example"}).status_code == 403)
check("guard: wrong origin is refused", client.get("/", headers={**HOST, "origin": "http://evil.example"}).status_code == 403)
check("guard: api without token is refused", client.get("/api/info", headers=HOST).status_code == 401)
check("guard: api with a wrong token is refused", client.get("/api/info", headers={**HOST, "x-jarvis-token": "nope"}).status_code == 401)
r = client.get("/api/info", headers=AUTH)
check("guard: api with the token works", r.status_code == 200 and r.json()["name"] == "Jarvis")
check("guard: security headers are set", "default-src 'self'" in r.headers["content-security-policy"] and r.headers["x-content-type-options"] == "nosniff" and r.headers["cache-control"] == "no-store")
check("guard: the CSP forbids inline scripts", "script-src" not in r.headers["content-security-policy"] and "'unsafe-inline'" not in r.headers["content-security-policy"])
try:
    with client.websocket_connect(f"/ws?token=wrong", headers=HOST):
        refused = False
except Exception:
    refused = True
check("guard: websocket with a wrong token is refused", refused)
try:
    with client.websocket_connect(f"/ws?token={TOKEN}", headers={**HOST, "origin": "http://evil.example"}):
        refused = False
except Exception:
    refused = True
check("guard: websocket from another origin is refused", refused)

# ---------- spec ----------
spec = client.get("/api/spec", headers=AUTH).json()
check("spec: layout, themes and settings come together", {"layout", "themes", "settings_schema", "notes"} <= set(spec) and "dark" in spec["themes"])
check("spec: layout.json on disk equals the built-in default", json.loads((ui_spec.SPEC_DIR / "layout.json").read_text()) == ui_spec.DEFAULT_LAYOUT)
check("spec: theme files on disk equal the built-in themes", all(json.loads((ui_spec.SPEC_DIR / "themes" / f"{n}.json").read_text()) == t for n, t in ui_spec.DEFAULT_THEMES.items()))
check("spec: settings_schema.json on disk equals the default", json.loads((ui_spec.SPEC_DIR / "settings_schema.json").read_text()) == ui_spec.DEFAULT_SETTINGS_SCHEMA)
check("spec: a normal start has no notes", spec["notes"] == [])

# ---------- websocket flow ----------
with client.websocket_connect(f"/ws?token={TOKEN}", headers=HOST) as ws:
    event, seen = receive_until(ws, "session.started")
    check("ws: new client replays session.started", event is not None and event["data"]["name"] == "Jarvis")
    ws.send_text(json.dumps({"type": "message", "text": "tell me a joke"}))
    event, seen = receive_until(ws, "answer")
    check("ws: a message produces user.message, state and answer events", event is not None and event["data"]["text"] == "Hello there." and "user.message" in [e["type"] for e in seen])
    check("ws: the message came from the screen", any(e["type"] == "user.message" and e["data"]["source"] == "ui" for e in seen))
    ws.send_text("not json")
    ws.send_text(json.dumps(["list"]))
    ws.send_text(json.dumps({"type": "mystery", "x": 1}))
    ws.send_text(json.dumps({"type": "message", "text": "x" * (MAX_MESSAGE_CHARS + 1)}))
    event, _ = receive_until(ws, "notice")
    check("ws: odd input is ignored and a too-long message gets a notice", event is not None and "too long" in event["data"]["text"])
    ws.send_text(json.dumps({"type": "message", "text": "   "}))
    ws.send_text(json.dumps({"type": "message", "text": "again"}))
    event, seen = receive_until(ws, "answer")
    check("ws: still working after bad input", event is not None)

# replay with since
last = bus.history()[-1]["seq"]
with client.websocket_connect(f"/ws?token={TOKEN}&since={last - 1}", headers=HOST) as ws:
    event = json.loads(ws.receive_text())
    check("ws: reconnect with since only replays what was missed", event["seq"] == last)

# ---------- settings endpoint ----------
r = client.post("/api/settings", headers=AUTH, json={"key": "agent", "value": True})
check("settings: a valid change works and is saved", r.status_code == 200 and settings.get("agent") is True)
check("settings: it was announced to every client", any(e["type"] == "settings.changed" and e["data"]["key"] == "agent" for e in bus.history()))
check("settings: wrong type is refused", client.post("/api/settings", headers=AUTH, json={"key": "agent", "value": "yes"}).status_code == 400)
check("settings: unknown key is refused", client.post("/api/settings", headers=AUTH, json={"key": "rm", "value": True}).status_code == 400)
check("settings: bad choice is refused", client.post("/api/settings", headers=AUTH, json={"key": "ui_theme", "value": "purple"}).status_code == 400)
check("settings: junk body is refused", client.post("/api/settings", headers=AUTH, content="zzz").status_code == 400)
check("settings: change without token is refused", client.post("/api/settings", headers=HOST, json={"key": "agent", "value": False}).status_code == 401)
settings.set_value("agent", False)

# ---------- approvals ----------
def run_approval(action_typed, answers):
    """Start a request that needs approval in a thread; `answers` is a list of messages to send. Returns decision."""
    svc2, bus2, appr2, client2 = make()
    out = {}

    def ask():
        out["result"] = svc2.approve("unlock" if action_typed else "turn on", "lamp", "q")

    svc2.current_source = "ui"
    t = threading.Thread(target=ask)
    t.start()
    for _ in range(100):
        reqs = [e for e in bus2.history() if e["type"] == "approval.requested"]
        if reqs and appr2._pending:
            break
        time.sleep(0.02)
    req = reqs[0]
    with client2.websocket_connect(f"/ws?token={TOKEN}", headers=HOST) as ws:
        for answer in answers:
            ws.send_text(json.dumps({"type": "approval.answer", "seq": req["seq"] if answer.get("seq") is None else answer["seq"],
                                     "approved": answer["approved"], "confirm_text": answer.get("confirm_text", "")}))
            time.sleep(0.15)
    t.join(5)
    return out.get("result"), bus2


res, _ = run_approval(False, [{"approved": True}])
check("approval: yes on the screen approves", res is True)
res, _ = run_approval(False, [{"approved": False}])
check("approval: no on the screen denies", res is False)
res, b = run_approval(True, [{"approved": True}])
check("approval: typed-only without the word 'confirm' stays waiting then times out as no", res is False)
check("approval: the person was told what was missing", any(e["type"] == "notice" and "confirm" in e["data"]["text"] for e in b.history()))
res, _ = run_approval(True, [{"approved": True, "confirm_text": "yes"}, {"approved": True, "confirm_text": "Confirm"}])
check("approval: typed-only with the word 'confirm' approves", res is True)
res, _ = run_approval(False, [{"approved": True, "seq": 99999}])
check("approval: an answer for the wrong request is ignored (times out as no)", res is False)
res, _ = run_approval(False, [])
check("approval: no answer within the timeout means no", res is False)

# ---------- service: one at a time, source recorded ----------
svc3, bus3, _, _ = make()
order = []
slow = {"n": 0}


def slow_invoke(state):
    order.append("start")
    time.sleep(0.2)
    order.append("end")
    return {"answer": "ok", "route": "chat", "pending": {}, "evidence": []}


svc3._invoke = slow_invoke
threads = [threading.Thread(target=svc3.handle, args=("hello there", s)) for s in ("ui", "text")]
[t.start() for t in threads]
[t.join() for t in threads]
check("service: two clients at once are handled one after the other", order == ["start", "end", "start", "end"])
check("service: current_source returns to text afterwards", svc3.current_source == "text")

# ---------- spec robustness ----------
real_dir = ui_spec.SPEC_DIR
spec_tmp = Path(tempfile.mkdtemp(prefix="spec_"))
(spec_tmp / "themes").mkdir()
ui_spec.SPEC_DIR = spec_tmp
(spec_tmp / "layout.json").write_text("{ broken json")
layout, notes = ui_spec.load_layout()
check("spec: a damaged layout falls back to the default with a note", layout["panels"][0]["id"] == "status" and notes and (spec_tmp / "layout.json.broken").exists())
(spec_tmp / "layout.json").write_text(json.dumps({"version": 1, "panels": [
    {"id": "chat", "type": "chat", "title": "Chat", "slot": "main"},
    {"id": "weird", "type": "hologram", "title": "Weird", "slot": "main"}], "profiles": ui_spec.DEFAULT_LAYOUT["profiles"]}))
layout, notes = ui_spec.load_layout()
weird = [p for p in layout["panels"] if p["id"] == "weird"]
check("spec: an unknown panel type is kept but flagged so it shows a placeholder", weird and weird[0].get("known") is False)
check("spec: known panels are flagged known", [p for p in layout["panels"] if p["id"] == "chat"][0].get("known") is True)
(spec_tmp / "themes" / "evil.json").write_text(json.dumps({"--bg": "url(http://x/y)", "--fg": "red; } body { display:none", "--accent": "#abcdef", "bad name": "#fff", "--font": "Arial, sans-serif"}))
themes, notes = ui_spec.load_themes()
check("spec: theme tokens are cleaned (no url(), no ; or {}, no odd names)", themes["evil"]["--accent"] == "#abcdef" and themes["evil"]["--font"] == "Arial, sans-serif" and themes["evil"]["--bg"] == ui_spec.DEFAULT_THEMES["dark"]["--bg"] and themes["evil"]["--fg"] == ui_spec.DEFAULT_THEMES["dark"]["--fg"] and "bad name" not in themes["evil"] and len(notes) >= 3)
ui_spec.SPEC_DIR = real_dir

# ---------- your own changes ----------
svc, bus, approver, client = make()
layout = json.loads(json.dumps(ui_spec.DEFAULT_LAYOUT))
layout["panels"][0], layout["panels"][1] = layout["panels"][1], layout["panels"][0]
layout["panels"][4]["hidden"] = True
r = client.put("/api/layout", headers=AUTH, json={"layout": layout})
check("customise: saving a layout works", r.status_code == 200 and r.json()["ok"] and (ui_spec.USER_DIR / "layout.json").exists())
spec2 = client.get("/api/spec", headers=AUTH).json()
check("customise: the spec now uses your layout", spec2["layout"]["panels"][0]["id"] == "face" and spec2["user"]["layout"] is True)
check("customise: a hidden panel stays in the file and is flagged", [p for p in spec2["layout"]["panels"] if p["id"] == "settings"][0].get("hidden") is True)
check("customise: everyone is told to reload", any(e["type"] == "ui.changed" and e["data"]["what"] == "layout" for e in bus.history()))
check("customise: safe mode ignores your files", client.get("/api/spec?safe=1", headers=AUTH).json()["layout"]["panels"][0]["id"] == "status" and client.get("/api/spec?safe=1", headers=AUTH).json()["safe"] is True)
check("customise: a restore point was made before the change", len(ui_spec.list_history()) == 1)
no_chat = json.loads(json.dumps(layout)); [p.update(hidden=True) for p in no_chat["panels"] if p["type"] == "chat"]
r = client.put("/api/layout", headers=AUTH, json={"layout": no_chat})
check("customise: a layout with no visible conversation is refused", r.status_code == 400 and "conversation" in r.json()["message"])
check("customise: a layout that is not an object is refused", client.put("/api/layout", headers=AUTH, json={"layout": "x"}).status_code == 400)
check("customise: too many panels are refused", client.put("/api/layout", headers=AUTH, json={"layout": {"panels": [{"id": f"p{i}", "type": "chat"} for i in range(40)]}}).status_code == 400)
check("customise: an oversized request is refused", client.put("/api/layout", headers=AUTH, content="x" * 70000).status_code == 413)
check("customise: changes need the token", client.put("/api/layout", headers=HOST, json={"layout": layout}).status_code == 401)
r = client.post("/api/layout/check", headers=AUTH, json={"layout": layout})
check("customise: checking a layout does not save it", r.json()["ok"] and len(ui_spec.list_history()) == 1)
r = client.post("/api/layout/check", headers=AUTH, json={"layout": no_chat})
check("customise: checking explains what is wrong", not r.json()["ok"] and r.json()["errors"])
# a layout file damaged by hand
(ui_spec.USER_DIR / "layout.json").write_text("{ not json")
spec3 = client.get("/api/spec", headers=AUTH).json()
check("customise: a damaged layout file falls back with a note and is kept", spec3["layout"]["panels"][0]["id"] == "status" and spec3["notes"] and (ui_spec.USER_DIR / "layout.json.broken").exists())
client.put("/api/layout", headers=AUTH, json={"layout": layout})
# themes
tokens = {"--accent": "#ff8800", "--bg": "#101010", "--font": "Georgia, serif", "--bad name": "#fff", "--x": "url(http://x)"}
r = client.put("/api/theme/sunset", headers=AUTH, json={"tokens": tokens})
check("themes: saving a theme works and bad tokens are dropped with notes", r.status_code == 200 and len(r.json()["notes"]) == 2)
spec4 = client.get("/api/spec", headers=AUTH).json()
check("themes: your theme is in the spec, complete (missing tokens come from the dark theme)", spec4["themes"]["sunset"]["--accent"] == "#ff8800" and "--fg" in spec4["themes"]["sunset"] and spec4["user"]["themes"] == ["sunset"])
check("themes: the theme setting offers your theme", "sunset" in [i for i in spec4["settings_schema"] if i["key"] == "ui_theme"][0]["options"])
check("themes: choosing your theme is accepted", client.post("/api/settings", headers=AUTH, json={"key": "ui_theme", "value": "sunset"}).status_code == 200)
settings.set_value("ui_theme", "auto")
check("themes: a bad name is refused", client.put("/api/theme/Bad Name", headers=AUTH, json={"tokens": tokens}).status_code in (400, 404))
check("themes: a theme with nothing usable is refused", client.put("/api/theme/empty", headers=AUTH, json={"tokens": {"x": "y"}}).status_code == 400)
check("themes: safe mode does not load your themes", "sunset" not in client.get("/api/spec?safe=1", headers=AUTH).json()["themes"])
# history
points = client.get("/api/history", headers=AUTH).json()["points"]
check("history: restore points are listed newest first", len(points) >= 3 and points[0]["time"] >= points[-1]["time"])
first = points[-1]["id"]
r = client.post(f"/api/history/{first}/restore", headers=AUTH)
spec5 = client.get("/api/spec", headers=AUTH).json()
check("history: restoring the oldest point brings back the standard layout and no custom theme", r.status_code == 200 and spec5["user"]["layout"] is False and spec5["user"]["themes"] == [])
check("history: restoring is itself undoable", any(p["label"] == "before" for p in client.get("/api/history", headers=AUTH).json()["points"]))
check("history: a made-up restore id is refused", client.post("/api/history/../../x/restore", headers=AUTH).status_code in (400, 404, 405) and client.post("/api/history/zzz/restore", headers=AUTH).status_code == 400)
client.put("/api/layout", headers=AUTH, json={"layout": layout})
r = client.delete("/api/layout", headers=AUTH)
check("customise: reset goes back to the standard layout", r.status_code == 200 and client.get("/api/spec", headers=AUTH).json()["user"]["layout"] is False)
client.put("/api/theme/sunset", headers=AUTH, json={"tokens": tokens})
check("themes: deleting works", client.delete("/api/theme/sunset", headers=AUTH).status_code == 200 and client.delete("/api/theme/sunset", headers=AUTH).status_code == 400)
for i in range(ui_spec.HISTORY_KEEP + 5):
    ui_spec.save_user_theme("t", {"--accent": "#123456"})
check("history: old restore points are pruned", len(ui_spec.list_history()) <= ui_spec.HISTORY_KEEP)
check("customise: no leftover temporary files", not list(ui_spec.USER_DIR.rglob("*.tmp")))

# ---------- suggested changes (what the Engineer will use) ----------
svc, bus, approver, client = make()
box = svc.ui_proposals
ok, why = box.propose("", "x", layout=ui_spec.DEFAULT_LAYOUT)
check("proposals: a suggestion needs a title", not ok)
ok, why = box.propose("Nothing", "x")
check("proposals: a suggestion has to change something", not ok)
bad_layout = {"panels": [{"id": "chat", "type": "chat", "title": "C", "slot": "main", "hidden": True}]}
ok, why = box.propose("Hide chat", "x", layout=bad_layout)
check("proposals: the same layout rules apply (no hiding the conversation)", not ok and "conversation" in why)
ok, why = box.propose("Bad theme", "x", theme={"name": "x", "tokens": {"--bg": "url(http://e/x)"}})
check("proposals: the same theme rules apply", not ok)
check("proposals: nothing was published for refused suggestions", not [e for e in bus.history() if e["type"] == "ui.proposal"])
before = len(ui_spec.list_history())
before_ids = {p["id"] for p in ui_spec.list_history()}
ok, pid = box.propose(**ui_proposals.sample_proposal())
check("proposals: a valid suggestion is published and waits", ok and [e for e in bus.history() if e["type"] == "ui.proposal"][-1]["data"]["id"] == pid)
check("proposals: waiting does not change anything", len(ui_spec.list_history()) == before and not (ui_spec.USER_DIR / "themes" / "dusk.json").exists())
r = client.post(f"/api/proposals/{pid}/answer", headers=AUTH, json={"approved": False})
check("proposals: declining changes nothing", r.json()["ok"] and not (ui_spec.USER_DIR / "themes" / "dusk.json").exists() and [e for e in bus.history() if e["type"] == "ui.proposal.resolved"][-1]["data"]["approved"] is False)
check("proposals: a suggestion can be answered only once", client.post(f"/api/proposals/{pid}/answer", headers=AUTH, json={"approved": True}).status_code == 400)
ok, pid = box.propose(**ui_proposals.sample_proposal())
r = client.post(f"/api/proposals/{pid}/answer", headers=AUTH, json={"approved": True})
check("proposals: approving saves the layout and theme like a manual change", r.json()["ok"] and (ui_spec.USER_DIR / "themes" / "dusk.json").exists() and (ui_spec.USER_DIR / "layout.json").exists())
check("proposals: approving makes a restore point so it can be undone", len({p["id"] for p in ui_spec.list_history()} - before_ids) >= 2)
check("proposals: everyone is told to reload", any(e["type"] == "ui.changed" for e in bus.history()[-4:]))
client.delete("/api/layout", headers=AUTH); client.delete("/api/theme/dusk", headers=AUTH)
check("proposals: answering needs the token", client.post("/api/proposals/p1/answer", headers=HOST, json={"approved": True}).status_code == 401)
check("proposals: the sample endpoint makes a harmless suggestion", client.post("/api/proposals/sample", headers=AUTH).json()["ok"])
for i in range(ui_proposals.MAX_PENDING + 2):
    last = box.propose("More", "x", theme={"name": "t", "tokens": {"--accent": "#112233"}})
check("proposals: only a few can wait at once", box.pending().__len__() <= ui_proposals.MAX_PENDING and last[0] is False)
check("settings: the adapt switch exists and defaults on", settings.get("ui_adapt") is True and client.post("/api/settings", headers=AUTH, json={"key": "ui_adapt", "value": False}).status_code == 200)
settings.set_value("ui_adapt", True)

# ---------- the screen's code ----------
banned = re.compile(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(|new Function|setTimeout\(\s*['\"]|\.srcdoc")
bad = [f.name for f in (HERE / "ui").glob("*.js") if banned.search(f.read_text(encoding="utf-8"))]
check("screen: no script uses innerHTML, eval or similar", bad == [])
html = (HERE / "ui" / "index.html").read_text(encoding="utf-8")
check("screen: the page has no inline script or style", not re.search(r"<script(?![^>]*\bsrc=)", html) and "style=" not in html and "<style" not in html)

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
