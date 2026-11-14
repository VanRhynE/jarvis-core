import queue
import re
import threading

import numpy as np
import pyttsx3
import sounddevice as sd


# ---------- text preparation ----------
def clean_for_speech(text: str) -> str:
    t = re.sub(r"https?://\S+", "", text)
    t = re.sub(r"[\U0001F300-\U0001FAFF\u2600-\u27BF\u200d\ufe0f]", "", t)
    t = re.sub(r"(\d+(?:\.\d+)?)\s*°\s*C\b", r"\1 degrees Celsius", t)
    t = re.sub(r"(\d+(?:\.\d+)?)\s*°", r"\1 degrees", t)
    t = re.sub(r"(\d+(?:\.\d+)?)\s*km/h", r"\1 kilometres per hour", t)
    t = re.sub(r"(\d+(?:\.\d+)?)\s*mm\b", r"\1 millimetres", t)
    t = re.sub(r"(\d+(?:\.\d+)?)\s*%", r"\1 percent", t)
    t = re.sub(r"(\d+)\.0\b", r"\1", t)
    t = t.replace("&", " and ").replace("e.g.", "for example").replace("i.e.", "that is")
    t = re.sub(r"^\s*[-•]\s+", "", t, flags=re.M)
    t = re.sub(r"[*#`_>|~]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def split_sentences(text: str, limit: int = 500) -> list:
    parts = re.split(r"(?<=[.!?])\s+", text)
    merged = []
    buffer = ""
    for part in parts:
        buffer = f"{buffer} {part}".strip()
        if len(buffer) >= 40:
            merged.append(buffer)
            buffer = ""
    if buffer:
        merged.append(buffer)

    result = []
    total = 0
    for sentence in merged:
        if result and total + len(sentence) > limit:
            break
        result.append(sentence)
        total += len(sentence)
    return result


# ---------- providers ----------
class WindowsVoice:
    """Built-in Windows speech. The safe fallback."""

    def __init__(self, **_):
        pass

    def speak(self, text: str) -> None:
        engine = pyttsx3.init()
        engine.setProperty("rate", 180)
        engine.say(text)
        engine.runAndWait()
        engine.stop()


class PiperProvider:
    """Free, local neural voice."""

    def __init__(self, model: str = "en_US-lessac-medium", speed: float = 1.0, **_):
        self.model = model
        self.speed = speed
        self._voice = None

    def synthesize(self, text: str):
        from piper.voice import PiperVoice

        if self._voice is None:
            self._voice = PiperVoice.load(f"{self.model}.onnx")
        try:
            from piper.voice import SynthesisConfig

            config = SynthesisConfig(length_scale=1.0 / max(self.speed, 0.1))
            chunks = list(self._voice.synthesize(text, syn_config=config))
        except Exception:
            chunks = list(self._voice.synthesize(text))
        audio = np.concatenate(
            [np.frombuffer(c.audio_int16_bytes, dtype=np.int16) for c in chunks]
        ).astype(np.float32) / 32768.0
        return audio, self._voice.config.sample_rate


class KokoroProvider:
    """Free, local, more natural voice."""

    def __init__(self, voice: str = "af_heart", speed: float = 1.0, **_):
        self.voice = voice
        self.speed = speed
        self._engine = None

    def synthesize(self, text: str):
        if self._engine is None:
            from kokoro_onnx import Kokoro

            self._engine = Kokoro("kokoro-v1.0.onnx", "voices-v1.0.bin")
        samples, sample_rate = self._engine.create(
            text, voice=self.voice, speed=self.speed, lang="en-us"
        )
        return samples, sample_rate


# To add an online voice later, write one class with a synthesize(text) method
# that returns (samples, sample_rate), and register it here.
PROVIDERS = {
    "kokoro": KokoroProvider,
    "piper": PiperProvider,
    "windows": WindowsVoice,
}


def get_voice(persona: dict):
    settings = dict(persona.get("voice", {}))
    provider = settings.pop("provider", "piper")
    return PROVIDERS.get(provider, PiperProvider)(**settings)


# ---------- speaking (pipelined) ----------
def say(voice, text: str) -> None:
    spoken = clean_for_speech(text)
    if not spoken:
        return

    if not hasattr(voice, "synthesize"):
        try:
            voice.speak(spoken)
        except Exception as error:
            print(f"(voice unavailable: {error})")
        return

    sentences = split_sentences(spoken)
    ready: "queue.Queue" = queue.Queue(maxsize=2)

    def producer() -> None:
        try:
            for sentence in sentences:
                ready.put(voice.synthesize(sentence))
        except Exception as error:
            ready.put(error)
            return
        ready.put(None)

    threading.Thread(target=producer, daemon=True).start()

    stream = None
    played = False
    try:
        while True:
            item = ready.get()
            if item is None:
                break
            if isinstance(item, Exception):
                raise item
            samples, sample_rate = item
            if stream is None:
                stream = sd.OutputStream(samplerate=sample_rate, channels=1, dtype="float32")
                stream.start()
            audio = np.ascontiguousarray(samples, dtype=np.float32).reshape(-1, 1)
            stream.write(audio)
            played = True
        if stream is not None:
            stream.write(np.zeros((int(stream.samplerate * 0.15), 1), dtype=np.float32))
    except Exception as error:
        print(f"(voice problem: {error})")
        if not played:
            try:
                WindowsVoice().speak(spoken)
            except Exception as fallback_error:
                print(f"(voice unavailable: {fallback_error})")
    finally:
        if stream is not None:
            stream.stop()
            stream.close()