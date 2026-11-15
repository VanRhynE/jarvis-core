"""The terminal as a client of the event stream.

It prints what the service announces and, when voice is on, speaks it. It holds no
logic about requests: everything it shows arrives as an event (events.py), so a
desktop window or a phone shows exactly the same conversation.

Voice on and off is a property of this client (a watch has no speaker, a phone may
be silent), so those two commands are handled here and never reach the service.
"""

import queue
import threading

from events import (
    ANSWER, APPROVAL_RESOLVED, COMMAND_REPLY, FAILURE, LEARNING, NOTICE, SESSION_ENDED, SESSION_STARTED,
)


class TerminalView:
    def __init__(self, bus, speak, name_fn, out=print, background=False):
        self.speak_fn = speak
        self.name_fn = name_fn
        self.out = out
        self.voice = True
        # With background=True, speech happens on its own thread, in order, so a slow
        # speaker never delays the other clients (the screen) from hearing an event.
        self._speech = None
        if background:
            self._speech = queue.Queue()
            threading.Thread(target=self._speech_loop, daemon=True, name="jarvis-speech").start()
        self._unsubscribe = bus.subscribe(self.on_event)

    def _speech_loop(self) -> None:
        while True:
            text = self._speech.get()
            try:
                self.speak_fn(text)
            except Exception as error:  # noqa: BLE001
                self.out(f"(speech problem: {error})")
            finally:
                self._speech.task_done()

    def drain(self) -> None:
        """Wait until everything queued has been spoken (so the microphone never hears it)."""
        if self._speech is not None:
            self._speech.join()

    def close(self) -> None:
        self._unsubscribe()

    # ---------- output ----------
    def _say(self, text: str) -> None:
        if self.voice and text:
            if self._speech is not None:
                self._speech.put(text)
            else:
                self.speak_fn(text)

    def _show(self, text: str) -> None:
        self.out(f"\n{self.name_fn()}: {text}")

    # ---------- what the service announces ----------
    def on_event(self, event: dict) -> None:
        kind = event["type"]
        data = event["data"]
        if kind == SESSION_STARTED:
            self.out(f"{data['name']} is ready.")
            for note in data.get("notes", []):
                self.out(note)
            for line in data.get("help", []):
                self.out(line)
        elif kind == NOTICE:
            self.out(data["text"])
        elif kind == COMMAND_REPLY:
            self._show(data["text"])
            if data.get("speak", True):
                self._say(data.get("spoken", data["text"]))
        elif kind == ANSWER:
            self._show(data["text"])
            self._say(data.get("spoken", data["text"]))
        elif kind == FAILURE:
            self._show(data["text"])
            self._say(data.get("spoken", ""))
        elif kind == APPROVAL_RESOLVED:
            if data.get("text"):          # an empty one only closes the question on screens
                self._show(data["text"])
                self._say(data.get("spoken", data["text"]))
        elif kind == LEARNING:
            self.out(data["text"])
        elif kind == SESSION_ENDED:
            self.out("Goodbye.")

    # ---------- commands that belong to this client ----------
    def handle_client_command(self, text: str) -> bool:
        lowered = text.lower().strip(" .!?")
        if lowered == "voice off":
            self.voice = False
            self._show("Voice is off.")
            return True
        if lowered == "voice on":
            self.voice = True
            self._show("Voice is on.")
            self._say("Voice is on.")
            return True
        return False
