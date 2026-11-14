import json
import os
import time
from datetime import datetime, timedelta, timezone

import requests

from interests import load_interests
from news_tools import (
    MAX_AGE_HOURS,
    TIMEOUT,
    USER_AGENT,
    _words,
    load_feeds,
    pause_youtube,
    topic_matches,
    youtube_paused,
)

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
    failed = []
    results, _ = load_feeds(feeds, failed)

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
    notes = []
    if failed:
        if youtube_paused():
            notes.append("YouTube is limiting requests right now, so the videos from your channels may be out of date")
        elif len(feeds) == 1:
            notes.append("your YouTube channel couldn't be reached right now")
        else:
            notes.append(f"{len(failed)} of your {len(feeds)} YouTube channels couldn't be reached right now")
    return videos[:total], notes


def test_channels(max_channels: int = 8, tries: int = 2, pause: float = 2.0) -> str:
    """Sort the top saved channels into working, flaky and failing, using real status codes.

    Gentle on purpose: asking YouTube for many feeds at once is what makes it refuse.
    It stops early when the first few all fail, because that means YouTube is refusing
    this connection, not that the channels are gone.
    """
    channels = load_channels()
    if not channels:
        return "I don't have any saved YouTube channels. Say 'learn from youtube' to build the list."
    ranked = sorted(channels.items(), key=lambda pair: pair[1].get("score", 0), reverse=True)[:max_channels]
    working, flaky, dead = [], [], []
    for name, info in ranked:
        if not info.get("id"):
            dead.append((name, "no saved address"))
            continue
        codes = []
        for attempt in range(tries):
            try:
                reply = requests.get(
                    FEED_URL.format(info["id"]), headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT
                )
                codes.append(reply.status_code)
                if reply.status_code == 200:
                    break
            except requests.RequestException as error:
                codes.append(type(error).__name__)
            if attempt < tries - 1:
                time.sleep(pause)
        if codes[0] == 200:
            working.append(name)
        elif codes[-1] == 200:
            flaky.append(name)
        else:
            dead.append((name, codes[-1]))
        if len(working) + len(flaky) == 0 and len(dead) >= 4:
            pause_youtube()
            return (
                f"I tried {len(dead)} of your channels and YouTube refused every one, including big channels. "
                "That almost always means YouTube is limiting requests from this connection for a while. "
                "It does not mean your channels are gone, so your saved list is probably fine and you "
                "should not rebuild it. I stopped asking so I don't make it worse, and I will use saved "
                "videos for the next 30 minutes. Try 'check my channels' again in a few hours."
            )

    lines = [f"{len(working)} of {len(ranked)} YouTube channels worked straight away."]
    if flaky:
        lines.append(f"Worked only after a retry (YouTube is being unreliable): {', '.join(flaky)}.")
    if dead:
        lines.append(
            f"Failed all {tries} tries: " + ", ".join(f"{name} ({reason})" for name, reason in dead) + "."
        )
        lines.append(
            "YouTube also fails at random, so check again later. If the same ones still fail hours "
            "from now, they may have been deleted or renamed; then 'forget youtube' followed by "
            "'learn from youtube' rebuilds the list."
        )
    if not flaky and not dead:
        lines.append("Every channel is fine.")
    return "\n".join(lines)


if __name__ == "__main__":
    print(test_channels())
