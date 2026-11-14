"""What Jarvis knows you care about, kept in interests.json.

Each topic has a weight from 0 to 1, a source (where it came from) and the date it
was last refreshed. Topics you set yourself never fade. Learned topics (from
YouTube, Edge or our conversations) fade slowly if nothing refreshes them, so the
list follows what you care about now. Nothing is deleted without being reported.
"""

import json
import os
import re
from datetime import date

INTERESTS_FILE = "interests.json"

MANUAL_SOURCES = {"manual"}  # things you said yourself: these never fade
GRACE_DAYS = 14              # no fading at all for the first two weeks
FADE_PER_WEEK = 0.03         # then this much per full week
FLOOR = 0.1                  # a learned topic below this is considered gone
LEARNED_START = 0.3          # first time a topic shows up in conversation
LEARNED_STEP = 0.05          # each time you ask about it again


def _empty() -> dict:
    return {"topics": {}, "blocked": [], "learn_from_conversation": True}


def _normalize(topic: str) -> str:
    return re.sub(r"\s+", " ", topic.strip().lower())


FILLER_WORDS = {"news", "and", "the", "of", "a", "an", "in", "on", "for"}


def _key(topic: str) -> frozenset:
    return frozenset(w for w in re.findall(r"[a-z0-9']+", topic.lower()) if w not in FILLER_WORDS)


def _same_topic(topics, topic: str):
    """The saved topic that means the same thing, or None.

    'space' matches 'space news'; 'ai and machine learning' matches 'machine learning'.
    A single word only matches an exact equal, so 'world' never merges into 'world cup'.
    """
    if topic in topics:
        return topic
    key = _key(topic)
    if not key:
        return None
    for existing in topics:
        other = _key(existing)
        if not other:
            continue
        if key == other:
            return existing
        small, big = (key, other) if len(key) <= len(other) else (other, key)
        if len(small) >= 2 and small <= big:
            return existing
    return None


def _is_blocked(data: dict, topic: str) -> bool:
    key = _key(topic)
    return topic in data["blocked"] or any(key and _key(b) == key for b in data["blocked"])


