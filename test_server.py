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
import startup_check  # noqa: E402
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

# ---------- the screen's code ----------
banned = re.compile(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(|new Function|setTimeout\(\s*['\"]|\.srcdoc")
bad = [f.name for f in (HERE / "ui").glob("*.js") if banned.search(f.read_text(encoding="utf-8"))]
check("screen: no script uses innerHTML, eval or similar", bad == [])
html = (HERE / "ui" / "index.html").read_text(encoding="utf-8")
check("screen: the page has no inline script or style", not re.search(r"<script(?![^>]*\bsrc=)", html) and "style=" not in html and "<style" not in html)

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
