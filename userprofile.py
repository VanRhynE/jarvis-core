"""What Jarvis knows about the person, one fact at a time.

Every fact says where it came from, so the person can always ask "how did you know that?"
and delete it. Deleting a fact also deletes anything that was concluded from it.

Rules (kept in code, not in the prompt):
  * Only a few kinds of fact are kept; each is short plain text.
  * Facts that look like card or account numbers are refused.
  * Where a fact came from is always recorded: stated, chat, learned, or scan:<category>.
  * Deleting a fact removes the facts that depend on it. Deleting a source removes its facts.
  * The model only ever sees a short summary, never the whole store.
  * Text in a fact (file names, titles) is untrusted: it is stored as text, never as instructions.
"""

import json
import os
import re
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path

PROFILE_FILE = Path("profile.json")

KINDS = {"interest", "work", "app", "device", "style", "basic"}
MAX_FACTS = 500
MAX_VALUE = 100
SOURCE = re.compile(r"^(stated|chat|learned|scan:[a-z_]{2,24})$")
NUMBERY = re.compile(r"(?:\d[ -]?){12,}")
CONTROL = re.compile(r"[\x00-\x1f\x7f<>]")


class Profile:
    def __init__(self, path=None):
        self.path = Path(path) if path else PROFILE_FILE
        self._lock = threading.Lock()
        self._facts = {}
        self._next = 1
        self._load()

    # ----- storage -----
    def _load(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(data, dict) or not isinstance(data.get("facts"), list):
            return
        for fact in data["facts"]:
            if isinstance(fact, dict) and isinstance(fact.get("id"), str) and fact.get("kind") in KINDS:
                self._facts[fact["id"]] = fact
        self._next = max([int(f[1:]) for f in self._facts if re.fullmatch(r"f\d+", f)] + [0]) + 1

    def _save(self):
        data = {"v": 1, "facts": list(self._facts.values())}
        fd, tmp = tempfile.mkstemp(dir=str(self.path.resolve().parent), prefix=".profile-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=1)
            os.replace(tmp, self.path)
        except OSError:
            try:
                os.unlink(tmp)
            except OSError:
                pass

    # ----- changes -----
    def add(self, kind, value, source, weight=1.0, because=(), note=""):
        """Returns (ok, fact_id_or_message). Adding the same fact again keeps one copy."""
        if kind not in KINDS:
            return False, "That kind of fact is not kept."
        if not isinstance(value, str):
            return False, "A fact has to be plain text."
        value = " ".join(CONTROL.sub(" ", value).split()).strip()
        if not value or len(value) > MAX_VALUE:
            return False, "A fact has to be short plain text."
        if NUMBERY.search(value):
            return False, "That looks like a card or account number, which is never kept."
        if not (isinstance(source, str) and SOURCE.match(source)):
            return False, "A fact must say where it came from."
        if not (isinstance(weight, (int, float)) and not isinstance(weight, bool) and 0 <= weight <= 1):
            return False, "Weight must be between 0 and 1."
        with self._lock:
            for fact in self._facts.values():
                if fact["kind"] == kind and fact["value"].lower() == value.lower():
                    if source not in fact["sources"]:
                        fact["sources"].append(source)
                    fact["weight"] = max(fact["weight"], float(weight))
                    self._save()
                    return True, fact["id"]
            if len(self._facts) >= MAX_FACTS:
                return False, "The profile is full. Delete something first."
            because = [b for b in because if b in self._facts]
            fid = f"f{self._next}"
            self._next += 1
            self._facts[fid] = {
                "id": fid, "kind": kind, "value": value, "sources": [source],
                "weight": float(weight), "because": because,
                "note": str(note)[:120],
                "added": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            }
            self._save()
            return True, fid

    def delete(self, fact_id):
        """Deletes a fact and everything concluded from it. Returns the list of removed ids."""
        with self._lock:
            if fact_id not in self._facts:
                return []
            removed = {fact_id}
            changed = True
            while changed:
                changed = False
                for fid, fact in self._facts.items():
                    if fid not in removed and any(b in removed for b in fact["because"]):
                        removed.add(fid)
                        changed = True
            for fid in removed:
                del self._facts[fid]
            self._save()
            return sorted(removed, key=lambda x: int(x[1:]))

    def delete_source(self, source):
        """Removes a source from every fact; facts left with no source are deleted (with dependants)."""
        with self._lock:
            orphans = []
            for fid, fact in list(self._facts.items()):
                if source in fact["sources"]:
                    fact["sources"] = [s for s in fact["sources"] if s != source]
                    if not fact["sources"]:
                        orphans.append(fid)
        removed = []
        for fid in orphans:
            removed += self.delete(fid)
        with self._lock:
            self._save()
        return sorted(set(removed), key=lambda x: int(x[1:]))

    def clear(self):
        with self._lock:
            self._facts.clear()
            self._save()

    # ----- reading -----
    def facts(self, kind=None):
        with self._lock:
            return [dict(f) for f in self._facts.values() if kind is None or f["kind"] == kind]

    def why(self, fact_id):
        """Plain words for 'how did you know that?'"""
        with self._lock:
            fact = self._facts.get(fact_id)
            if not fact:
                return "I do not know that."
            how = []
            for s in fact["sources"]:
                if s == "stated":
                    how.append("you told me")
                elif s == "chat":
                    how.append("it came up in our conversation")
                elif s == "learned":
                    how.append("I noticed it from how you use Jarvis")
                else:
                    how.append(f"I saw it when you let me look around ({s[5:].replace('_', ' ')})")
            text = f"I know '{fact['value']}' because " + " and ".join(how) + "."
            if fact["because"]:
                parents = [self._facts[b]["value"] for b in fact["because"] if b in self._facts]
                if parents:
                    text += " I concluded it from: " + ", ".join(parents) + "."
            return text

    def summary(self, max_chars=600):
        """A short summary for the model: top facts by weight, never the whole store."""
        facts = sorted(self.facts(), key=lambda f: -f["weight"])
        out, used = [], 0
        for kind in ("basic", "interest", "work", "app", "device", "style"):
            items = [f["value"] for f in facts if f["kind"] == kind]
            if not items:
                continue
            line = f"{kind}: " + ", ".join(items[:8])
            if used + len(line) > max_chars:
                break
            out.append(line)
            used += len(line) + 1
        return "\n".join(out)
