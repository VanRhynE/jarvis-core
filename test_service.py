"""Tests for the event stream, the service and the terminal client. Run with:  python test_service.py

No Ollama, microphone, speaker or internet needed. The language model, the device
actions and the keyboard are replaced by fakes, and every file goes to a temporary folder.
"""

import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import computer  # noqa: E402
import events  # noqa: E402
import memory  # noqa: E402
import model_config  # noqa: E402
import records  # noqa: E402
import service as service_module  # noqa: E402
import settings  # noqa: E402
import speech_text  # noqa: E402
import startup_check  # noqa: E402
from events import EventBus  # noqa: E402
from service import JarvisService  # noqa: E402
from terminal_client import TerminalView  # noqa: E402

work = Path(tempfile.mkdtemp(prefix="jarvis_service_"))
os.chdir(work)
memory.MEMORY_FILE = str(work / "memory.json")
records.RECORDS_FILE = work / "records.jsonl"
model_config.MODELS_FILE = work / "models.json"
settings.SETTINGS_FILE = work / "settings.json"
speech_text.PRONUNCIATIONS_FILE = work / "pronunciations.json"
computer.CONFIG_FILE = work / "computer.json"
PLACES_DIR = work / "places"
for _p in computer.PLACES:
    (PLACES_DIR / _p.capitalize()).mkdir(parents=True, exist_ok=True)
START_DIR = work / "start" / "Programs"
START_DIR.mkdir(parents=True, exist_ok=True)
(START_DIR / "League of Legends.lnk").write_text("shortcut")
computer.place_path = lambda place: PLACES_DIR / place.capitalize()
computer.start_menu_dirs = lambda: [START_DIR]
computer.app_roots = lambda: [START_DIR]
STARTED = []
computer.start_file = lambda path: STARTED.append(path)
computer.open_url = lambda url: STARTED.append(url)

passed = failed = 0
_real_to_spoken = speech_text.to_spoken


def check(label, condition):
    global passed, failed
    if condition:
        passed += 1
        print("PASS", label)
    else:
        failed += 1
        print("FAIL", label)


# ---------- fakes ----------
EXECUTED = []
SAVED_PERSONAS = []
CLEARED = []
VOICE_CHANGES = []
startup_check.run = lambda: ["Hardware: unchanged."]
service_module.remove_stale = lambda: ["old topic"]
service_module.execute = lambda device, action: (EXECUTED.append((device, action)) or f"The {device} is now {action}. (simulated)")
service_module.needs_typed_confirmation = lambda action: action == "unlock"
service_module.clear_interests = lambda: CLEARED.append(True)
service_module.conversation_learning.learn_from_exchange = lambda q, r: [("space", 0.3)] if "rocket" in q else []

PLAIN = {"answer": "Here is a joke.", "route": "chat", "pending": {}, "evidence": [{"kind": "chat"}]}
NEXT_RESULT = {"value": PLAIN}


def fake_invoke(state):
    value = NEXT_RESULT["value"]
    if isinstance(value, Exception):
        raise value
    return value


def make(approver=None, persona=None):
    bus = EventBus()
    persona = persona if persona is not None else {"name": "Jarvis", "tone": "friendly", "voice": {"provider": "none", "speed": 1.0}, "location": None}
    svc = JarvisService(bus, persona=persona, invoke=fake_invoke, approver=approver,
                        save_persona_fn=lambda p: SAVED_PERSONAS.append(json.loads(json.dumps(p))))
    svc.on_voice_changed = lambda: VOICE_CHANGES.append(True)
    seen = []
    bus.subscribe(seen.append)
    return svc, bus, seen


def types(seen):
    return [e["type"] for e in seen]


# ---------- the bus ----------
bus = EventBus()
got = []
off = bus.subscribe(got.append)
first = bus.publish("answer", text="hi")
second = bus.publish("notice", text="x")
check("bus: events carry version, number, time, type and data", first["v"] == events.PROTOCOL_VERSION and first["seq"] == 1 and second["seq"] == 2 and first["type"] == "answer" and "time" in first and first["data"] == {"text": "hi"})
check("bus: subscribers get events in order", [e["seq"] for e in got] == [1, 2])
check("bus: a late client can replay what it missed", [e["seq"] for e in bus.history(1)] == [2] and len(bus.history()) == 2)
check("bus: events survive JSON", json.loads(events.to_json(first))["data"]["text"] == "hi")
bus.subscribe(lambda e: (_ for _ in ()).throw(RuntimeError("bad client")))
late = []
bus.subscribe(late.append)
bus.publish("notice", text="y")
check("bus: a failing client does not stop the others", len(late) == 1 and "bad client" in bus.subscriber_errors[0])
off()
bus.publish("notice", text="z")
check("bus: unsubscribed clients hear nothing more", len(got) == 3)
small = EventBus(history_size=3)
for i in range(5):
    small.publish("notice", text=str(i))
