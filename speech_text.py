"""Turning written answers into words that sound right when spoken, and spoken words into
the right written words.

The written answer stays exactly as it is on the screen. This module makes a second version
for the speaker:
  * places and names are respelled so they are said correctly (Parys is not Paris),
  * numbers, money, times, units and symbols are read the way a person says them,
  * links, markdown and emoji are dropped,
  * a "Sources: A, B." line is summarised ("I got that from A and B.") instead of read out,
  * in brief mode only the first couple of sentences are spoken.

The other direction: words the speech recogniser tends to mishear can be corrected, and the
recogniser is primed with the names it should expect (your place, your devices).

Your own pronunciations and corrections live in pronunciations.json. The built-in respellings
below are best guesses; correct any of them with:  pronounce: Parys = pah rayss
and listen with:  say: Parys
"""

import json
import os
import re
from pathlib import Path

PRONUNCIATIONS_FILE = Path(__file__).resolve().parent / "pronunciations.json"

# Best guesses at how a text-to-speech voice should be told to say these. Written is matched as a
# whole word, ignoring capitals. Fix any of them with the 'pronounce:' command.
DEFAULT_WORDS = {
    "Parys": "pah rayss",
    "Bloemfontein": "bloom fon tain",
    "Gauteng": "how teng",
    "Mpumalanga": "um poo mah lang gah",
    "Thohoyandou": "toh hoh yan doh",
    "Vhembe": "vem beh",
    "Eskom": "es kom",
    "braai": "bry",
}

_ONES = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
         "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"]
_TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
_ORDINALS = {1: "first", 2: "second", 3: "third", 4: "fourth", 5: "fifth", 6: "sixth", 7: "seventh", 8: "eighth",
             9: "ninth", 10: "tenth", 11: "eleventh", 12: "twelfth", 13: "thirteenth", 14: "fourteenth",
             15: "fifteenth", 16: "sixteenth", 17: "seventeenth", 18: "eighteenth", 19: "nineteenth",
             20: "twentieth", 21: "twenty first", 22: "twenty second", 23: "twenty third", 24: "twenty fourth",
             25: "twenty fifth", 26: "twenty sixth", 27: "twenty seventh", 28: "twenty eighth", 29: "twenty ninth",
             30: "thirtieth", 31: "thirty first"}

BRIEF_MAX_CHARS = 240


