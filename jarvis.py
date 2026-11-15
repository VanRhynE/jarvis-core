import collections
import difflib
import json
import os
import queue
import re
import time
from datetime import datetime

import numpy as np
import sounddevice as sd

import conversation_learning
import records
import session
import settings
import startup_check
from devices import execute
from edge_import import learn_from_edge
from interests import (
    add_topic,
    block_topic,
    clear_interests,
    describe_interests,
    remove_by_source,
    remove_stale,
    remove_topic,
    set_learning,
    unblock_topic,
)
from memory import handle_command as handle_memory_text
from model_config import role
from permissions import LEVELS, load_permissions, needs_typed_confirmation, set_level
from persona import load_persona, save_persona
from supervisor import app
from voices import get_voice, say
from web_tools import describe_place, find_place
from youtube_import import learn_from_youtube

LOG_FILE = "activity_log.jsonl"
SAMPLE_RATE = 16000
BLOCK = 512  # about 32 ms of audio
GREETINGS = ("hey", "hi", "ok", "okay", "hello")
FILLERS = {"uh", "um", "uhh", "umm", "please", "hey", "ok", "okay"}
STOP_PHRASES = ("stop listening", "go to sleep", "stop")
YES_WORDS = {"yes", "yeah", "yep", "sure", "confirm", "okay", "ok"}
NO_WORDS = {"no", "not", "don't", "cancel", "stop", "nope"}
KOKORO_NAME = re.compile(r"^[ab][fm]_\w+$")

STATE = {"voice": True}
CONVERSATION = session.Conversation()
VOICE_CTX = {"q": None, "threshold": None}  # set while hands-free is running
PERSONA = load_persona()
VOICE = get_voice(PERSONA)
_whisper = None


def wake_word() -> str:
    return PERSONA["name"].split()[0].lower()


# ---------- logging ----------
def log_event(question: str, route: str, answer: str) -> None:
    entry = {
        "time": datetime.now().isoformat(timespec="seconds"),
        "question": question,
        "worker": route,
        "answer": answer,
    }
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


# ---------- speech out ----------
def speak(text: str) -> None:
    say(VOICE, text)


# ---------- speech in ----------
def get_whisper():
    global _whisper
    if _whisper is None:
        print("(loading speech model...)")
        from faster_whisper import WhisperModel

        _whisper = WhisperModel("small", device="cpu", compute_type="int8")
    return _whisper


def transcribe(audio: np.ndarray) -> str:
    name = PERSONA["name"]
    segments, _ = get_whisper().transcribe(
        audio,
        language="en",
        vad_filter=True,
        initial_prompt=f"{name}, hey {name}.",
    )
    return " ".join(segment.text.strip() for segment in segments).strip()


def listen() -> str:
    """Press-to-talk: the caller waits for Enter to start, Enter stops here."""
    frames = []

    def callback(indata, frame_count, time_info, status):
        frames.append(indata.copy())

    try:
        with sd.InputStream(
            samplerate=SAMPLE_RATE, channels=1, dtype="float32", callback=callback
        ):
            input("Listening... speak, then press Enter to stop.")
    except Exception as error:
        print(f"(microphone problem: {error})")
        return ""

    if not frames:
        return ""
    audio = np.concatenate(frames).flatten()
    if audio.size < SAMPLE_RATE // 2:
        return ""
    return transcribe(audio)


# ---------- hands-free ----------
def flush(q: "queue.Queue") -> None:
    while not q.empty():
        try:
            q.get_nowait()
        except queue.Empty:
            break


def calibrate(q: "queue.Queue") -> float:
    print("(measuring background noise, stay quiet for a second...)")
    levels = []
    end = time.time() + 1.2
    while time.time() < end:
        try:
            block = q.get(timeout=0.5)
        except queue.Empty:
            continue
        levels.append(float(np.sqrt(np.mean(block ** 2))))
    ambient = float(np.mean(levels)) if levels else 0.005
    return max(0.012, ambient * 3)


def capture_utterance(q: "queue.Queue", threshold: float, max_wait=None):
    """Collect one spoken phrase. Returns None if nobody spoke within max_wait."""
    preroll = collections.deque(maxlen=10)
    frames = []
    started = False
    silent_blocks = 0
    begin = time.time()

    while True:
        try:
            block = q.get(timeout=0.5)
        except queue.Empty:
            if max_wait and not started and time.time() - begin > max_wait:
                return None
            continue

        level = float(np.sqrt(np.mean(block ** 2)))

        if not started:
            preroll.append(block)
            if level > threshold:
                started = True
                frames = list(preroll)
                silent_blocks = 0
            elif max_wait and time.time() - begin > max_wait:
                return None
        else:
            frames.append(block)
            silent_blocks = silent_blocks + 1 if level < threshold else 0
            if silent_blocks >= 25 or len(frames) >= 470:  # 0.8 s quiet or 15 s max
                break

    audio = np.concatenate(frames).flatten()
    if audio.size < int(SAMPLE_RATE * 0.4):
        return np.array([], dtype=np.float32)
    return audio