check("bus: history is limited", len(small.history()) == 3 and small.history()[0]["seq"] == 3)

# ---------- start ----------
settings.set_value("agent", False)
svc, bus, seen = make()
svc.start()
start = seen[0]
check("start: announces the session with name, notes and help", start["type"] == events.SESSION_STARTED and start["data"]["name"] == "Jarvis")
check("start: startup notes include faded interests", any("old topic" in n for n in start["data"]["notes"]) and "Hardware: unchanged." in start["data"]["notes"])
check("start: help shows whether agent mode is on", any("(now: off)" in line for line in start["data"]["help"]) and start["data"]["agent"] is False)

# ---------- a normal request ----------
svc, bus, seen = make()
svc.handle("tell me a joke")
check("request: events arrive in order", types(seen) == ["user.message", "state", "answer", "state"])
check("request: the user's message is announced", seen[0]["data"] == {"text": "tell me a joke", "source": "text"})
check("request: the answer carries route, time and record id", seen[2]["data"]["route"] == "chat" and "request_id" in seen[2]["data"] and seen[2]["data"]["text"] == "Here is a joke.")
check("request: thinking then idle", seen[1]["data"]["state"] == "thinking" and seen[3]["data"]["state"] == "idle")
check("request: the request record is saved", records.last_request()["question"] == "tell me a joke")
check("request: the conversation remembers it", svc.conversation.recent()[-1]["content"] == "Here is a joke.")
svc.handle("  hello again  ", source="voice")
check("request: input is trimmed and the source kept", seen[4]["data"] == {"text": "hello again", "source": "voice"})
check("request: every event is plain JSON", all(json.loads(events.to_json(e)) for e in seen))

# ---------- tools and fallback are visible in the stream ----------
NEXT_RESULT["value"] = {"answer": "Overcast.", "route": "agent", "pending": {}, "evidence": [
    {"kind": "agent", "steps": 2, "tools": ["get_weather"], "tainted": False, "ended": "answered"},
    {"kind": "tool", "name": "get_weather", "args": {}, "ok": True, "result": "Today: overcast"}]}
svc, bus, seen = make()
svc.handle("will it rain?")
check("tools: each tool call becomes an event before the answer", types(seen) == ["user.message", "state", "tool.call", "answer", "state"])
check("tools: the call has its name, arguments and result", seen[2]["data"] == {"name": "get_weather", "args": {}, "ok": True, "result": "Today: overcast"} and seen[3]["data"]["tools"] == ["get_weather"])
NEXT_RESULT["value"] = {"answer": "Overcast.", "route": "weather", "pending": {}, "evidence": [{"kind": "agent", "fell_back_because": "AgentError: no tool"}]}
svc, bus, seen = make()
svc.handle("will it rain?")
check("tools: a fall back to the standard workers is flagged", [e for e in seen if e["type"] == "answer"][0]["data"]["fell_back"] is True)

# ---------- learning ----------
NEXT_RESULT["value"] = PLAIN
svc, bus, seen = make()
svc.handle("tell me about the rocket launch")
learned = [e for e in seen if e["type"] == "learning"]
check("learning: a followed topic is announced after the answer", len(learned) == 1 and learned[0]["data"]["topic"] == "space" and types(seen).index("learning") > types(seen).index("answer"))