def load_interests() -> dict:
    if not os.path.exists(INTERESTS_FILE):
        return _empty()
    try:
        with open(INTERESTS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        # Keep the damaged file so nothing is lost, and carry on with an empty list.
        try:
            os.replace(INTERESTS_FILE, INTERESTS_FILE + ".broken")
        except OSError:
            pass
        return _empty()
    if not isinstance(data, dict):
        return _empty()
    if not isinstance(data.get("topics"), dict):
        data["topics"] = {}
    if not isinstance(data.get("blocked"), list):
        data["blocked"] = []
    data.setdefault("learn_from_conversation", True)
    return data


def save_interests(data: dict) -> None:
    temp = INTERESTS_FILE + ".tmp"
    with open(temp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(temp, INTERESTS_FILE)


def effective_weight(info: dict, today=None) -> float:
    """The weight right now: learned topics lose a little for every week without a refresh."""
    weight = float(info.get("weight", 0) or 0)
    if info.get("source") in MANUAL_SOURCES:
        return weight
    try:
        updated = date.fromisoformat(info.get("updated", ""))
    except (TypeError, ValueError):
        return weight
    age = ((today or date.today()) - updated).days
    weeks = max(0, age - GRACE_DAYS) // 7
    return round(max(0.0, weight - FADE_PER_WEEK * weeks), 2)


def add_topic(topic: str, weight: float = 0.8, source: str = "manual") -> str:
    topic = _normalize(topic)
    if not topic:
        return "Tell me which topic, for example: interest: security news"
    weight = round(max(0.0, min(1.0, weight)), 2)
    data = load_interests()
    data["topics"][topic] = {
        "weight": weight,
        "source": source,
        "updated": date.today().isoformat(),
    }
    if topic in data["blocked"]:
        data["blocked"].remove(topic)
    save_interests(data)
    return f"Okay, I will follow {topic} (importance {weight})."


def learn_topics(topics: list, source: str = "conversation") -> list:
    """Raise interest in topics that showed up in conversation. Returns what changed.

    Topics you blocked are never learned, topics you set yourself are left alone,
    and nothing happens at all if conversation learning is switched off.
    """
    data = load_interests()
    if not data.get("learn_from_conversation", True):
        return []
    today = date.today().isoformat()
    changed = []
    for raw in topics:
        topic = _normalize(raw) if isinstance(raw, str) else ""
        if not topic or len(topic.split()) > 5 or _is_blocked(data, topic):
            continue
        same = _same_topic(data["topics"], topic)
        if same:
            topic = same
        info = data["topics"].get(topic)
        if info is None:
            data["topics"][topic] = {"weight": LEARNED_START, "source": source, "updated": today, "asked": 1}
            changed.append((topic, LEARNED_START))
        elif info.get("source") not in MANUAL_SOURCES:
            weight = round(min(1.0, effective_weight(info) + LEARNED_STEP), 2)
            info.update({"weight": weight, "updated": today, "asked": int(info.get("asked", 0)) + 1})
            changed.append((topic, weight))
    if changed:
        save_interests(data)
    return changed


def set_learning(enabled: bool) -> str:
    data = load_interests()
    data["learn_from_conversation"] = bool(enabled)
    save_interests(data)
    if enabled:
        return "Okay, I will notice topics you ask about and follow them. Say 'interests' to see them."
    return "Okay, I will stop learning interests from our conversations. What I already learned stays until you remove it."


def remove_stale(today=None) -> list:
    """Drop learned topics that have faded away. Returns their names so they can be reported."""
    data = load_interests()
    gone = [
        topic
        for topic, info in data["topics"].items()
        if info.get("source") not in MANUAL_SOURCES and effective_weight(info, today) < FLOOR
    ]
    for topic in gone:
        del data["topics"][topic]
    if gone:
        save_interests(data)
    return gone


def remove_topic(topic: str) -> str:
    topic = _normalize(topic)
    data = load_interests()
    if topic not in data["topics"]:
        return f"I wasn't following {topic}."
    del data["topics"][topic]
    save_interests(data)
    return f"Okay, I stopped following {topic}."


def remove_by_source(source: str) -> int:
    """Remove every topic that came from one source. Returns how many were removed."""
    data = load_interests()
    doomed = [t for t, info in data["topics"].items() if info.get("source") == source]
    for topic in doomed:
        del data["topics"][topic]
    if doomed:
        save_interests(data)
    return len(doomed)


def block_topic(topic: str) -> str:
    topic = _normalize(topic)
    if not topic:
        return "Tell me which topic to skip, for example: interest: block sports"
    data = load_interests()
    data["topics"].pop(topic, None)
    if topic not in data["blocked"]:
        data["blocked"].append(topic)
    save_interests(data)
    return f"Okay, I will skip {topic} from now on."


def unblock_topic(topic: str) -> str:
    topic = _normalize(topic)
    data = load_interests()
    if topic not in data["blocked"]:
        return f"{topic} wasn't blocked."
    data["blocked"].remove(topic)
    save_interests(data)
    return f"Okay, {topic} is no longer blocked."


def clear_interests() -> None:
    data = load_interests()
    save_interests({**_empty(), "learn_from_conversation": data.get("learn_from_conversation", True)})


def top_topics(count: int = 10) -> list:
    data = load_interests()
    today = date.today()
    ranked = []
    for topic, info in data["topics"].items():
        weight = effective_weight(info, today)
        if weight >= FLOOR or info.get("source") in MANUAL_SOURCES:
            ranked.append((topic, weight))
    ranked.sort(key=lambda item: item[1], reverse=True)
    return ranked[:count]


def describe_interests() -> str:
    data = load_interests()
    learning = "on" if data.get("learn_from_conversation", True) else "off"
    footer = f"Learning from our conversations: {learning} (say 'conversation learning {'off' if learning == 'on' else 'on'}' to change it)."
    if not data["topics"] and not data["blocked"]:
        return "I don't know your interests yet. Tell me with: interest: security news\n" + footer
    today = date.today()
    lines = []
    ranked = sorted(data["topics"].items(), key=lambda item: effective_weight(item[1], today), reverse=True)
    for i, (topic, info) in enumerate(ranked, 1):
        now = effective_weight(info, today)
        fading = ", fading" if now < float(info.get("weight", 0)) else ""
        lines.append(f"{i}. {topic} ({now}, from {info.get('source', 'unknown')}{fading})")
    if data["blocked"]:
        lines.append("Skipping: " + ", ".join(data["blocked"]))
    lines.append(footer)
    return "\n".join(lines)
