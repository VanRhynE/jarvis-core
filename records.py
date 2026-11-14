"""The request record: what Jarvis was asked, what it did and what it answered.

One line per request is appended to records.jsonl. Each line holds the question,
the worker that handled it, the model, the time taken, the evidence the worker
used (weather report, calculation, device decision ...), the worker's own log
lines and the answer. You can mark an answer good or wrong; that is stored as a
separate label line pointing at the request.

This file stays on this computer (it is in .gitignore). Writing it is best
effort: if the disk is full or the file is locked, Jarvis carries on.
"""

import json
import sys
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

RECORDS_FILE = Path(__file__).resolve().parent / "records.jsonl"
MAX_TEXT = 4000
MAX_LOG_LINES = 80


def _clip(text, limit: int = MAX_TEXT) -> str:
    text = "" if text is None else str(text)
    return text if len(text) <= limit else text[:limit] + " ..."


class _Tee:
    """Passes everything through to the real screen and keeps a copy of each line."""

    def __init__(self, real, lines: list):
        self._real = real
        self._lines = lines
        self._partial = ""
        self._lock = threading.Lock()

    def write(self, text):
        with self._lock:
            self._partial += text
            while "\n" in self._partial:
                line, self._partial = self._partial.split("\n", 1)
                if line.strip() and len(self._lines) < MAX_LOG_LINES:
                    self._lines.append(_clip(line.strip(), 400))
        return self._real.write(text)

    def flush(self):
        return self._real.flush()

    def finish(self):
        with self._lock:
            if self._partial.strip() and len(self._lines) < MAX_LOG_LINES:
                self._lines.append(_clip(self._partial.strip(), 400))
            self._partial = ""

    def __getattr__(self, name):
        return getattr(self._real, name)


@contextmanager
def capture():
    """Keep a copy of what the workers print while a request is being handled."""
    lines: list = []
    real = sys.stdout
    tee = _Tee(real, lines)
    sys.stdout = tee
    try:
        yield lines
    finally:
        tee.finish()
        sys.stdout = real


def new_record(question, route, answer, seconds, model="", evidence=None, log=None, error=None) -> dict:
    return {
        "type": "request",
        "id": uuid.uuid4().hex[:8],
        "time": datetime.now().isoformat(timespec="seconds"),
        "question": _clip(question),
        "route": route,
        "model": model,
        "seconds": round(float(seconds), 2),
        "answer": _clip(answer),
        "evidence": evidence or [],
        "log": list(log or []),
        "error": _clip(error, 600) if error else None,
    }


def _append(entry: dict) -> bool:
    try:
        with open(RECORDS_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
        return True
    except OSError:
        return False


def save(record: dict) -> bool:
    return _append(record)


def add_label(record_id: str, label: str, note: str = "") -> bool:
    return _append(
        {
            "type": "label",
            "id": record_id,
            "time": datetime.now().isoformat(timespec="seconds"),
            "label": label,
            "note": _clip(note, 600),
        }
    )


def read_all() -> list:
    entries = []
    try:
        with open(RECORDS_FILE, "r", encoding="utf-8") as f:
            for line in f:
                try:
                    item = json.loads(line)
                except ValueError:
                    continue  # skip a damaged line, keep the rest
                if isinstance(item, dict):
                    entries.append(item)
    except OSError:
        pass
    return entries


def last_request():
    """The latest answered request. Settings changes are skipped: nobody marks those."""
    for item in reversed(read_all()):
        if item.get("type") == "request" and item.get("route") != "settings":
            return item
    return None


def labels_for(record_id: str) -> list:
    return [e for e in read_all() if e.get("type") == "label" and e.get("id") == record_id]


def describe(record: dict) -> str:
    lines = [
        f"Request {record.get('id')} at {record.get('time')}",
        f"You asked: {record.get('question')}",
        f"Handled by: {record.get('route')} worker"
        + (f" using {record['model']}" if record.get("model") else "")
        + f", {record.get('seconds')} s",
    ]
    if record.get("error"):
        lines.append(f"It failed: {record['error']}")
    for item in record.get("evidence") or []:
        kind = item.get("kind", "evidence") if isinstance(item, dict) else "evidence"
        lines.append(f"Evidence ({kind}): " + _clip(json.dumps(item, ensure_ascii=False, default=str), 500))
    if record.get("log"):
        lines.append("What the worker reported:")
        lines.extend("  " + line for line in record["log"])
    labels = labels_for(record.get("id", ""))
    if labels:
        lines.append("Your marks: " + "; ".join(f"{l['label']} {l.get('note', '')}".strip() for l in labels))
    return "\n".join(lines)