# ---------- commands ----------
svc, bus, seen = make()
svc.handle("agent on")
check("commands: a settings command is a reply, not an answer", types(seen) == ["user.message", "settings.changed", "command.reply"] and seen[2]["data"]["kind"] == "settings")
check("commands: clients are told which setting changed", seen[1]["data"] == {"key": "agent", "value": True})
check("commands: the setting really changed", settings.get("agent") is True)
check("commands: settings changes are recorded but are not 'the last request'", records.last_request()["question"] == "tell me about the rocket launch")
svc.handle("agent off")
check("commands: and back off", settings.get("agent") is False)
svc.handle("tell me a joke")
svc.handle("details")
detail = [e for e in seen if e["type"] == "command.reply"][-1]
check("commands: 'details' is a reply that is not read aloud", detail["data"]["kind"] == "session" and detail["data"]["speak"] is False and detail["data"]["text"].startswith("Request "))
svc.handle("mark good")
check("commands: marking an answer is a normal spoken reply", [e for e in seen if e["type"] == "command.reply"][-1]["data"]["speak"] is True)
result = svc.handle("quit")
check("commands: quit ends the session", result["quit"] is True and seen[-1]["type"] == "session.ended")
check("commands: other requests do not quit", svc.handle("hello")["quit"] is False)

# persona and voice
svc, bus, seen = make()
svc.handle("name: Friday")
check("persona: the name changes in place and is saved", svc.name == "Friday" and SAVED_PERSONAS[-1]["name"] == "Friday")
VOICE_CHANGES.clear()
svc.handle("speed: 1.1")
check("persona: a speed change tells the client to rebuild its voice", svc.persona["voice"]["speed"] == 1.1 and VOICE_CHANGES == [True])
svc.handle("speed: 9")
check("persona: speed is limited", svc.persona["voice"]["speed"] == 1.4)
svc.handle("speak slower")
check("persona: 'speak slower' lowers it", svc.persona["voice"]["speed"] == 1.3)
svc.handle("speed: fast")
check("persona: a bad speed is explained", "Use a number" in [e for e in seen if e["type"] == "command.reply"][-1]["data"]["text"])
svc.handle("voice: nonexistent_voice")
check("persona: an unknown voice is explained", "don't have a voice" in [e for e in seen if e["type"] == "command.reply"][-1]["data"]["text"])

# ---------- the approval gate ----------
PENDING = {"answer": "Do you want me to turn on the lounge tv?", "route": "agent",
           "pending": {"device": "lounge tv", "action": "on"}, "evidence": []}
NEXT_RESULT["value"] = PENDING
asked = []
svc, bus, seen = make(approver=lambda action, device, typed_only: (asked.append((action, device, typed_only)) or True))
EXECUTED.clear()
svc.handle("turn on the tv")
check("approval: the question follows the answer", types(seen) == ["user.message", "state", "answer", "approval.requested", "approval.resolved", "state"])
check("approval: the request names the action and device", seen[3]["data"]["action"] == "on" and seen[3]["data"]["device"] == "lounge tv" and seen[3]["data"]["question"] == "Do you want me to turn on the lounge tv?")
check("approval: yes runs the action once", EXECUTED == [("lounge tv", "on")] and seen[4]["data"]["approved"] is True and "now on" in seen[4]["data"]["text"])
EXECUTED.clear()
svc, bus, seen = make(approver=lambda a, d, t: False)
svc.handle("turn on the tv")
check("approval: no cancels and runs nothing", EXECUTED == [] and seen[-2]["data"]["approved"] is False and seen[-2]["data"]["text"] == "Okay, cancelled.")
svc, bus, seen = make(approver=None)
svc.handle("turn on the tv")
check("approval: with no client able to ask, nothing is approved", EXECUTED == [] and seen[-2]["data"]["approved"] is False)


def broken_approver(action, device, typed_only):
    raise RuntimeError("keyboard gone")


svc, bus, seen = make(approver=broken_approver)
svc.handle("turn on the tv")
check("approval: a failing approver means no", EXECUTED == [] and seen[-2]["data"]["approved"] is False)
NEXT_RESULT["value"] = {"answer": "Do you want me to unlock the front door?", "route": "agent", "pending": {"device": "front door", "action": "unlock"}, "evidence": []}
asked.clear()
svc, bus, seen = make(approver=lambda action, device, typed_only: (asked.append(typed_only) or False))
svc.handle("unlock the door")
check("approval: unlocking is flagged as keyboard-only", asked == [True] and seen[-3]["data"]["typed_only"] is True)
NEXT_RESULT["value"] = PLAIN