def strip_wake_word(text: str):
    """Return the request after the wake word, '' if only the wake word, None if absent."""
    target = wake_word()
    matches = list(re.finditer(r"[A-Za-z']+", text))
    for i, match in enumerate(matches[:3]):
        ratio = difflib.SequenceMatcher(None, match.group().lower(), target).ratio()
        if ratio < 0.75:
            continue
        if i > 0 and matches[i - 1].group().lower() not in GREETINGS:
            continue
        return text[match.end():].lstrip(" ,.!?:;-").strip()
    return None


def normalize_command(command: str) -> str:
    """Lowercase, drop punctuation, fillers and a repeated wake word."""
    cleaned = re.sub(r"[^\w\s']", " ", command.lower())
    target = wake_word()
    words = [w for w in cleaned.split() if w not in FILLERS and w != target]
    return " ".join(words)


def hands_free() -> None:
    STATE["voice"] = True
    get_whisper()
    q: "queue.Queue" = queue.Queue()

    def callback(indata, frame_count, time_info, status):
        q.put(indata[:, 0].copy())

    try:
        with sd.InputStream(
            samplerate=SAMPLE_RATE,
            channels=1,
            dtype="float32",
            blocksize=BLOCK,
            callback=callback,
        ):
            threshold = calibrate(q)
            VOICE_CTX["q"] = q
            VOICE_CTX["threshold"] = threshold
            name = PERSONA["name"]
            print(f"(ready, volume threshold {threshold:.3f})")
            print(f"Say '{name}, ...' to talk. Say '{name}, stop listening' or press Ctrl+C to leave.")
            speak("I'm listening.")
            flush(q)

            while True:
                audio = capture_utterance(q, threshold)
                if audio is None or audio.size == 0:
                    continue
                text = transcribe(audio)
                if not text:
                    continue
                print(f"(heard: {text})")

                command = strip_wake_word(text)
                if command is None:
                    continue  # not addressed to the assistant, ignore

                if command == "":
                    speak("Yes?")
                    flush(q)
                    audio = capture_utterance(q, threshold, max_wait=6)
                    if audio is None or audio.size == 0:
                        continue
                    command = transcribe(audio)
                    if not command:
                        continue

                print(f"You said: {command}")
                if normalize_command(command) in STOP_PHRASES:
                    speak("Okay, I stopped listening.")
                    return

                process_request(command)
                flush(q)
    except KeyboardInterrupt:
        print("\n(hands-free stopped)")
    except Exception as error:
        print(f"(microphone problem: {error})")
    finally:
        VOICE_CTX["q"] = None
        VOICE_CTX["threshold"] = None


# ---------- approval gate ----------
def confirm(action: str) -> bool:
    """Ask the person to approve. Sensitive actions need the keyboard, never voice alone."""
    typed_only = needs_typed_confirmation(action)
    q = VOICE_CTX["q"]

    if q is not None and not typed_only:
        flush(q)
        audio = capture_utterance(q, VOICE_CTX["threshold"], max_wait=8)
        if audio is None or audio.size == 0:
            return False
        reply = transcribe(audio).lower()
        print(f"(heard: {reply})")
        words = set(re.findall(r"[a-z']+", reply))
        return bool(words & YES_WORDS) and not (words & NO_WORDS)

    if q is not None:
        speak("That needs your confirmation on the keyboard.")
    answer = input("Confirm? (yes/no): ").strip().lower()
    if q is not None:
        flush(q)
    return answer in ("y", "yes")


# ---------- settings commands ----------
def set_speed(value: float) -> str:
    global VOICE
    value = round(max(0.7, min(1.4, value)), 2)
    PERSONA["voice"]["speed"] = value
    save_persona(PERSONA)
    VOICE = get_voice(PERSONA)
    return f"Okay, speaking speed is now {value}."


