import json
import os
import re
from datetime import date

INTERESTS_FILE = "interests.json"


def _empty() -> dict:
    return {"topics": {}, "blocked": []}


def _normalize(topic: str) -> str:
    return re.sub(r"\s+", " ", topic.strip().lower())


def load_interests() -> dict:
    if not os.path.exists(INTERESTS_FILE):
        return _empty()
    with open(INTERESTS_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)
    data.setdefault("topics", {})
    data.setdefault("blocked", [])
    return data


def save_interests(data: dict) -> None:
    with open(INTERESTS_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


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
    save_interests(_empty())


def top_topics(count: int = 10) -> list:
    data = load_interests()
    ranked = sorted(data["topics"].items(), key=lambda item: item[1]["weight"], reverse=True)
    return [(topic, info["weight"]) for topic, info in ranked[:count]]


def describe_interests() -> str:
    data = load_interests()
    if not data["topics"] and not data["blocked"]:
        return "I don't know your interests yet. Tell me with: interest: security news"
    lines = []
    ranked = sorted(data["topics"].items(), key=lambda item: item[1]["weight"], reverse=True)
    for i, (topic, info) in enumerate(ranked, 1):
        lines.append(f"{i}. {topic} ({info['weight']}, from {info['source']})")
    if data["blocked"]:
        lines.append("Skipping: " + ", ".join(data["blocked"]))
    return "\n".join(lines)