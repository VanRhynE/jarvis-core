import sys
import time

import sounddevice as sd
from kokoro_onnx import Kokoro

voice = sys.argv[1] if len(sys.argv) > 1 else "af_heart"
speed = float(sys.argv[2]) if len(sys.argv) > 2 else 1.0

kokoro = Kokoro("kokoro-v1.0.onnx", "voices-v1.0.bin")

text = (
    "Hi, I'm Jarvis. Twelve times twelve is one hundred and forty four. "
    "It's about twenty six degrees in Parys right now, so you probably won't need a jacket. "
    "The sky is blue because sunlight scatters in the atmosphere."
)

start = time.time()
samples, sample_rate = kokoro.create(text, voice=voice, speed=speed, lang="en-us")
print(f"Generated in {time.time() - start:.1f} seconds")

sd.play(samples, sample_rate)
sd.wait()