def handle_persona_command(text: str):
    global VOICE
    lowered = text.lower().strip(" .!?")

    if lowered.startswith("name:"):
        name = text[len("name:"):].strip()
        if not name:
            return "Write the new name after 'name:'."
        PERSONA["name"] = name
        save_persona(PERSONA)
        return f"Okay, call me {name} from now on."

    if lowered.startswith("tone:"):
        tone = text[len("tone:"):].strip()
        if not tone:
            return "Describe the tone after 'tone:'."
        PERSONA["tone"] = tone
        save_persona(PERSONA)
        return f"Okay, I will be {tone}."

    if lowered.startswith("voice:"):
        model = text[len("voice:"):].strip()
        speed = PERSONA["voice"].get("speed", 1.0)
        if KOKORO_NAME.match(model):
            if not (os.path.exists("kokoro-v1.0.onnx") and os.path.exists("voices-v1.0.bin")):
                return "The Kokoro model files are missing from the project folder."
            PERSONA["voice"] = {"provider": "kokoro", "voice": model, "speed": speed}
        elif os.path.exists(f"{model}.onnx"):
            PERSONA["voice"] = {"provider": "piper", "model": model, "speed": speed}
        else:
            return f"I don't have a voice called {model}. Download it first."
        save_persona(PERSONA)
        VOICE = get_voice(PERSONA)
        return "Voice changed. How do I sound?"

    if lowered.startswith("speed:"):
        try:
            return set_speed(float(lowered[len("speed:"):].strip()))
        except ValueError:
            return "Use a number like 'speed: 1.1'."

    match = re.match(r"^(?:please )?(?:speak|talk) (slower|faster)", lowered)
    if match:
        current = PERSONA["voice"].get("speed", 1.0)
        return set_speed(current + (0.1 if match.group(1) == "faster" else -0.1))

    return None


def handle_location_command(text: str):
    if not text.lower().startswith("location:"):
        return None
    query = text[len("location:"):].strip()
    if not query:
        return "Write a town after 'location:', for example: location: Parys, South Africa"
    try:
        place = find_place(query)
    except Exception as error:
        return f"I couldn't look that up ({error}). I may be offline."
    if place is None:
        return f"I couldn't find {query}."
    PERSONA["location"] = place
    save_persona(PERSONA)
    return f"Okay, I will use {describe_place(place)} for the weather."


def handle_interest_command(text: str):
    lowered = text.lower().strip(" .!?")

    if lowered in (
        "interests",
        "my interests",
        "what are my interests",
        "what do you know about my interests",
    ):
        return describe_interests()

    if lowered in ("learn from youtube", "learn from my youtube", "learn from my youtube history"):
        return learn_from_youtube()

    if lowered in ("forget youtube", "forget what you learned from youtube", "forget youtube interests"):
        removed = remove_by_source("youtube")
        return f"Okay, I forgot {removed} topics I had learned from YouTube."

    if lowered in (
        "learn from edge",
        "learn from my edge",
        "learn from my edge history",
        "learn from my browser",
        "learn from my browser history",
    ):
        return learn_from_edge()

    if lowered in (
        "forget edge",
        "forget my edge history",
        "forget what you learned from edge",
        "forget my browser",
        "forget browser history",
    ):
        removed = remove_by_source("edge history")
        return f"Okay, I forgot {removed} topics I had learned from Edge."

    if lowered in (
        "forget conversation",
        "forget conversations",
        "forget what you learned from our conversations",
        "forget what you learned from conversations",
    ):
        removed = remove_by_source("conversation")
        return f"Okay, I forgot {removed} topics I had noticed in our conversations."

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
        if confirm("clear interests"):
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


def handle_permission_command(text: str):
    lowered = text.lower().strip()

    if lowered == "devices":
        lines = [f"{name}: {level}" for name, level in load_permissions().items()]
        return "\n".join(lines)

    match = re.match(r"permission:\s*(.+?)\s*=\s*(\w+)\s*$", lowered)
    if match:
        device, level = match.group(1), match.group(2)
        if set_level(device, level):
            return f"Okay, the {device} is now set to {level}."
        return f"Use: permission: <device name> = {' / '.join(LEVELS)}"

    return None


def handle_memory_command(text: str):
    return handle_memory_text(text)


def handle_agent_command(text: str):
    lowered = text.lower().strip(" .!?")
    if lowered in ("agent on", "agent mode on", "turn agent on"):
        settings.set_value("agent", True)
        return (
            "Agent mode is on. I will choose my own tools, and I can chain them in one answer. "
            "If anything goes wrong I fall back to the standard workers. Say 'agent off' to go back."
        )
    if lowered in ("agent off", "agent mode off", "turn agent off"):
        settings.set_value("agent", False)
        return "Agent mode is off. I am using the standard workers."
    if lowered in ("agent", "agent status", "agent mode"):
        return "Agent mode is " + ("on" if settings.get("agent") else "off") + ". Say 'agent on' or 'agent off' to change it."
    return None


def handle_session_command(text: str):
    return session.handle_command(text, CONVERSATION)


