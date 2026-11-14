import html
import json
import os
import random
import re
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

import requests

CACHE_FILE = "news_cache.json"
TIMEOUT = 12
MAX_AGE_HOURS = 48
CACHE_MAX_AGE_HOURS = 24
YOUTUBE_FRESH_MINUTES = 30  # a saved YouTube copy this new is used without asking YouTube again
YOUTUBE_PAUSE_MINUTES = 30  # when YouTube refuses most requests, stop asking for this long
META_KEY = "_meta"          # bookkeeping inside news_cache.json; feeds are keyed by their URL
MAX_BYTES = 3_000_000
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
STOPWORDS = {"news", "and", "the", "of", "in", "a", "for"}

ESPORTS_WORDS = (
    r"\b(esports?|league of legends|lol|worlds|lck|lec|lcs|valorant|cs2|"
    r"counter-strike|dota|faker|t1|riot games|overwatch|rocket league)\b"
)

# Add or remove feeds here.
# 'kind' is a neutral description of the outlet.
# 'require' (optional) is a regex; only headlines that match it are kept.
FEEDS = [
    {"name": "Al Jazeera English", "kind": "Qatar-based international broadcaster",
     "url": "https://www.aljazeera.com/xml/rss/all.xml",
     "topics": ["world news", "politics"]},
    {"name": "BBC News", "kind": "UK public broadcaster",
     "url": "https://feeds.bbci.co.uk/news/world/rss.xml",
     "topics": ["world news"]},
    {"name": "The Guardian", "kind": "UK newspaper",
     "url": "https://www.theguardian.com/world/rss",
     "topics": ["world news", "politics"]},
    {"name": "Fox News", "kind": "US cable news channel",
     "url": "https://moxie.foxnews.com/google-publisher/latest.xml",
     "topics": ["us politics", "politics", "world news"]},
    {"name": "NPR News", "kind": "US public radio",
     "url": "https://feeds.npr.org/1001/rss.xml",
     "topics": ["us politics", "politics", "world news"]},
    {"name": "Daily Maverick", "kind": "South African independent news site",
     "url": "https://www.dailymaverick.co.za/dmrss/",
     "topics": ["south african news", "politics"]},
    {"name": "MyBroadband", "kind": "South African technology news site",
     "url": "https://mybroadband.co.za/news/feed",
     "topics": ["south african news", "technology news", "energy and load shedding"]},
    {"name": "BleepingComputer", "kind": "cybersecurity news site",
     "url": "https://www.bleepingcomputer.com/feed/",
     "topics": ["security and hacking", "technology news"]},
    {"name": "Krebs on Security", "kind": "independent security journalist",
     "url": "https://krebsonsecurity.com/feed/",
     "topics": ["security and hacking"]},
    {"name": "Space.com", "kind": "space news site",
     "url": "https://www.space.com/feeds/all",
     "topics": ["space", "science"]},
    {"name": "Ars Technica", "kind": "technology news site",
     "url": "https://feeds.arstechnica.com/arstechnica/index",
     "topics": ["technology news", "science"]},
    {"name": "PC Gamer", "kind": "PC gaming news site",
     "url": "https://www.pcgamer.com/rss/",
     "topics": ["gaming"]},
    {"name": "Esports Insider", "kind": "esports business and industry news site",
     "url": "https://esportsinsider.com/feed",
     "topics": ["esports", "gaming"]},
    {"name": "Dexerto", "kind": "gaming and internet culture news site",
     "url": "https://www.dexerto.com/feed/",
     "topics": ["esports"],
     "require": ESPORTS_WORDS},
]


# ---------- topic matching ----------
def _words(text: str) -> set:
    return {w for w in re.findall(r"[a-z]+", text.lower()) if w not in STOPWORDS}


def topic_matches(a: str, b: str) -> bool:
    a, b = a.lower().strip(), b.lower().strip()
    if not a or not b:
        return False
    if a == b or a in b or b in a:
        return True
    return bool(_words(a) & _words(b))


def all_topics() -> list:
    return sorted({tag for feed in FEEDS for tag in feed["topics"]})


def has_feed(topic: str) -> bool:
    """Does at least one news feed cover this topic?"""
    return any(topic_matches(topic, tag) for feed in FEEDS for tag in feed["topics"])


def match_topic_to_vocabulary(topic: str):
    topic = topic.lower().strip()
    tags = all_topics()
    if topic in tags:
        return topic
    for tag in tags:
        if topic_matches(topic, tag):
            return tag
    return None


