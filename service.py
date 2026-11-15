"""The Jarvis service: one request in, events out.

Everything that is not a screen, a microphone or a speaker lives here: commands,
the supervisor, the request record, the approval gate, learning. Clients (the
terminal today, a desktop window and a phone later) send text to `handle()` and
draw the events the service publishes on its bus (events.py).

The service never prints, never speaks and never reads the keyboard. That is what
lets any number of clients show the same conversation.
"""

import json
import os
import re
import threading
import time
from datetime import datetime

import conversation_learning
import computer
import module_host
import onboarding
import scan
import userprofile
import ui_spec
import records
import session
import settings
import speech_text
from ui_proposals import ProposalBox
import startup_check
from devices import execute
from events import (
    ANSWER, APPROVAL_REQUESTED, APPROVAL_RESOLVED, COMMAND_REPLY, FAILURE, LEARNING,
    SESSION_ENDED, SESSION_STARTED, SETTINGS_CHANGED, STATE, TOOL_CALL, USER_MESSAGE, EventBus,
)
from interests import (
    add_topic, block_topic, clear_interests, describe_interests, remove_by_source,
    remove_stale, remove_topic, set_learning, unblock_topic,
)
from memory import handle_command as handle_memory_text
from model_config import role
from permissions import LEVELS, load_permissions, needs_typed_confirmation, set_level
from persona import load_persona, save_persona
from web_tools import describe_place, find_place

LOG_FILE = "activity_log.jsonl"
KOKORO_NAME = re.compile(r"^[ab][fm]_\w+$")

HELP_LINES = (
    "Type a request | Enter on an empty line = talk once | hands-free = always listening",
    "Memory:      remember: ...  |  remember that ...  |  memories  |  forget N",
    "Review:      details  |  mark good  |  mark wrong: what should have happened  |  new conversation",
    "Agent:       agent on  |  agent off  (now: {agent})",
    "Interests:   interests  |  interest: security news  |  interest: remove comedy",
    "             forget conversation  |  conversation learning off",
    "Learning:    learn from youtube  |  learn from edge  |  forget youtube  |  forget edge",
    "Persona:     name: ...  |  tone: ...  |  voice: af_heart  |  speed: 1.1  |  speak slower",
    "Speech:      pronounce: Parys = pah rayss  |  say: Parys  |  pronunciations  |  misheard: paris = Parys",
    "             speak brief  |  speak in full  (now: {speech})",
    "Location:    location: Parys, South Africa",
    "Permissions: devices  |  permission: lounge tv = ask",
    "Computer:    create a folder called X on the desktop  |  open desktop  |  launch league of legends",
    "             add app league of legends  |  my apps  |  computer  |  allow site op.gg",
    "Modules:     modules  |  add module league news  |  remove module music",
    "Setup:       setup (choose a look and panels again)  |  skip setup",
    "Profile:     scan (let Jarvis look around, you review it)  |  my profile  |  forget scan  |  forget fact f12",
    "Voice:       voice on  |  voice off  |  quit",
)


def _default_invoke(state: dict) -> dict:
    from supervisor import app  # imported late: it loads the language-model libraries

    return app.invoke(state)


