"""The event stream: everything Jarvis does is announced as a typed event.

Every screen is a client of this stream (terminal, desktop UI, phone, watch). The
service publishes; clients subscribe and draw. A client never needs to ask the
service what happened, because it was told.

An event is plain data that survives json.dumps:

    {"v": 1, "seq": 17, "time": "2026-11-15T10:50:03", "type": "answer", "data": {...}}

Rules for the protocol (section 50 of the design):
  * Unknown event types and unknown fields are ignored by clients, never an error.
  * Event types are only added, never repurposed. Changing the meaning of a field
    means a new version number.
  * Events carry text meant for people in the language of the conversation, plus
    structured fields, so a client can draw a card instead of parsing sentences.
"""

import json
import threading
from collections import deque
from datetime import datetime

PROTOCOL_VERSION = 1
HISTORY_SIZE = 500

# Event types (the data fields each carries are listed beside it).
SESSION_STARTED = "session.started"    # name, notes[], help[], agent
SESSION_ENDED = "session.ended"        # (none)
NOTICE = "notice"                      # text   (startup findings, not part of an answer)
USER_MESSAGE = "user.message"          # text, source ("text" or "voice")
STATE = "state"                        # state: idle | thinking | speaking | listening
COMMAND_REPLY = "command.reply"        # text, kind, speak
TOOL_CALL = "tool.call"                # name, args, ok, result
ANSWER = "answer"                      # text, route, seconds, request_id, tools[], fell_back
APPROVAL_REQUESTED = "approval.requested"  # action, device, typed_only, question
APPROVAL_RESOLVED = "approval.resolved"    # action, device, approved, text
FAILURE = "failure"                    # kind, what, steps[], text
LEARNING = "learning"                  # topic, weight, text
SETTINGS_CHANGED = "settings.changed"  # key, value
ALERT = "alert"                        # level (info | warning | critical), title, text
UI_CHANGED = "ui.changed"              # what (layout | theme | restore | reset): reload the spec
UI_PROPOSAL = "ui.proposal"            # id, title, why, layout?, theme?: a suggested change waiting for a yes or no
UI_PROPOSAL_RESOLVED = "ui.proposal.resolved"  # id, approved

ALL_TYPES = (
    SESSION_STARTED, SESSION_ENDED, NOTICE, USER_MESSAGE, STATE, COMMAND_REPLY,
    TOOL_CALL, ANSWER, APPROVAL_REQUESTED, APPROVAL_RESOLVED, FAILURE, LEARNING,
    SETTINGS_CHANGED, ALERT, UI_CHANGED, UI_PROPOSAL, UI_PROPOSAL_RESOLVED,
)


class EventBus:
    """Publishes events to subscribers and keeps the last few for late joiners.

    Subscribers are called in the publishing thread, in order. A subscriber that
    raises is reported and skipped; it never stops the others or the service.
    """

    def __init__(self, history_size: int = HISTORY_SIZE):
        self._lock = threading.Lock()
        self._subscribers = []
        self._history = deque(maxlen=history_size)
        self._seq = 0
        self.subscriber_errors = []

    def subscribe(self, callback):
        with self._lock:
            self._subscribers.append(callback)

        def unsubscribe():
            with self._lock:
                if callback in self._subscribers:
                    self._subscribers.remove(callback)

        return unsubscribe

    def publish(self, event_type: str, **data) -> dict:
        with self._lock:
            self._seq += 1
            event = {
                "v": PROTOCOL_VERSION,
                "seq": self._seq,
                "time": datetime.now().isoformat(timespec="seconds"),
                "type": event_type,
                "data": data,
            }
            self._history.append(event)
            subscribers = list(self._subscribers)
        for callback in subscribers:
            try:
                callback(event)
            except Exception as error:  # noqa: BLE001
                self.subscriber_errors.append(f"{type(error).__name__}: {error}")
        return event

    def history(self, since_seq: int = 0) -> list:
        """Events after since_seq, for a client that connects late."""
        with self._lock:
            return [e for e in self._history if e["seq"] > since_seq]


def to_json(event: dict) -> str:
    return json.dumps(event, ensure_ascii=False, default=str)