svc, bus, seen = make(approver=lambda a, d, t: False)
svc.handle("interest: clear")
check("approval: clearing interests asks first and respects no", CLEARED == [] and [e for e in seen if e["type"] == "command.reply"][-1]["data"]["text"] == "Okay, I kept them.")
svc, bus, seen = make(approver=lambda a, d, t: True)
svc.handle("interest: clear")
check("approval: clearing interests runs on yes", CLEARED == [True])
check("approval: and the question is closed on screens", [e["data"]["approved"] for e in seen if e["type"] == "approval.resolved"] == [True])
quiet_bus = EventBus()
quiet_out, quiet_say = [], []
TerminalView(quiet_bus, quiet_say.append, lambda: "Jarvis", out=quiet_out.append)
quiet_bus.publish("approval.resolved", action="x", device=None, approved=True, text="", spoken="")
check("terminal: an empty 'approval.resolved' prints and says nothing", quiet_out == [] and quiet_say == [])
svc, bus, seen = make(approver=None)
CLEARED.clear()
svc.handle("interest: clear")
check("approval: clearing interests with no one to ask does nothing", CLEARED == [])

# ---------- failures never crash and always say what to do ----------
NEXT_RESULT["value"] = ConnectionError("Ollama is not running")
svc, bus, seen = make()
svc.handle("hello")
failure = [e for e in seen if e["type"] == "failure"][0]["data"]
check("failure: announced instead of raised", types(seen) == ["user.message", "state", "failure", "state"])
check("failure: says what happened and what to do, as data", "Ollama is not running" in failure["what"] and len(failure["steps"]) == 3 and "ollama list" in failure["steps"][0])
check("failure: the text includes numbered steps and the details hint", "1. Check that Ollama" in failure["text"] and "'details'" in failure["text"])
check("failure: a short spoken line is provided", failure["spoken"].startswith("Something went wrong"))
check("failure: the record keeps the error", records.last_request()["route"] == "error" and "Ollama" in records.last_request()["error"])
NEXT_RESULT["value"] = PLAIN

# ---------- the terminal client ----------
printed, spoken = [], []
svc, bus, seen = make()
view = TerminalView(bus, spoken.append, lambda: svc.name, out=printed.append)
svc.start()
check("terminal: shows the ready line, notes and help", printed[0] == "Jarvis is ready." and "Hardware: unchanged." in printed and any(line.startswith("Voice:") for line in printed))
printed.clear()
svc.handle("tell me a joke")
check("terminal: answers are printed with the name", printed == ["\nJarvis: Here is a joke."])
check("terminal: and spoken", spoken == ["Here is a joke."])
printed.clear(); spoken.clear()
svc.handle("details")
check("terminal: 'details' is printed but not spoken", printed[0].startswith("\nJarvis: Request ") and spoken == [])
printed.clear(); spoken.clear()
check("terminal: 'voice off' is handled by the client", view.handle_client_command("voice off") is True and printed == ["\nJarvis: Voice is off."] and view.voice is False)
svc.handle("tell me a joke")
check("terminal: with voice off nothing is spoken", spoken == [] and printed[-1] == "\nJarvis: Here is a joke.")
printed.clear()
view.handle_client_command("voice on")
check("terminal: 'voice on' speaks", spoken == ["Voice is on."])
check("terminal: ordinary text is not a client command", view.handle_client_command("tell me a joke") is False)

order = []
NEXT_RESULT["value"] = PENDING
svc2, bus2, _ = make(approver=lambda a, d, t: (order.append(("asked", len(printed))) or True))
printed.clear(); spoken.clear()
TerminalView(bus2, spoken.append, lambda: svc2.name, out=printed.append)
svc2.handle("turn on the tv")
check("terminal: the answer is on screen before the approval is asked", order == [("asked", 1)] and printed[0] == "\nJarvis: Do you want me to turn on the lounge tv?")
check("terminal: the result of the approval is shown and spoken", printed[-1] == "\nJarvis: The lounge tv is now on. (simulated)" and spoken[-1] == "The lounge tv is now on. (simulated)")
NEXT_RESULT["value"] = ConnectionError("down")
printed.clear(); spoken.clear()
svc2.handle("hello")
check("terminal: a failure is shown in full and spoken briefly", "What to do:" in printed[0] and spoken == ["Something went wrong. I wrote down what to check."])
NEXT_RESULT["value"] = {"answer": "x", "route": "chat", "pending": {}, "evidence": []}
printed.clear()
svc2.handle("tell me about the rocket launch")
check("terminal: learning notes are printed", any(line.startswith("[learning] following 'space'") for line in printed))
printed.clear()
svc2.handle("quit")
check("terminal: quitting says goodbye", printed == ["Goodbye."])