# ---------- numbers ----------
def number_words(n: int) -> str:
    if n < 0:
        return "minus " + number_words(-n)
    if n < 20:
        return _ONES[n]
    if n < 100:
        return _TENS[n // 10] + ("" if n % 10 == 0 else " " + _ONES[n % 10])
    if n < 1000:
        rest = n % 100
        return _ONES[n // 100] + " hundred" + ("" if rest == 0 else " and " + number_words(rest))
    for size, name in ((10 ** 9, "billion"), (10 ** 6, "million"), (1000, "thousand")):
        if n >= size:
            rest = n % size
            head = number_words(n // size) + " " + name
            if rest == 0:
                return head
            return head + (" and " if rest < 100 else " ") + number_words(rest)
    return str(n)


def year_words(n: int) -> str:
    if 2000 <= n <= 2009:
        return number_words(n)
    first, second = n // 100, n % 100
    if second == 0:
        return number_words(first) + " hundred"
    return number_words(first) + " " + ("oh " + _ONES[second] if second < 10 else number_words(second))


def _digits(text: str) -> str:
    return " ".join(_ONES[int(c)] for c in text if c.isdigit())


def _decimal_words(whole: str, frac: str) -> str:
    return number_words(int(whole)) + " point " + _digits(frac)


# ---------- the lexicon (your own words) ----------
def _empty() -> dict:
    return {"words": {}, "mishear": {}}


def load() -> dict:
    """Your saved pronunciations and corrections. A damaged file is kept as .broken."""
    try:
        with open(PRONUNCIATIONS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return _empty()
    except (OSError, ValueError):
        try:
            os.replace(PRONUNCIATIONS_FILE, str(PRONUNCIATIONS_FILE) + ".broken")
        except OSError:
            pass
        return _empty()
    if not isinstance(data, dict):
        return _empty()
    words = {k: v for k, v in (data.get("words") or {}).items() if isinstance(k, str) and isinstance(v, str)}
    mishear = {k: v for k, v in (data.get("mishear") or {}).items() if isinstance(k, str) and isinstance(v, str)}
    return {"words": words, "mishear": mishear}


def _save(data: dict) -> None:
    temp = str(PRONUNCIATIONS_FILE) + ".tmp"
    with open(temp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(temp, PRONUNCIATIONS_FILE)


def all_words(data: dict = None) -> dict:
    """Built-in respellings, with yours on top."""
    data = data if data is not None else load()
    return {**DEFAULT_WORDS, **data["words"]}


def add_word(written: str, spoken: str) -> None:
    data = load()
    data["words"][written.strip()] = spoken.strip()
    _save(data)


def remove_word(written: str) -> bool:
    data = load()
    for key in list(data["words"]):
        if key.lower() == written.strip().lower():
            del data["words"][key]
            _save(data)
            return True
    return False


def add_mishear(heard: str, meant: str) -> None:
    data = load()
    data["mishear"][heard.strip().lower()] = meant.strip()
    _save(data)


def remove_mishear(heard: str) -> bool:
    data = load()
    key = heard.strip().lower()
    if key in data["mishear"]:
        del data["mishear"][key]
        _save(data)
        return True
    return False


def describe(data: dict = None) -> str:
    data = data if data is not None else load()
    lines = []
    mine = data["words"]
    for written, spoken in sorted(all_words(data).items(), key=lambda kv: kv[0].lower()):
        lines.append(f"{written} is said as \"{spoken}\"" + ("" if written in mine else " (built in)"))
    for heard, meant in sorted(data["mishear"].items()):
        lines.append(f"When I hear \"{heard}\" I write \"{meant}\"")
    return "\n".join(lines)


# ---------- speech in ----------
def fix_heard(text: str, data: dict = None) -> str:
    """Correct words the recogniser keeps getting wrong, using your list."""
    data = data if data is not None else load()
    for heard, meant in data["mishear"].items():
        text = re.sub(r"\b" + re.escape(heard) + r"\b", meant, text, flags=re.IGNORECASE)
    return text


def vocabulary(name: str, place=None, extras=(), limit: int = 220) -> str:
    """A short prompt that primes the recogniser with the names it should expect."""
    parts = [f"{name}, hey {name}."]
    names = []
    if isinstance(place, dict):
        place = place.get("name") or place.get("city")
    if isinstance(place, str) and place:
        names.append(place.split(",")[0].strip())
    names += [w for w in load()["words"]]
    names += [str(x) for x in extras]
    seen, kept = set(), []
    for item in names:
        if item and item.lower() not in seen:
            seen.add(item.lower())
            kept.append(item)
    text = " ".join(parts) + (" " + ", ".join(kept) + "." if kept else "")
    return text[:limit]


# ---------- speech out ----------
_URL = re.compile(r"https?://\S+|www\.\S+")
_EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿️‍]")
_MARKUP = re.compile(r"(\*\*|__|`+|~~)")
_LIST_MARK = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+", re.MULTILINE)
_HEADING = re.compile(r"^\s*#{1,6}\s*", re.MULTILINE)
_CITE = re.compile(r"\s*\[\d{1,2}\]")
_SOURCES = re.compile(r"\s*Sources?:\s*(.+?)\.?\s*$", re.DOTALL)

_ABBREVIATIONS = [
    (r"\be\.g\.", "for example"), (r"\bi\.e\.", "that is"), (r"\betc\.", "and so on"), (r"\bvs\.?(?=\s)", "versus"),
    (r"\bDr\.", "Doctor"), (r"\bMr\.", "Mister"), (r"\bMrs\.", "Missus"), (r"\bapprox\.", "approximately"),
    (r"\bAI\b", "A I"), (r"\bTV\b", "T V"), (r"\bSMS\b", "S M S"), (r"\bGPU\b", "G P U"), (r"\bCPU\b", "C P U"),
    (r"\bRAM\b", "ram"), (r"\bUSB\b", "U S B"), (r"\bWi-?Fi\b", "why fy"),
]

_UNITS = [
    (r"km/h", "kilometres per hour"), (r"m/s", "metres per second"), (r"mm", "millimetres"), (r"cm", "centimetres"),
    (r"km", "kilometres"), (r"kg", "kilograms"), (r"GB", "gigabytes"), (r"MB", "megabytes"), (r"hPa", "hectopascals"),
]


def _money(match) -> str:
    whole = int(match.group(1).replace(",", "").replace(" ", ""))
    cents = match.group(2)
    text = number_words(whole) + " rand"
    if cents and int(cents):
        text += " " + number_words(int(cents)) + " cents"
    return text


def _clock(match) -> str:
    hour, minute = int(match.group(1)), int(match.group(2))
    suffix = (match.group(3) or "").lower().replace(".", "")
    if hour > 23 or minute > 59:
        return match.group(0)
    if suffix == "am":
        period = " in the morning"
    elif suffix == "pm":
        period = " in the afternoon" if hour == 12 or hour < 6 else " in the evening"
    elif hour >= 18:
        period = " in the evening"
    elif hour >= 12:
        period = " in the afternoon"
    else:
        period = ""
    spoken_hour = hour % 12 or 12
    if minute == 0:
        return f"{number_words(spoken_hour)} o'clock" + period
    mins = ("oh " + _ONES[minute]) if minute < 10 else number_words(minute)
    return f"{number_words(spoken_hour)} {mins}" + period


def _sources_sentence(names: list) -> str:
    if not names:
        return ""
    if len(names) == 1:
        return f"I got that from {names[0]}."
    if len(names) == 2:
        return f"I got that from {names[0]} and {names[1]}."
    return f"I used {number_words(len(names))} sources. Their names are in the written answer."


def _sentences(text: str) -> list:
    parts = re.split(r"(?<=[.!?])\s+|\n+", text)
    return [p.strip() for p in parts if p.strip()]


def to_spoken(text: str, brief: bool = False, data: dict = None) -> str:
    """The version of an answer to say out loud. The written version is not changed."""
    if not text:
        return ""
    data = data if data is not None else load()
    text = str(text)

    # sources first, while the line is still intact
    sources = ""
    found = _SOURCES.search(text)
    if found:
        names = [n.strip() for n in re.split(r",| and ", found.group(1)) if n.strip()]
        text = text[:found.start()].rstrip()
        sources = _sources_sentence(names)

    text = _URL.sub("", text)
    text = _EMOJI.sub("", text)
    text = _HEADING.sub("", text)
    text = _LIST_MARK.sub("", text)
    text = _MARKUP.sub("", text)
    text = _CITE.sub("", text)

    # names and places, as whole words, longest first
    for written, spoken in sorted(all_words(data).items(), key=lambda kv: -len(kv[0])):
        text = re.sub(r"(?<![A-Za-z])" + re.escape(written) + r"(?![A-Za-z])", spoken, text, flags=re.IGNORECASE)

    for pattern, replacement in _ABBREVIATIONS:
        text = re.sub(pattern, replacement, text)

    text = re.sub(r"\bR\s?(\d[\d, ]*\d|\d)(?:\.(\d{2}))?(?!\d)", _money, text)
    text = re.sub(r"(\d+(?:\.\d+)?)\s?°\s?C\b", lambda m: _num(m.group(1)) + " degrees", text)
    text = re.sub(r"(\d+(?:\.\d+)?)\s?°\s?F\b", lambda m: _num(m.group(1)) + " degrees Fahrenheit", text)
    text = re.sub(r"(-?\d+(?:\.\d+)?)\s?°", lambda m: _num(m.group(1)) + " degrees", text)
    text = re.sub(r"(\d+(?:\.\d+)?)\s?%", lambda m: _num(m.group(1)) + " percent", text)
    for unit, words in _UNITS:
        text = re.sub(r"(\d+(?:\.\d+)?)\s?" + unit + r"\b", lambda m, w=words: _num(m.group(1)) + " " + w, text)
    text = re.sub(r"\b(\d{1,2}):(\d{2})(?:\s?([AaPp][Mm])\b)?", _clock, text)
    text = re.sub(r"\b(\d{1,2})(?:st|nd|rd|th)\b", lambda m: _ORDINALS.get(int(m.group(1)), m.group(0)), text)
    text = re.sub(r"\b(19\d{2}|20\d{2})\b(?![\d,.]*\d)", lambda m: year_words(int(m.group(1))), text)
    text = re.sub(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?", lambda m: _num(m.group(0)), text)

    text = text.replace("&", " and ").replace("/", " or ").replace("–", ", ").replace("—", ", ")
    text = re.sub(r"\s*\n\s*", ". ", text)
    text = re.sub(r"\.\s*\.", ".", text)
    text = re.sub(r"\s{2,}", " ", text).strip()

    if brief:
        picked, total = [], 0
        for sentence in _sentences(text):
            if picked and total + len(sentence) > BRIEF_MAX_CHARS:
                break
            picked.append(sentence)
            total += len(sentence)
            if len(picked) >= 3:
                break
        if len(picked) < len(_sentences(text)):
            picked.append("The rest is on the screen.")
        text = " ".join(picked)
    if sources:
        text = (text + " " + sources).strip()
    return text


def _num(raw: str) -> str:
    raw = raw.replace(",", "")
    if "." in raw:
        whole, frac = raw.split(".", 1)
        return _decimal_words(whole, frac)
    value = int(raw)
    if len(raw) > 9:
        return _digits(raw)
    return number_words(value)