# ---------- one request, from any input method ----------
def process_request(question: str) -> bool:
    """Handle one request. Returns True if the program should quit."""
    lowered = question.lower().strip(" .!?")
    name = PERSONA["name"]

    if lowered in ("quit", "exit"):
        print("Goodbye.")
        return True
    if lowered == "voice off":
        STATE["voice"] = False
        print(f"\n{name}: Voice is off.")
        return False
    if lowered == "voice on":
        STATE["voice"] = True
        print(f"\n{name}: Voice is on.")
        speak("Voice is on.")
        return False

    # These look back at the conversation and are not requests themselves.
    reply = handle_session_command(question)
    if reply is not None:
        print(f"\n{name}: {reply}")
        if STATE["voice"] and not reply.startswith("Request "):
            speak(reply)
        return False

    handlers = (
        handle_persona_command,
        handle_location_command,
        handle_interest_command,
        handle_permission_command,
        handle_memory_command,
        handle_agent_command,
    )
    for handler in handlers:
        reply = handler(question)
        if reply is not None:
            print(f"\n{PERSONA['name']}: {reply}")
            log_event(question, "settings", reply)
            record = records.new_record(question, "settings", reply, 0)
            records.save(record)  # kept, but 'details' and 'mark' look at the last answer, not at settings
            if STATE["voice"]:
                speak(reply)
            return False

    started = time.time()
    failure = None
    result = None
    with records.capture() as worker_log:
        try:
            result = app.invoke({"question": question, "history": CONVERSATION.recent()})
        except Exception as error:
            failure = f"{type(error).__name__}: {error}"
    seconds = time.time() - started

    if result is None:
        answer = (
            "Something went wrong while I was working on that "
            f"({failure[:160]}).\n"
            "What to do:\n"
            "  1. Check that Ollama is running: open a new window and run  ollama list\n"
            "  2. Ask me again.\n"
            "  3. If it keeps happening, run  python hardware_profile.py  to check the model.\n"
            "Say 'details' to see what I recorded."
        )
        print(f"\n{name}: {answer}")
        record = records.new_record(
            question, "error", answer, seconds, role("thinking")["model"], log=worker_log, error=failure
        )
        records.save(record)
        CONVERSATION.last_id = record["id"]
        if STATE["voice"]:
            speak("Something went wrong. I wrote down what to check.")
        return False

    print(f"\n{name}: {result['answer']}")
    log_event(question, result["route"], result["answer"])
    record = records.new_record(
        question,
        result["route"],
        result["answer"],
        seconds,
        role("thinking")["model"],
        evidence=result.get("evidence"),
        log=worker_log,
    )
    records.save(record)
    CONVERSATION.last_id = record["id"]
    CONVERSATION.add(question, result["answer"], result["route"])
    if STATE["voice"]:
        speak(result["answer"])

    pending = result.get("pending")
    if pending:
        approved = confirm(pending["action"])
        if approved:
            message = execute(pending["device"], pending["action"])
            log_event(f"approved: {pending['action']} {pending['device']}", "home", message)
        else:
            message = "Okay, cancelled."
            log_event(f"declined: {pending['action']} {pending['device']}", "home", message)
        print(f"\n{name}: {message}")
        if STATE["voice"]:
            speak(message)

    # Last, so it never delays the answer: note what the question was about.
    for topic, weight in conversation_learning.learn_from_exchange(question, result["route"]):
        print(f"[learning] following '{topic}' ({weight}). Say 'interests' to review.")

    return False


def main() -> None:
    notes = startup_check.run()
    try:
        faded = remove_stale()
    except Exception:  # noqa: BLE001
        faded = []
    if faded:
        notes.append("Learned interests that faded because nothing refreshed them: " + ", ".join(faded))
    print(f"{PERSONA['name']} is ready.")
    for line in notes:
        print(line)
    print("Type a request | Enter on an empty line = talk once | hands-free = always listening")
    print("Memory:      remember: ...  |  remember that ...  |  memories  |  forget N")
    print("Review:      details  |  mark good  |  mark wrong: what should have happened  |  new conversation")
    print(f"Agent:       agent on  |  agent off  (now: {'on' if settings.get('agent') else 'off'})")
    print("Interests:   interests  |  interest: security news  |  interest: remove comedy")
    print("             forget conversation  |  conversation learning off")
    print("Learning:    learn from youtube  |  learn from edge  |  forget youtube  |  forget edge")
    print("Persona:     name: ...  |  tone: ...  |  voice: af_heart  |  speed: 1.1  |  speak slower")
    print("Location:    location: Parys, South Africa")
    print("Permissions: devices  |  permission: lounge tv = ask")
    print("Voice:       voice on  |  voice off  |  quit")
    while True:
        question = input("\nYou: ").strip()

        if not question:
            question = listen()
            if not question:
                print("(I did not catch anything.)")
                continue
            print(f"You said: {question}")

        if question.lower().strip(" .!?") in ("hands-free", "hands free"):
            hands_free()
            continue

        if process_request(question):
            break


if __name__ == "__main__":
    main()