# ---------- many clients see the same thing ----------
NEXT_RESULT["value"] = PLAIN
svc, bus, seen = make()
second_client = []
bus.subscribe(second_client.append)
svc.handle("tell me a joke")
svc.handle("agent status")
check("clients: two clients receive identical streams", second_client == seen and len(seen) > 4)
check("clients: a client that joins late can replay the same stream", bus.history() == seen)
broken_view = []
bus.subscribe(lambda e: (_ for _ in ()).throw(ValueError("client crashed")))
svc.handle("tell me a joke")
check("clients: a crashing client does not stop the service", types(seen)[-1] == "state" and len(bus.subscriber_errors) > 0)
check("clients: voice commands never reach the service", "voice off" not in [e["data"].get("text") for e in seen if e["type"] == "user.message"])

# ---------- a slow speaker must not delay other clients ----------
import time as _time  # noqa: E402

slow_spoken = []


def slow_speak(text):
    _time.sleep(0.3)
    slow_spoken.append(text)


bus_bg = EventBus()
TerminalView(bus_bg, slow_speak, lambda: "Jarvis", out=lambda t: None, background=True)
other = []
bus_bg.subscribe(other.append)
started = _time.time()
bus_bg.publish("answer", text="one", route="chat", seconds=0, request_id="a", tools=[], fell_back=False)
bus_bg.publish("answer", text="two", route="chat", seconds=0, request_id="b", tools=[], fell_back=False)
fast = _time.time() - started
check("terminal: a slow speaker does not delay other clients", fast < 0.25 and len(other) == 2)
view_bg = [s for s in [bus_bg] ][0]
_time.sleep(0.05)
check("terminal: speech happens afterwards, in order", slow_spoken == [] or slow_spoken[0] == "one")
_time.sleep(0.8)
check("terminal: everything queued does get spoken, in order", slow_spoken == ["one", "two"])

# ---------- how things are said ----------
settings.set_value("speech", "full")
svc, bus, seen = make()
spoken_lines = []
TerminalView(bus, spoken_lines.append, lambda: svc.name, out=lambda t: None)
NEXT_RESULT["value"] = {"answer": "Sunny in Parys at 21°C. Sources: BBC, News24.", "route": "chat", "pending": {}, "evidence": [{"kind": "chat"}]}
svc.handle("what is the weather in parys")
answer = [e for e in seen if e["type"] == "answer"][-1]["data"]
check("speech: the written answer is untouched", answer["text"] == "Sunny in Parys at 21°C. Sources: BBC, News24.")
check("speech: the spoken version is separate and respelled", answer["spoken"] == "Sunny in pah rayss at twenty one degrees. I got that from BBC and News24.")
check("speech: the terminal says the spoken version", spoken_lines[-1] == answer["spoken"])
NEXT_RESULT["value"] = PLAIN
reply = svc.handle("pronounce: Parys = pah rice")
check("speech: 'pronounce:' saves a pronunciation", "pah rice" in [e for e in seen if e["type"] == "command.reply"][-1]["data"]["text"] and speech_text.load()["words"]["Parys"] == "pah rice")
svc.handle("say: Parys")
said = [e for e in seen if e["type"] == "command.reply"][-1]["data"]
check("speech: 'say:' shows the respelling and says the word", said["spoken"] == "pah rice" and "pah rice" in said["text"] and spoken_lines[-1] == "pah rice")
svc.handle("pronunciations")
check("speech: 'pronunciations' lists them", "Parys" in [e for e in seen if e["type"] == "command.reply"][-1]["data"]["text"])
svc.handle("forget pronunciation Parys")
check("speech: 'forget pronunciation' removes it", "Parys" not in speech_text.load()["words"])
svc.handle("misheard: paris = Parys")
check("speech: 'misheard:' saves a correction", speech_text.load()["mishear"] == {"paris": "Parys"})
svc.handle("forget misheard paris")
check("speech: 'forget misheard' removes it", speech_text.load()["mishear"] == {})
svc.handle("speak brief")
check("speech: 'speak brief' is saved and announced", settings.get("speech") == "brief" and any(e["type"] == "settings.changed" and e["data"]["key"] == "speech" for e in seen))
NEXT_RESULT["value"] = {"answer": "One. Two. Three. Four is quite a bit longer than the others and keeps going for a while. Five.", "route": "chat", "pending": {}, "evidence": [{"kind": "chat"}]}
svc.handle("tell me a long thing")
check("speech: brief mode shortens only what is spoken", [e for e in seen if e["type"] == "answer"][-1]["data"]["spoken"].endswith("The rest is on the screen.") and "Five." in [e for e in seen if e["type"] == "answer"][-1]["data"]["text"])
svc.handle("speak in full")
check("speech: 'speak in full' goes back", settings.get("speech") == "full")
NEXT_RESULT["value"] = PLAIN
check("speech: the help mentions the new commands", any("pronounce:" in line for line in svc.help_lines()) and any("now: full" in line for line in svc.help_lines()))
check("speech: a speech problem never stops an answer", (lambda: (setattr(speech_text, "to_spoken", lambda *a, **k: 1 / 0), svc.handle("hello there"), setattr(speech_text, "to_spoken", _real_to_spoken))[1])() is not None and [e for e in seen if e["type"] == "answer"][-1]["data"]["spoken"] == "Here is a joke.")

