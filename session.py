"""The conversation so far, and the commands that look back at it.

The conversation lives only in memory: it is gone when Jarvis closes. What stays
is the request record (records.py) and the facts you told Jarvis to remember.
"""

import re

import records

MAX_MESSAGES = 8  # the last four exchanges
MAX_CHARS = 600


class Conversation:
    def __init__(self):
        self.messages: list = []
        self.last_id = None  # id of the latest request record, for 'mark' and 'details'

    def add(self, question: str, answer: str, route: str = "") -> None:
        self.messages.append({"role": "user", "content": question[:MAX_CHARS]})
        self.messages.append({"role": "assistant", "content": answer[:MAX_CHARS], "route": route})
        self.messages = self.messages[-MAX_MESSAGES:]

    def recent(self) -> list:
        return [dict(m) for m in self.messages]

    def clear(self) -> None:
        self.messages = []


def handle_command(text: str, conversation: Conversation):
    """new conversation | details | mark good | mark wrong: note. None if not one of these."""
    lowered = text.lower().strip(" .!?")

    if lowered in ("new conversation", "clear conversation", "forget this conversation"):
        conversation.clear()
        return "Okay, we are starting fresh. I kept your saved memories."

    if lowered in ("details", "how did you answer that", "show details"):
        record = None
        if conversation.last_id is not None:
            record = next(
                (r for r in reversed(records.read_all()) if r.get("type") == "request" and r.get("id") == conversation.last_id),
                None,
            )
        if record is None:
            record = records.last_request()
        if record is None:
            return "I have no request to show yet. Ask me something first."
        return records.describe(record)

    match = re.match(r"^mark (good|wrong)(?:\s*[:\-]\s*(.*))?$", text.strip(), re.IGNORECASE | re.DOTALL)
    if match:
        label = match.group(1).lower()
        note = (match.group(2) or "").strip()
        record_id = conversation.last_id
        if record_id is None:
            last = records.last_request()
            record_id = last["id"] if last else None
        if record_id is None:
            return "There is nothing to mark yet. Ask me something first."
        if not records.add_label(record_id, label, note):
            return "I could not save that mark (records.jsonl could not be written). Check that the folder is not read-only."
        if label == "good":
            return "Thanks, marked that answer as good."
        extra = "" if note else " (You can add what should have happened: mark wrong: it should have ...)"
        return "Thanks, marked that answer as wrong. I keep it so it can be checked later." + extra

    return None