# ---------- reading feeds ----------
def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _child_text(node, names) -> str:
    for child in node:
        if _local(child.tag) in names and child.text and child.text.strip():
            return child.text.strip()
    return ""


def _clean(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _parse_date(raw: str):
    if not raw:
        return None
    try:
        when = parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        try:
            when = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when.astimezone(timezone.utc)


def parse_feed(content: bytes) -> list:
    if b"<!ENTITY" in content:
        raise ValueError("feed contains unsafe XML entities")
    root = ET.fromstring(content)
    items = []
    for node in root.iter():
        if _local(node.tag) not in ("item", "entry"):
            continue
        title = _clean(_child_text(node, ("title",)))
        if not title:
            continue
        summary = _clean(_child_text(node, ("description", "summary", "content")))
        when = _parse_date(_child_text(node, ("pubdate", "published", "updated", "date")))
        items.append({
            "title": title[:200],
            "summary": summary[:200],
            "published": when.isoformat() if when else "",
        })
        if len(items) >= 25:
            break
    return items


def is_youtube(feed: dict) -> bool:
    return "youtube.com/feeds" in str(feed.get("url", ""))


def describe_error(error) -> str:
    """A short, readable reason, for example '404 Not Found' or 'ConnectionError'."""
    response = getattr(error, "response", None)
    if response is not None and getattr(response, "status_code", None):
        return f"{response.status_code} {getattr(response, 'reason', '') or ''}".strip()
    return type(error).__name__


def _fetch(feed: dict) -> list:
    # YouTube's feed service often answers 404 or 500 for channels that exist, and
    # asking again straight away fails the same way. So YouTube feeds get three tries
    # with a pause; other feeds get one quick retry, since a single timeout is common.
    youtube = is_youtube(feed)
    attempts = 3 if youtube else 2
    last_error = None
    for attempt in range(attempts):
        try:
            response = requests.get(
                feed["url"], headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT
            )
            response.raise_for_status()
            return parse_feed(response.content[:MAX_BYTES])
        except Exception as error:
            last_error = error
            if youtube and attempt < attempts - 1:
                time.sleep(1.0 + random.random() * 0.5)
    raise last_error


# ---------- cache ----------
def _load_cache() -> dict:
    if not os.path.exists(CACHE_FILE):
        return {}
    try:
        with open(CACHE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save_cache(cache: dict) -> None:
    with open(CACHE_FILE, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False)


def _cached_age(saved, now):
    """How old a saved copy is, or None if it cannot be read."""
    try:
        return now - datetime.fromisoformat(saved["fetched"])
    except (KeyError, TypeError, ValueError):
        return None


def youtube_paused(now=None, cache=None) -> bool:
    """True while lookups to YouTube are paused because it was refusing most requests."""
    cache = cache if isinstance(cache, dict) else _load_cache()
    meta = cache.get(META_KEY)
    try:
        until = datetime.fromisoformat(meta["youtube_pause_until"])
    except (KeyError, TypeError, ValueError):
        return False
    return (now or datetime.now(timezone.utc)) < until


def pause_youtube(minutes: int = YOUTUBE_PAUSE_MINUTES, cache=None) -> None:
    """Stop asking YouTube for a while. Saves straight away unless a cache dict is passed."""
    own = not isinstance(cache, dict)
    cache = _load_cache() if own else cache
    until = datetime.now(timezone.utc) + timedelta(minutes=minutes)
    meta = cache.get(META_KEY) if isinstance(cache.get(META_KEY), dict) else {}
    meta["youtube_pause_until"] = until.isoformat()
    cache[META_KEY] = meta
    if own:
        _save_cache(cache)


def _age_text(age: timedelta) -> str:
    hours = int(age.total_seconds() // 3600)
    if hours < 1:
        return "less than an hour"
    return "1 hour" if hours == 1 else f"{hours} hours"


def load_feeds(feeds: list, failed=None):
    """Fetch feeds in parallel. Falls back to a saved copy when a feed is unreachable.

    If a list is passed as `failed`, the names of feeds that could not be refreshed
    are added to it (whether or not a saved copy was used instead).

    YouTube is handled gently: a saved copy under half an hour old is used without
    asking again, and if YouTube refuses most requests, lookups pause for half an hour
    and saved copies are used. Repeated asking is what makes it refuse more.
    """
    cache = _load_cache()
    now = datetime.now(timezone.utc)
    paused = youtube_paused(now, cache)
    results = {}
    notes = []
    to_fetch = []

    for feed in feeds:
        if not is_youtube(feed):
            to_fetch.append(feed)
            continue
        saved = cache.get(feed["url"])
        age = _cached_age(saved, now) if isinstance(saved, dict) else None
        if age is not None and age <= timedelta(minutes=YOUTUBE_FRESH_MINUTES):
            results[feed["name"]] = saved["items"]
        elif paused:
            if age is not None and age <= timedelta(hours=CACHE_MAX_AGE_HOURS):
                results[feed["name"]] = saved["items"]
            if failed is not None:
                failed.append(feed["name"])
        else:
            to_fetch.append(feed)

    def work(feed):
        try:
            return feed, _fetch(feed), None
        except Exception as error:
            return feed, None, error

    # Fewer at once for YouTube, which pushes back when asked for many feeds together.
    workers = 3 if any(is_youtube(f) for f in to_fetch) else 6
    with ThreadPoolExecutor(max_workers=workers) as pool:
        outcomes = list(pool.map(work, to_fetch))

    for feed, items, error in outcomes:
        name = feed["name"]
        if items is not None:
            cache[feed["url"]] = {"fetched": now.isoformat(), "items": items}
            results[name] = items
            continue
        print(f"[news] {name} failed: {describe_error(error)}")
        if failed is not None:
            failed.append(name)
        saved = cache.get(feed["url"])
        age = _cached_age(saved, now) if isinstance(saved, dict) else None
        if age is not None and age <= timedelta(hours=CACHE_MAX_AGE_HOURS):
            results[name] = saved["items"]
            notes.append(f"{name} was unreachable, so I used a copy saved {_age_text(age)} ago")
            continue
        notes.append(f"{name} could not be reached")

    asked = [o for o in outcomes if is_youtube(o[0])]
    refused = [o for o in asked if o[1] is None]
    if len(asked) >= 3 and len(refused) >= max(3, len(asked) / 2):
        pause_youtube(cache=cache)
        print(f"[news] YouTube is refusing most requests, so I will not ask it again for {YOUTUBE_PAUSE_MINUTES} minutes")
    _save_cache(cache)
    return results, notes


# ---------- choosing headlines ----------
def collect_headlines(topics: list, blocked: list, per_feed: int = 3, total: int = 8):
    chosen = [
        feed for feed in FEEDS
        if topics and any(topic_matches(t, tag) for t in topics for tag in feed["topics"])
    ]
    if not chosen:
        chosen = [feed for feed in FEEDS if "world news" in feed["topics"]]

    results, notes = load_feeds(chosen)
    cutoff = datetime.now(timezone.utc) - timedelta(hours=MAX_AGE_HOURS)

    blocked_words = set()
    for topic in blocked:
        blocked_words |= _words(topic)

    per_source = []
    for feed in chosen:
        required = feed.get("require")
        fresh = []
        for item in results.get(feed["name"], []):
            if item["published"]:
                when = datetime.fromisoformat(item["published"])
                if when < cutoff:
                    continue
            if blocked_words & _words(item["title"]):
                continue
            if required and not re.search(required, f"{item['title']} {item['summary']}".lower()):
                continue
            fresh.append(item)
        fresh.sort(key=lambda it: it["published"], reverse=True)
        per_source.append([
            dict(item, source=feed["name"], kind=feed["kind"]) for item in fresh[:per_feed]
        ])

    random.shuffle(per_source)
    headlines = []
    while len(headlines) < total and any(per_source):
        for queue_ in per_source:
            if queue_ and len(headlines) < total:
                headlines.append(queue_.pop(0))
    return headlines, notes


def test_feeds() -> str:
    def work(feed):
        try:
            return feed, len(_fetch(feed)), None
        except Exception as error:
            return feed, 0, str(error)[:60]

    with ThreadPoolExecutor(max_workers=6) as pool:
        outcomes = list(pool.map(work, FEEDS))

    working = [(f, n) for f, n, e in outcomes if e is None]
    broken = [(f, e) for f, n, e in outcomes if e is not None]
    lines = [f"{len(working)} of {len(FEEDS)} news feeds are working."]
    for feed, count in working:
        lines.append(f"OK: {feed['name']} ({count} items)")
    for feed, reason in broken:
        lines.append(f"Not working: {feed['name']} ({reason})")
    return "\n".join(lines)