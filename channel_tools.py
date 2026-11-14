import json
import os
from datetime import datetime, timedelta, timezone

from interests import load_interests
from news_tools import MAX_AGE_HOURS, _words, load_feeds, topic_matches

CHANNELS_FILE = "channels.json"
FEED_URL = "https://www.youtube.com/feeds/videos.xml?channel_id={}"


def load_channels() -> dict:
    if not os.path.exists(CHANNELS_FILE):
        return {}
    try:
        with open(CHANNELS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def channel_headlines(topics: list, blocked: list, max_channels: int = 6,
                      per_channel: int = 2, total: int = 4):
    """Latest uploads from channels the user watches that match the topics."""
    interests = load_interests()["topics"]
    if not any(info.get("source") == "youtube" for info in interests.values()):
        # 'forget youtube' was used: drop the saved channel list too.
        if os.path.exists(CHANNELS_FILE):
            os.remove(CHANNELS_FILE)
        return [], []

    channels = load_channels()
    matched = [
        (name, info) for name, info in channels.items()
        if topics and any(topic_matches(t, c) for t in topics for c in info.get("topics", []))
    ]
    matched.sort(key=lambda pair: pair[1].get("score", 0), reverse=True)
    matched = matched[:max_channels]
    if not matched:
        return [], []

    feeds = [
        {"name": name, "kind": "YouTube channel you watch",
         "url": FEED_URL.format(info["id"]), "topics": []}
        for name, info in matched
    ]
    results, _ = load_feeds(feeds)

    cutoff = datetime.now(timezone.utc) - timedelta(hours=MAX_AGE_HOURS)
    blocked_words = set()
    for topic in blocked:
        blocked_words |= _words(topic)

    videos = []
    for feed in feeds:
        kept = []
        for item in results.get(feed["name"], []):
            if not item["published"]:
                continue
            if datetime.fromisoformat(item["published"]) < cutoff:
                continue
            if blocked_words & _words(item["title"]):
                continue
            kept.append(dict(item, source=feed["name"], kind=feed["kind"]))
        videos.extend(kept[:per_channel])

    videos.sort(key=lambda it: it["published"], reverse=True)
    return videos[:total], []