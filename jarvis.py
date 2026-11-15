import collections
import difflib
import queue
import re
import sys
import time

import numpy as np
import sounddevice as sd

from events import EventBus
from permissions import needs_typed_confirmation
import speech_text
from service import JarvisService
from terminal_client import TerminalView
from voices import get_voice, say

SAMPLE_RATE = 16000
BLOCK = 512  # about 32 ms of audio
GREETINGS = ("hey", "hi", "ok", "okay", "hello")
FILLERS = {"uh", "um", "uhh", "umm", "please", "hey", "ok", "okay"}
STOP_PHRASES = ("stop listening", "go to sleep", "stop")
YES_WORDS = {"yes", "yeah", "yep", "sure", "confirm", "okay", "ok"}
NO_WORDS = {"no", "not", "don't", "cancel", "stop", "nope"}

VOICE_CTX = {"q": None, "threshold": None}  # set while hands-free is running
_whisper = None

# The terminal is one client of the service. Everything printed or spoken below comes from events.
BUS = EventBus()
SERVICE = None
VIEW = None
PERSONA = None
VOICE = None


def known_device_names() -> list:
    try:
        from devices import device_names

        return list(device_names())
    except Exception:  # noqa: BLE001
        return []


def wake_word() -> str:
    return PERSONA["name"].split()[0].lower()


# ---------- speech out ----------
def speak(text: str) -> None:
    say(VOICE, text)


def rebuild_voice() -> None:
    global VOICE
    VOICE = get_voice(PERSONA)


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
        initial_prompt=speech_text.vocabulary(name, PERSONA.get("location"), known_device_names()),
    )
    heard = " ".join(segment.text.strip() for segment in segments).strip()
    return speech_text.fix_heard(heard)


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
    VIEW.voice = True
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

                process_request(command, source="voice")
                flush(q)
    except KeyboardInterrupt:
        print("\n(hands-free stopped)")
    except Exception as error:
        print(f"(microphone problem: {error})")
    finally:
        VOICE_CTX["q"] = None
        VOICE_CTX["threshold"] = None


# ---------- approval gate (the terminal's way of asking) ----------
def confirm(action: str, typed_only: bool = None) -> bool:
    """Ask the person to approve. Sensitive actions need the keyboard, never voice alone."""
    if typed_only is None:
        typed_only = needs_typed_confirmation(action)
    q = VOICE_CTX["q"]
    if VIEW is not None:
        VIEW.drain()   # let the question finish being spoken before listening or typing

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


WEB_APPROVER = None


def approver(action: str, device, typed_only: bool) -> bool:
    """Requests that came from the screen are answered on the screen; the rest at the keyboard."""
    if WEB_APPROVER is not None and SERVICE is not None and SERVICE.current_source == "ui":
        return WEB_APPROVER(action, device, typed_only)
    return confirm(action, typed_only)


# ---------- one request, from any input method ----------
def process_request(question: str, source: str = "text") -> bool:
    """Send one request to the service. Returns True if the program should quit."""
    if VIEW.handle_client_command(question):
        return False
    quit_now = SERVICE.handle(question, source)["quit"]
    VIEW.drain()   # the reply is spoken on its own thread; wait so the microphone never hears it
    return quit_now


def start_screen() -> None:
    """Start the desktop screen next to the terminal (python jarvis.py --ui)."""
    global WEB_APPROVER
    try:
        from server import WebApprover, open_window, start_in_thread
    except ImportError:
        print('(the screen needs two packages: run  pip install fastapi "uvicorn[standard]"  and try again)')
        return
    WEB_APPROVER = WebApprover(BUS)
    url, _stop = start_in_thread(SERVICE, WEB_APPROVER)
    print("(screen opened in", open_window(url) + ")")


def main() -> None:
    global SERVICE, VIEW, PERSONA, VOICE
    SERVICE = JarvisService(BUS, approver=approver)
    PERSONA = SERVICE.persona
    VOICE = get_voice(PERSONA)
    SERVICE.on_voice_changed = rebuild_voice
    VIEW = TerminalView(BUS, speak, lambda: PERSONA["name"], background=True)
    SERVICE.start()
    if "--ui" in sys.argv[1:]:
        start_screen()

    while True:
        question = input("\nYou: ").strip()
        source = "text"

        if not question:
            question = listen()
            if not question:
                print("(I did not catch anything.)")
                continue
            print(f"You said: {question}")
            source = "voice"

        if question.lower().strip(" .!?") in ("hands-free", "hands free"):
            hands_free()
            continue

        if process_request(question, source):
            break


if __name__ == "__main__":
    main()