# ---------- computer control ----------
asked = []
svc, bus, seen = make(approver=lambda action, device, typed_only: (asked.append((action, device, typed_only)) or True))
svc.handle("create a folder called Projects on the desktop")
replies = [e for e in seen if e["type"] == "command.reply"]
check("computer: a folder needs a yes by default and the question is written by code", asked == [("create folder", "Projects in Desktop", False)] and [e for e in seen if e["type"] == "approval.requested"][0]["data"]["question"] == "Do you want me to create a folder called Projects on the Desktop?")
check("computer: on yes the folder is made and the person is told", (PLACES_DIR / "Desktop" / "Projects").is_dir() and replies[-1]["data"]["text"].startswith("Done."))
check("computer: no model is involved (it works with the agent off)", types(seen)[:2] == ["user.message", "approval.requested"] and "state" not in types(seen)[:3])
closed = [e for e in seen if e["type"] == "approval.resolved"]
check("computer: after a yes the question is closed on every screen (no stuck card)", len(closed) == 1 and closed[0]["data"]["approved"] is True and closed[0]["data"]["text"] == "" and types(seen).index("approval.resolved") > types(seen).index("approval.requested"))
svc, bus, seen = make(approver=lambda a, d, t: False)
svc.handle("create a folder called Nope on the desktop")
check("computer: after a no the question is closed too", [e["data"]["approved"] for e in seen if e["type"] == "approval.resolved"] == [False])
check("computer: no cancels and nothing is made", not (PLACES_DIR / "Desktop" / "Nope").exists() and [e for e in seen if e["type"] == "command.reply"][-1]["data"]["text"] == "Okay, cancelled.")
svc, bus, seen = make(approver=None)
svc.handle("create a folder called Nobody on the desktop")
check("computer: and when nobody can answer", [e["data"]["approved"] for e in seen if e["type"] == "approval.resolved"] == [False])
check("computer: with no one to ask nothing happens", not (PLACES_DIR / "Desktop" / "Nobody").exists())
svc, bus, seen = make(approver=lambda a, d, t: True)
svc.handle("create a folder called Pics in pictures")
check("computer: a place that is not allowed is refused without even asking", not (PLACES_DIR / "Pictures" / "Pics").exists() and "allow place pictures" in [e for e in seen if e["type"] == "command.reply"][-1]["data"]["text"] and "approval.requested" not in types(seen))
asked.clear()
svc, bus, seen = make(approver=lambda a, d, t: (asked.append(a) or True))
svc.handle("allow place pictures")
check("computer: allowing a place asks first", asked == ["allow place"] and "pictures" in computer.load()["places"])
svc.handle("remove place pictures")
check("computer: taking a place away needs no question", asked == ["allow place"] and "pictures" not in computer.load()["places"])
asked.clear()
svc.handle("computer: create folder = allow")
svc.handle("create a folder called Quick on the desktop")
check("computer: once allowed it just happens", (PLACES_DIR / "Desktop" / "Quick").is_dir() and asked == ["allow more"])
svc.handle("computer: create folder = ask")