class JarvisService:
    def __init__(self, bus=None, persona=None, invoke=None, approver=None, save_persona_fn=None, modules_host=None, profile=None, onboarding_file=None):
        self.bus = bus or EventBus()
        self.persona = persona if persona is not None else load_persona()
        self.conversation = session.Conversation()
        self._invoke = invoke or _default_invoke
        self._save_persona = save_persona_fn or save_persona
        # approver(action, device, typed_only) -> bool. Without one, nothing is approved.
        self.approver = approver
        # Which client the current request came from ('text', 'voice', 'ui'), so approvals go back to it.
        self.current_source = "text"
        # One request at a time, whichever client it comes from.
        self._lock = threading.Lock()
        # Suggested changes to the screen (the Engineer will use this); nothing changes until approved.
        self.ui_proposals = ProposalBox(self.bus)
        # The checked module recipes and their data; the panels on the screen read from here.
        self.modules = modules_host or module_host.ModuleHost(interests=self._interest_words)
        # What Jarvis knows about the person (every fact shows where it came from) and the first-run setup state.
        self.profile = profile if profile is not None else userprofile.Profile()
        self.onboarding = onboarding.Onboarding(self.profile, onboarding_file)
        self.scan_env = None            # the real computer, unless a test gives a fake one
        self._scan_pending = None       # what the last look-around found, waiting for the person to review it
        # Called after the voice or speed changed, so a client with a speaker can rebuild its voice.
        self.on_voice_changed = lambda: None

    # ---------- small helpers ----------
    @staticmethod
    def _interest_words():
        try:
            from interests import top_topics
            return [topic for topic, _ in top_topics(20)]
        except Exception:  # noqa: BLE001 - ranking by interest is a nicety, never a reason to fail
            return []

    @property
    def name(self) -> str:
        return self.persona["name"]

    def help_lines(self) -> list:
        values = {"agent": "on" if settings.get("agent") else "off", "speech": settings.get("speech")}
        return [line.format(**values) if "{" in line else line for line in HELP_LINES]

    def _log(self, question: str, route: str, answer: str) -> None:
        entry = {"time": datetime.now().isoformat(timespec="seconds"), "question": question,
                 "worker": route, "answer": answer}
        try:
            with open(LOG_FILE, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def _spoken(self, text: str) -> str:
        """What to say out loud for a written text (the written text itself is not changed)."""
        try:
            return speech_text.to_spoken(text, brief=settings.get("speech") == "brief")
        except Exception:  # noqa: BLE001 - never let a speech problem stop an answer
            return text

    def _reply(self, text: str, kind: str, speak: bool = True, spoken: str = None) -> None:
        self.bus.publish(COMMAND_REPLY, text=text, kind=kind, speak=speak,
                         spoken=(spoken if spoken is not None else self._spoken(text)) if speak else "")

    def approve(self, action: str, device=None, question=None, typed_only=None, announce=True) -> bool:
        """Ask for approval through whichever client is attached. No client means no.

        Whatever the answer, every screen is told the question is closed (an empty
        'approval.resolved'), so a card can never stay on a screen nobody can answer.
        A caller that publishes its own 'approval.resolved' with words passes announce=False.
        """
        if typed_only is None:
            typed_only = needs_typed_confirmation(action)
        self.bus.publish(APPROVAL_REQUESTED, action=action, device=device, typed_only=typed_only,
                         question=question or f"Do you want me to {action}?")
        approved = False
        if self.approver is not None:
            try:
                approved = bool(self.approver(action, device, typed_only))
            except Exception:  # noqa: BLE001
                approved = False
        if announce:
            self.bus.publish(APPROVAL_RESOLVED, action=action, device=device, approved=approved, text="", spoken="")
        return approved

    def change_setting(self, key: str, value) -> None:
        """Change a setting and tell every client, so all screens show the same state."""
        settings.set_value(key, value)
        self.bus.publish(SETTINGS_CHANGED, key=key, value=value)

    # ---------- startup ----------
    def start(self) -> None:
        notes = list(startup_check.run())
        try:
            faded = remove_stale()
        except Exception:  # noqa: BLE001
            faded = []
        if faded:
            notes.append("Learned interests that faded because nothing refreshed them: " + ", ".join(faded))
        self.bus.publish(SESSION_STARTED, name=self.name, notes=notes, help=self.help_lines(),
                         agent=bool(settings.get("agent")))

    # ---------- settings commands ----------
    def _set_speed(self, value: float) -> str:
        value = round(max(0.7, min(1.4, value)), 2)
        self.persona["voice"]["speed"] = value
        self._save_persona(self.persona)
        self.on_voice_changed()
        return f"Okay, speaking speed is now {value}."

    def handle_speech_command(self, text: str):
        lowered = text.lower().strip(" .!?")
        match = re.match(r"^(?:pronounce|pronunciation)\s*:?\s*(.+?)\s*(?:=|\bas\b)\s*(.+)$", text.strip(), re.IGNORECASE)
        if match:
            written, spoken = match.group(1).strip(" \"'"), match.group(2).strip(" \"'")
            if not written or not spoken:
                return "Use: pronounce: Parys = pah rayss"
            speech_text.add_word(written, spoken)
            return f'Okay, I will say {written} like "{spoken}". Say "say: {written}" to hear it.'
        if lowered in ("pronunciations", "how do you say things", "my pronunciations"):
            return speech_text.describe() or "I have no special pronunciations."
        match = re.match(r"^forget pronunciation\s*:?\s*(.+)$", text.strip(), re.IGNORECASE)
        if match:
            word = match.group(1).strip(" \"'")
            if speech_text.remove_word(word):
                return f"Okay, I will say {word} the normal way."
            return f"You have no saved pronunciation for {word}."
        match = re.match(r"^(?:misheard|mishear)\s*:?\s*(.+?)\s*=\s*(.+)$", text.strip(), re.IGNORECASE)
        if match:
            heard, meant = match.group(1).strip(" \"'"), match.group(2).strip(" \"'")
            if not heard or not meant:
                return "Use: misheard: paris = Parys"
            speech_text.add_mishear(heard, meant)
            return f'Okay, when I hear "{heard}" from the microphone I will write "{meant}".'
        match = re.match(r"^forget misheard\s*:?\s*(.+)$", text.strip(), re.IGNORECASE)
        if match:
            word = match.group(1).strip(" \"'")
            return f"Okay, I will leave {word} as I hear it." if speech_text.remove_mishear(word) else f"You have no correction for {word}."
        match = re.match(r"^say\s*:\s*(.+)$", text.strip(), re.IGNORECASE | re.DOTALL)
        if match:
            said = speech_text.to_spoken(match.group(1).strip())
            return (f'I say it like this: "{said}"', said)
        if lowered in ("speak brief", "speak briefly", "brief answers", "speak in brief", "talk less"):
            self.change_setting("speech", "brief")
            return "Okay, I will say the short version and leave the rest on the screen."
        if lowered in ("speak in full", "speak fully", "full answers", "talk more"):
            self.change_setting("speech", "full")
            return "Okay, I will read the whole answer."
        return None

    def handle_persona_command(self, text: str):
        lowered = text.lower().strip(" .!?")
        if lowered.startswith("name:"):
            name = text[len("name:"):].strip()
            if not name:
                return "Write the new name after 'name:'."
            self.persona["name"] = name
            self._save_persona(self.persona)
            return f"Okay, call me {name} from now on."
        if lowered.startswith("tone:"):
            tone = text[len("tone:"):].strip()
            if not tone:
                return "Describe the tone after 'tone:'."
            self.persona["tone"] = tone
            self._save_persona(self.persona)
            return f"Okay, I will be {tone}."
        if lowered.startswith("voice:"):
            model = text[len("voice:"):].strip()
            speed = self.persona["voice"].get("speed", 1.0)
            if KOKORO_NAME.match(model):
                if not (os.path.exists("kokoro-v1.0.onnx") and os.path.exists("voices-v1.0.bin")):
                    return "The Kokoro model files are missing from the project folder."
                self.persona["voice"] = {"provider": "kokoro", "voice": model, "speed": speed}
            elif os.path.exists(f"{model}.onnx"):
                self.persona["voice"] = {"provider": "piper", "model": model, "speed": speed}
            else:
                return f"I don't have a voice called {model}. Download it first."
            self._save_persona(self.persona)
            self.on_voice_changed()
            return "Voice changed. How do I sound?"
        if lowered.startswith("speed:"):
            try:
                return self._set_speed(float(lowered[len("speed:"):].strip()))
            except ValueError:
                return "Use a number like 'speed: 1.1'."
        match = re.match(r"^(?:please )?(?:speak|talk) (slower|faster)", lowered)
        if match:
            current = self.persona["voice"].get("speed", 1.0)
            return self._set_speed(current + (0.1 if match.group(1) == "faster" else -0.1))
        return None

    def handle_location_command(self, text: str):
        if not text.lower().startswith("location:"):
            return None
        query = text[len("location:"):].strip()
        if not query:
            return "Write a town after 'location:', for example: location: Parys, South Africa"
        try:
            place = find_place(query)
        except Exception as error:  # noqa: BLE001
            return f"I couldn't look that up ({error}). I may be offline."
        if place is None:
            return f"I couldn't find {query}."
        self.persona["location"] = place
        self._save_persona(self.persona)
        return f"Okay, I will use {describe_place(place)} for the weather."

    def handle_interest_command(self, text: str):
        lowered = text.lower().strip(" .!?")
        if lowered in ("interests", "my interests", "what are my interests",
                       "what do you know about my interests"):
            return describe_interests()
        if lowered in ("learn from youtube", "learn from my youtube", "learn from my youtube history"):
            from youtube_import import learn_from_youtube

            return learn_from_youtube()
        if lowered in ("forget youtube", "forget what you learned from youtube", "forget youtube interests"):
            return f"Okay, I forgot {remove_by_source('youtube')} topics I had learned from YouTube."
        if lowered in ("learn from edge", "learn from my edge", "learn from my edge history",
                       "learn from my browser", "learn from my browser history"):
            from edge_import import learn_from_edge

            return learn_from_edge()
        if lowered in ("forget edge", "forget my edge history", "forget what you learned from edge",
                       "forget my browser", "forget browser history"):
            return f"Okay, I forgot {remove_by_source('edge history')} topics I had learned from Edge."
        if lowered in ("forget conversation", "forget conversations",
                       "forget what you learned from our conversations",
                       "forget what you learned from conversations"):
            return f"Okay, I forgot {remove_by_source('conversation')} topics I had noticed in our conversations."
        if lowered in ("conversation learning off", "stop learning from our conversations"):
            return set_learning(False)
        if lowered in ("conversation learning on", "learn from our conversations"):
            return set_learning(True)
        match = re.match(r"^(?:i'm|i am) not interested in (.+)$", lowered)
        if match:
            return block_topic(match.group(1))
        match = re.match(r"^(?:i'm|i am) interested in (.+)$", lowered)
        if match:
            return add_topic(match.group(1))
        if not lowered.startswith("interest:"):
            return None
        body = lowered[len("interest:"):].strip()
        if body == "clear":
            if self.approve("clear interests", question="Clear everything I know about your interests?"):
                clear_interests()
                return "Okay, I cleared everything I knew about your interests."
            return "Okay, I kept them."
        if body.startswith("remove "):
            return remove_topic(body[len("remove "):])
        if body.startswith("unblock "):
            return unblock_topic(body[len("unblock "):])
        if body.startswith("block "):
            return block_topic(body[len("block "):])
        match = re.match(r"^(.+?)\s*=\s*([0-9]*\.?[0-9]+)$", body)
        if match:
            return add_topic(match.group(1), float(match.group(2)))
        return add_topic(body)

    def handle_permission_command(self, text: str):
        lowered = text.lower().strip()
        if lowered == "devices":
            return "\n".join(f"{name}: {level}" for name, level in load_permissions().items())
        match = re.match(r"permission:\s*(.+?)\s*=\s*(\w+)\s*$", lowered)
        if match:
            device, level = match.group(1), match.group(2)
            if set_level(device, level):
                return f"Okay, the {device} is now set to {level}."
            return f"Use: permission: <device name> = {' / '.join(LEVELS)}"
        return None

    def run_computer_plan(self, plan: dict) -> str:
        """One computer action: check the person's settings, ask if they say to, then do it."""
        verdict, why = computer.check(plan)
        description = computer.describe(plan)
        if verdict == "deny":
            return f"I am not allowed to {description}. {why}"
        if verdict == "ask":
            if not self.approve(computer.action_word(plan), computer.target_label(plan),
                                question=f"Do you want me to {description}?", typed_only=False):
                self._log(f"declined: {description}", "computer", "cancelled")
                return "Okay, cancelled."
        message = computer.execute(plan)
        self._log(f"{'approved' if verdict == 'ask' else 'allowed'}: {description}", "computer", message)
        return message

    def handle_computer_command(self, text: str):
        intent = computer.interpret(text)
        if intent is None:
            return None
        if intent.kind == "reply":
            return intent.text
        if intent.kind == "change":
            if self.approve(intent.action, intent.device, question=intent.question, typed_only=intent.typed_only):
                return intent.apply()
            return "Okay, I left it as it was."
        return self.run_computer_plan(intent.plan)

    # ---------- first-run setup ----------
    def setup_info(self) -> dict:
        return {"needed": not self.onboarding.done, "cards": onboarding.CARDS, "answers": self.onboarding.answers()}

    def setup_answers(self, raw) -> dict:
        answers, problems = self.onboarding.save_answers(raw)
        return {"ok": True, "answers": answers, "notes": problems}

    def _setup_generate(self, seed, locks):
        return onboarding.generate(self.profile.facts(), self.modules.catalogue, self.modules.ready, seed, locks)

    def setup_previews(self, seed, locks) -> dict:
        return onboarding.public(self._setup_generate(seed, locks))

    def setup_apply(self, seed, locks, index):
        """Applies one of the previewed layouts. Modules that read local names or act ask first. Returns (ok, message)."""
        # This comes from the screen, not from the keyboard, so any question is asked on the screen.
        # (The program's approver sends a question to the screen only when the source is "ui".)
        previous, self.current_source = self.current_source, "ui"
        try:
            return self._setup_apply(seed, locks, index)
        finally:
            self.current_source = previous

    def _setup_apply(self, seed, locks, index):
        result = self._setup_generate(seed, locks)
        if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(result["previews"]):
            return False, "That layout is not available."
        chosen = result["previews"][index]
        kept, declined = [], []
        for c in chosen["modules"]:
            if c["needs_approval"] and not self.approve(
                    "add a module", c["title"],
                    question=f"Add '{c['title']}'? It will {self.modules.describe_needs(c['id'])}.", typed_only=False):
                declined.append(c["title"])
            else:
                kept.append(c)
        keep_ids = {("mod-" + c["family"])[:40] for c in kept}
        decline_ids = {("mod-" + c["family"])[:40] for c in chosen["modules"]} - keep_ids
        layout = dict(chosen["layout"])
        layout["panels"] = [p for p in layout["panels"] if p["id"] not in decline_ids]
        ok, message, _ = ui_spec.save_user_theme(chosen["theme"], chosen["tokens"])
        if not ok:
            return False, message
        ok, message, _ = ui_spec.save_user_layout(layout)
        if not ok:
            return False, message
        for c in kept:
            self.modules.enable(c["id"], approved=True)
        self.change_setting("ui_theme", chosen["theme"])
        self.onboarding.mark_done()
        self.bus.publish("ui.changed", what="setup")
        text = f"Your screen is set up: {chosen['name']}."
        if declined:
            text += " Left out because you said no: " + ", ".join(declined) + "."
        return True, text

    def setup_skip(self) -> None:
        self.onboarding.mark_done()

    def handle_setup_command(self, text: str):
        lowered = text.lower().strip(" .!?")
        if lowered in ("setup", "set up", "run setup", "run setup again", "set up jarvis", "setup jarvis", "start setup"):
            self.bus.publish("onboarding.open")
            return "Setup is open on the screen. If the screen is not open, start Jarvis with python jarvis.py --ui."
        if lowered in ("skip setup", "cancel setup"):
            self.setup_skip()
            return "Okay, I skipped setup. Say 'setup' any time to do it."
        return None

    # ---------- looking around this computer (consented, reviewed) ----------
    def scan_info(self) -> dict:
        return {"categories": [{"id": k, "label": v["label"], "help": v["help"]} for k, v in scan.CATEGORIES.items()]}

    def scan_start(self, categories) -> dict:
        """Looks only at what was picked and returns the findings. Nothing is saved until scan_commit."""
        findings = scan.run(categories, self.scan_env)
        self._scan_pending = {f["id"]: f for f in findings}
        self.bus.publish("scan.done", count=len(findings))
        return {"ok": True, "findings": findings}

    def scan_commit(self, keep) -> dict:
        """Saves the findings the person kept. Only ids from the last look-around count; no text comes from the screen."""
        pending = self._scan_pending or {}
        wanted = []
        for fid in keep if isinstance(keep, list) else []:
            if isinstance(fid, str) and fid in pending and fid not in wanted:
                wanted.append(fid)
        added = 0
        for fid in wanted:
            f = pending[fid]
            ok, _ = self.profile.add(f["kind"], f["value"], "scan:" + f["category"], weight=scan.WEIGHT, note=f["detail"])
            added += 1 if ok else 0
        self._scan_pending = None
        return {"ok": True, "added": added}

    def scan_cancel(self) -> None:
        self._scan_pending = None

    def handle_profile_command(self, text: str):
        lowered = text.lower().strip(" .!?")
        if lowered in ("scan", "scan my computer", "scan this computer", "look around", "let jarvis look around"):
            self.bus.publish("scan.open")
            return "The look-around is open on the screen. You choose what I may look at and review everything before it is saved."
        if lowered in ("my profile", "profile", "what do you know about me", "what do you know about me?"):
            facts = sorted(self.profile.facts(), key=lambda f: (f["kind"], f["value"].lower()))
            if not facts:
                return "I do not know anything about you yet. Say 'setup' to tell me, or 'scan' to let me look around."
            lines = ["What I know (say 'forget fact f1' to remove one, 'forget scan' to remove everything I saw):"]
            for f in facts[:60]:
                how = ", ".join("you told me" if s == "stated" else "from our chat" if s == "chat" else "I noticed" if s == "learned"
                                else "look-around: " + s[5:].replace("_", " ") for s in f["sources"])
                lines.append(f"  {f['id']}  {f['kind']}: {f['value']}  ({how})")
            if len(facts) > 60:
                lines.append(f"  ... and {len(facts) - 60} more")
            return "\n".join(lines)
        if lowered in ("forget scan", "forget what you scanned", "forget the scan", "forget what you saw"):
            sources = sorted({s for f in self.profile.facts() for s in f["sources"] if s.startswith("scan:")})
            removed = []
            for source in sources:
                removed += self.profile.delete_source(source)
            return f"Forgot {len(set(removed))} thing(s) I learned by looking around." if removed else "I have nothing from a look-around to forget."
        match = re.match(r"^forget (?:fact|profile)\s+(f\d+)$", lowered)
        if match:
            fid = match.group(1)
            facts = {f["id"]: f for f in self.profile.facts()}
            if fid not in facts:
                return "I do not have a fact with that number. Say 'my profile' to see them."
            removed = self.profile.delete(fid)
            extra = len(removed) - 1
            return f"Forgot '{facts[fid]['value']}'" + (f" and {extra} thing(s) concluded from it." if extra else ".")
        return None

    # ---------- modules ----------
    def add_module(self, name: str, approved: bool = False):
        """Turns a module on and puts its panel on the screen. Returns (ok, message)."""
        ok, message, mid = self.modules.enable(name, approved)
        if not ok:
            return False, message
        entry = self.modules.catalogue[mid]
        family = entry["manifest"]["family"]
        panel_id = ("mod-" + family)[:40]
        layout, _ = ui_spec.load_layout()
        panels = [p for p in layout["panels"] if p["id"] != panel_id]
        panels.append({"id": panel_id, "type": "module", "title": entry["manifest"]["title"], "slot": "side",
                       "options": {"family": family}})
        saved, saved_message, _ = ui_spec.save_user_layout({**layout, "panels": panels})
        if not saved:
            self.modules.disable(name)
            return False, saved_message
        self.bus.publish("ui.changed", what="layout")
        return True, f"{message} It is on your screen now."

    def remove_module(self, name: str):
        ok, message, mid = self.modules.disable(name)
        if not ok:
            return False, message
        family = self.modules.catalogue[mid]["manifest"]["family"]
        panel_id = ("mod-" + family)[:40]
        layout, _ = ui_spec.load_layout()
        panels = [p for p in layout["panels"] if p["id"] != panel_id]
        if len(panels) != len(layout["panels"]):
            saved, saved_message, _ = ui_spec.save_user_layout({**layout, "panels": panels})
            if not saved:
                return False, saved_message
            self.bus.publish("ui.changed", what="layout")
        return True, message

    def handle_module_command(self, text: str):
        lowered = text.lower().strip(" .!?")
        if lowered in ("modules", "my modules", "list modules", "show modules", "what modules do you have"):
            rows = self.modules.status()
            if not rows:
                return "I have no modules yet."
            lines = ["Modules (say 'add module NAME' or 'remove module NAME'):"]
            for row in rows:
                state = "on" if row["enabled"] else ("ready" if row["auto_ok"] else "needs approval")
                lines.append(f"  {row['title']}  [{state}]  - {row['needs']}")
            return "\n".join(lines)
        match = re.match(r"^(?:please\s+)?(add|remove|turn on|turn off)\s+(?:the\s+)?(.+?)\s+module$", lowered) \
            or re.match(r"^(?:please\s+)?(add|remove)\s+module[: ]\s*(.+)$", lowered)
        if not match:
            return None
        verb, name = match.group(1), match.group(2)
        if verb in ("remove", "turn off"):
            return self.remove_module(name)[1]
        mid = self.modules.find(name)
        if mid is None:
            return "I do not have a module called that. Say 'modules' to see the list."
        entry = self.modules.catalogue[mid]
        approved = False
        if not entry["permissions"]["auto_ok"]:
            title = entry["manifest"]["title"]
            if not self.approve("add a module", title,
                                question=f"Add '{title}'? It will {self.modules.describe_needs(mid)}.", typed_only=False):
                return "Okay, I did not add it."
            approved = True
        return self.add_module(name, approved)[1]

    def handle_memory_command(self, text: str):
        return handle_memory_text(text)

    def handle_agent_command(self, text: str):
        lowered = text.lower().strip(" .!?")
        if lowered in ("agent on", "agent mode on", "turn agent on"):
            self.change_setting("agent", True)
            return ("Agent mode is on. I will choose my own tools, and I can chain them in one answer. "
                    "If anything goes wrong I fall back to the standard workers. Say 'agent off' to go back.")
        if lowered in ("agent off", "agent mode off", "turn agent off"):
            self.change_setting("agent", False)
            return "Agent mode is off. I am using the standard workers."
        if lowered in ("agent", "agent status", "agent mode"):
            return ("Agent mode is " + ("on" if settings.get("agent") else "off")
                    + ". Say 'agent on' or 'agent off' to change it.")
        return None

    # ---------- one request ----------
    def handle(self, question: str, source: str = "text") -> dict:
        """Handle one request from any client. Returns {"quit": bool}. One at a time."""
        with self._lock:
            self.current_source = source
            try:
                return self._handle(question.strip(), source)
            finally:
                self.current_source = "text"

    def _handle(self, question: str, source: str) -> dict:
        self.bus.publish(USER_MESSAGE, text=question, source=source)
        lowered = question.lower().strip(" .!?")

        if lowered in ("quit", "exit"):
            self.bus.publish(SESSION_ENDED)
            return {"quit": True}

        # These look back at the conversation and are not requests themselves.
        reply = session.handle_command(question, self.conversation)
        if reply is not None:
            self._reply(reply, "session", speak=not reply.startswith("Request "))
            return {"quit": False}

        handlers = (self.handle_speech_command, self.handle_persona_command, self.handle_location_command, self.handle_interest_command,
                    self.handle_permission_command, self.handle_computer_command, self.handle_setup_command, self.handle_profile_command, self.handle_module_command, self.handle_memory_command,
                    self.handle_agent_command)
        for handler in handlers:
            reply = handler(question)
            if reply is not None:
                spoken = None
                if isinstance(reply, tuple):          # (what to show, what to say)
                    reply, spoken = reply
                self._reply(reply, "settings", spoken=spoken)
                self._log(question, "settings", reply)
                # Kept, but 'details' and 'mark' look at the last answer, not at settings.
                records.save(records.new_record(question, "settings", reply, 0))
                return {"quit": False}

        self._answer(question)
        return {"quit": False}

    def _answer(self, question: str) -> None:
        self.bus.publish(STATE, state="thinking")
        started = time.time()
        failure = None
        result = None
        with records.capture() as worker_log:
            try:
                result = self._invoke({"question": question, "history": self.conversation.recent()})
            except Exception as error:  # noqa: BLE001
                failure = f"{type(error).__name__}: {error}"
        seconds = time.time() - started

        if result is None:
            steps = [
                "Check that Ollama is running: open a new window and run  ollama list",
                "Ask me again.",
                "If it keeps happening, run  python hardware_profile.py  to check the model.",
            ]
            what = f"Something went wrong while I was working on that ({failure[:160]})."
            text = what + "\nWhat to do:\n" + "\n".join(f"  {i}. {s}" for i, s in enumerate(steps, 1)) \
                + "\nSay 'details' to see what I recorded."
            record = records.new_record(question, "error", text, seconds, role("thinking")["model"],
                                        log=worker_log, error=failure)
            records.save(record)
            self.conversation.last_id = record["id"]
            self.bus.publish(FAILURE, kind="request", what=what, steps=steps, text=text,
                             spoken="Something went wrong. I wrote down what to check.", request_id=record["id"])
            self.bus.publish(STATE, state="idle")
            return

        evidence = result.get("evidence") or []
        record = records.new_record(question, result["route"], result["answer"], seconds,
                                    role("thinking")["model"], evidence=evidence, log=worker_log)
        records.save(record)
        self.conversation.last_id = record["id"]
        self.conversation.add(question, result["answer"], result["route"])
        self._log(question, result["route"], result["answer"])

        tools = []
        fell_back = False
        for entry in evidence:
            if isinstance(entry, dict) and entry.get("kind") == "tool":
                tools.append(entry.get("name"))
                self.bus.publish(TOOL_CALL, name=entry.get("name"), args=entry.get("args"),
                                 ok=entry.get("ok"), result=entry.get("result"))
            if isinstance(entry, dict) and entry.get("kind") == "agent" and entry.get("fell_back_because"):
                fell_back = True
        self.bus.publish(ANSWER, text=result["answer"], spoken=self._spoken(result["answer"]), route=result["route"],
                         seconds=round(seconds, 2), request_id=record["id"], tools=tools, fell_back=fell_back)

        pending = result.get("pending")
        if pending:
            phrase_question = result["answer"]
            is_computer = bool(pending.get("plan"))
            approved = self.approve(pending["action"], pending["device"], question=phrase_question,
                                    typed_only=False if is_computer else None, announce=False)
            if approved:
                message = computer.execute(pending["plan"]) if is_computer else execute(pending["device"], pending["action"])
                self._log(f"approved: {pending['action']} {pending['device']}", "computer" if is_computer else "home", message)
            else:
                message = "Okay, cancelled."
                self._log(f"declined: {pending['action']} {pending['device']}", "home", message)
            self.bus.publish(APPROVAL_RESOLVED, action=pending["action"], device=pending["device"],
                             approved=approved, text=message, spoken=self._spoken(message))

        self.bus.publish(STATE, state="idle")

        # Last, so it never delays the answer: note what the question was about.
        for topic, weight in conversation_learning.learn_from_exchange(question, result["route"]):
            self.bus.publish(LEARNING, topic=topic, weight=weight,
                             text=f"[learning] following '{topic}' ({weight}). Say 'interests' to review.")
