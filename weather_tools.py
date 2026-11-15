"""Weather with a saved copy, so a forecast still works when the service is unreachable."""

import json
from datetime import datetime, timedelta

from web_tools import get_weather_report

WEATHER_CACHE = "weather_cache.json"
WEATHER_CACHE_HOURS = 12


def place_key(place) -> str:
    return json.dumps(place, sort_keys=True, ensure_ascii=False)


def save_weather(place, report) -> None:
    entry = {
        "place": place_key(place),
        "time": datetime.now().isoformat(timespec="seconds"),
        "report": report,
    }
    try:
        with open(WEATHER_CACHE, "w", encoding="utf-8") as f:
            json.dump(entry, f, ensure_ascii=False)
    except OSError:
        pass


def load_cached_weather(place):
    try:
        with open(WEATHER_CACHE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if data.get("place") != place_key(place):
            return None
        age = datetime.now() - datetime.fromisoformat(data["time"])
        report = data["report"]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    if age > timedelta(hours=WEATHER_CACHE_HOURS):
        return None
    return report, age


def age_text(age: timedelta) -> str:
    hours = int(age.total_seconds() // 3600)
    if hours < 1:
        return "less than an hour"
    return "1 hour" if hours == 1 else f"{hours} hours"


def weather_for(place) -> dict:
    """The forecast for a place.

    {'ok': True, 'report': text, 'from_saved_copy': False, 'age': None} when the service answered,
    the same with from_saved_copy True and an age text when a recent saved copy was used,
    or {'ok': False, 'problem': text} when there is neither.
    """
    try:
        report = get_weather_report(place)
        save_weather(place, report)
        return {"ok": True, "report": report, "from_saved_copy": False, "age": None}
    except Exception as error:  # noqa: BLE001
        print(f"[weather] failed: {error}")
        cached = load_cached_weather(place)
        if cached is None:
            return {"ok": False, "problem": f"the weather service could not be reached and nothing recent is saved ({error})"}
        report, age = cached
        print(f"[weather] using saved forecast from {age_text(age)} ago")
        return {"ok": True, "report": report, "from_saved_copy": True, "age": age_text(age)}