asked.clear()
svc, bus, seen = make(approver=lambda a, d, t: (asked.append((a, t)) or True))
svc.handle("launch league of legends")
check("computer: an unlisted program is not started and the person is told how to add it", STARTED == [] and "add app league of legends" in [e for e in seen if e["type"] == "command.reply"][-1]["data"]["text"] and asked == [])
svc.handle("add app league of legends")
check("computer: adding a program needs typed confirmation", asked == [("add app", True)] and "league of legends" in computer.load()["apps"])
asked.clear()
STARTED.clear()
svc.handle("launch league of legends")
check("computer: then it is started after a yes", asked == [("launch app", False)] and STARTED == [str(START_DIR / "League of Legends.lnk")])
svc, bus, seen = make(approver=lambda a, d, t: False)
STARTED.clear()
svc.handle("start league")
check("computer: a no does not start it", STARTED == [])
svc, bus, seen = make(approver=lambda a, d, t: False)
svc.handle("add app league of legends")
computer.remove_app("league of legends")
svc.handle("add app league of legends")
check("computer: a declined addition changes nothing", "league of legends" not in computer.load()["apps"] and [e for e in seen if e["type"] == "command.reply"][-1]["data"]["text"] == "Okay, I left it as it was.")
svc, bus, seen = make(approver=lambda a, d, t: True)
svc.handle("add app league of legends")
check("computer: the screen shows the path in the question", "League of Legends.lnk" in [e for e in seen if e["type"] == "approval.requested"][-1]["data"]["question"])
svc.handle("add app powershell")
check("computer: a shell cannot be added however it is asked", "powershell" not in " ".join(computer.load()["apps"]))
svc.handle("open op.gg")
check("computer: opening an approved site asks, then opens it", STARTED[-1] == "https://op.gg")
svc.handle("open the desktop")
check("computer: opening a folder needs no question by default", STARTED[-1] == str(PLACES_DIR / "Desktop") and types(seen).count("approval.requested") == 2)
svc.handle("computer")
check("computer: the settings can be read", "create folder: ask" in [e for e in seen if e["type"] == "command.reply"][-1]["data"]["text"])
check("computer: ordinary requests still reach the assistant", (svc.handle("what is a computer?"), [e for e in seen if e["type"] == "answer"])[1] != [])

# a request made through the assistant waits for the same yes
computer.apply_level("create_folder", "ask")
NEXT_RESULT["value"] = {"answer": "Do you want me to create a folder called Agent on the Desktop?", "route": "agent",
                        "pending": {"action": "create folder", "device": "Agent in Desktop",
                                    "plan": {"kind": "create_folder", "place": "desktop", "name": "Agent"},
                                    "question": "Do you want me to create a folder called Agent on the Desktop?"}, "evidence": []}
asked.clear()
svc, bus, seen = make(approver=lambda a, d, t: (asked.append((a, d, t)) or True))
svc.handle("please organise my project")
check("computer: the assistant's request is closed once, with words", [e["data"]["text"] != "" for e in seen if e["type"] == "approval.resolved"] == [True])
check("computer: the assistant's request asks with the same card", asked == [("create folder", "Agent in Desktop", False)] and types(seen).count("approval.requested") == 1)
check("computer: and runs only on yes", (PLACES_DIR / "Desktop" / "Agent").is_dir() and [e for e in seen if e["type"] == "approval.resolved"][0]["data"]["approved"] is True)
NEXT_RESULT["value"] = dict(NEXT_RESULT["value"])
(PLACES_DIR / "Desktop" / "Agent").rmdir()
svc, bus, seen = make(approver=lambda a, d, t: False)
svc.handle("please organise my project")
check("computer: a no from the assistant's request makes nothing", not (PLACES_DIR / "Desktop" / "Agent").exists())
computer.apply_level("create_folder", "never")
svc, bus, seen = make(approver=lambda a, d, t: True)
svc.handle("please organise my project")
check("computer: a setting changed while waiting is respected", not (PLACES_DIR / "Desktop" / "Agent").exists() and "do not allow" in [e for e in seen if e["type"] == "approval.resolved"][0]["data"]["text"])
computer.apply_level("create_folder", "ask")
NEXT_RESULT["value"] = PLAIN
check("computer: the help mentions it", any("create a folder" in line for line in svc.help_lines()))

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
