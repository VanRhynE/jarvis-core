import sys

import numpy as np
import sounddevice as sd
from piper.voice import PiperVoice

name = sys.argv[1] if len(sys.argv) > 1 else "en_US-lessac-medium"
voice = PiperVoice.load(f"{name}.onnx")

text = (
    "Hello, I am Jarvis. Twelve times twelve is one hundred and forty four. "
    "The sky is blue because of the way sunlight scatters in the atmosphere."
)

stream = sd.OutputStream(
    samplerate=voice.config.sample_rate, channels=1, dtype="int16"
)
stream.start()
for chunk in voice.synthesize(text):
    stream.write(np.frombuffer(chunk.audio_int16_bytes, dtype=np.int16))
stream.stop()
stream.close()