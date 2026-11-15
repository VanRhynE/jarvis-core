"""First-run setup: a few cards, then three generated layouts to choose from.

Rules (kept in code, not in the prompt):
  * The screen never sends a layout. It sends answers, a shuffle number and what to keep; the layouts are made
    here, the same way every time for the same input, so what was previewed is what gets applied.
  * Answers are checked against fixed lists. Free text is cleaned and short. Nothing is stored except as facts
    in the profile (source "stated"), which the person can see and delete.
  * Only modules that can show real data today are offered. A module that reads local names or acts still
    asks for approval before it is turned on.
  * The conversation panel is always visible in every layout.
"""

import json
import os
import random
import re
import tempfile
import threading
from pathlib import Path

import assign
import ui_spec

STATE_FILE = Path("onboarding.json")

INTEREST_CHIPS = [
    ("league of legends", "League of Legends"), ("gaming", "Gaming"), ("youtube", "YouTube"), ("music", "Music"),
    ("photography", "Photography"), ("news", "News"), ("weather", "Weather"), ("studying", "Studying"),
    ("writing", "Writing"), ("planning", "Planning"), ("email", "Email"), ("ocean", "The sea"),
    ("nature", "Nature"), ("coding", "Coding"), ("security", "Security"), ("fitness", "Fitness"),
    ("cooking", "Cooking"), ("cars", "Cars"), ("movies", "Movies"),
]
WORK_CHIPS = [
    ("student", "Student"), ("developer", "Developer"), ("photographer", "Photographer"),
    ("business owner", "Business owner"), ("writer", "Writer"), ("farmer", "Farmer"),
    ("manager", "Manager"), ("designer", "Designer"),
]
MOODS = [("calm", "Calm"), ("bold", "Bold"), ("bright", "Bright"), ("dark", "Dark and quiet")]
BUSY = [("minimal", "Minimal"), ("balanced", "Balanced"), ("full", "Full")]
MAX_EXTRA = 5
MAX_WORDS_PER_BUSY = {"minimal": 2, "balanced": 3, "full": 5}
DENSITY = {"minimal": "1.2", "balanced": "1", "full": "0.85"}

CARDS = [
    {"id": "interests", "kind": "multi", "title": "What are you into?",
     "help": "Pick any. Jarvis builds your screen around these.",
     "options": [{"value": v, "label": l} for v, l in INTEREST_CHIPS], "extra": True, "max": 12},
    {"id": "work", "kind": "multi", "title": "What do you do?",
     "help": "Optional. It helps Jarvis choose tools.",
     "options": [{"value": v, "label": l} for v, l in WORK_CHIPS], "extra": False, "max": 3},
    {"id": "mood", "kind": "single", "title": "How should it feel?",
     "help": "You can change this any time.",
     "options": [{"value": v, "label": l} for v, l in MOODS], "extra": False, "max": 1},
    {"id": "busy", "kind": "single", "title": "How much on screen?",
     "help": "Minimal shows a couple of panels, Full shows more.",
     "options": [{"value": v, "label": l} for v, l in BUSY], "extra": False, "max": 1},
]

# ---------- looks ----------
_FONT = "'Segoe UI Variable Text', 'Segoe UI', system-ui, sans-serif"


def _theme(bg, panel, edge, fg, quiet, accent, accent_fg, bubble, radius="14px", good="#6fcf97", warn="#e3b25c", bad="#f08080"):
    return {"--bg": bg, "--panel": panel, "--panel-edge": edge, "--fg": fg, "--fg-quiet": quiet, "--accent": accent,
            "--accent-fg": accent_fg, "--good": good, "--warn": warn, "--bad": bad, "--user-bubble": bubble,
            "--font": _FONT, "--radius": radius, "--density": "1"}


THEMES = {
    "ocean": _theme("#0b1a24", "#10242f", "#1d3947", "#e4f1f5", "#84a3b0", "#4cc3d9", "#04202a", "#17384a"),
    "forest": _theme("#0f1a14", "#15241b", "#24382b", "#e7efe9", "#8aa393", "#8bd17c", "#0c2410", "#1c3325"),
    "arcade": _theme("#120f1c", "#1b1629", "#2e2646", "#ece8f7", "#9a90b8", "#ff6b9a", "#2a0614", "#2a2142", radius="10px"),
    "graphite": _theme("#121212", "#1a1a1a", "#2c2c2c", "#ececec", "#9a9a9a", "#e0b252", "#231a05", "#272727"),
    "studio": _theme("#eef0f2", "#ffffff", "#d5d9de", "#1c2127", "#5d6772", "#2f5fd0", "#ffffff", "#e1e8f7",
                     good="#1f8a57", warn="#9a6a08", bad="#c23a3a"),
    "sky": _theme("#eef6fb", "#ffffff", "#d3e4ee", "#14262f", "#55707e", "#0b7bb5", "#ffffff", "#dcecf6",
                  good="#1f8a57", warn="#9a6a08", bad="#c23a3a"),
}
THEME_LABELS = {"ocean": "Ocean", "forest": "Forest", "arcade": "Arcade", "graphite": "Graphite", "studio": "Studio", "sky": "Sky"}
INTEREST_THEME = {
    "ocean": "ocean", "sea": "ocean", "fishing": "ocean", "surfing": "ocean", "diving": "ocean",
    "nature": "forest", "hiking": "forest", "gardening": "forest", "camping": "forest", "farming": "forest",
    "gaming": "arcade", "league of legends": "arcade", "steam": "arcade", "esports": "arcade",
    "photography": "studio", "design": "studio", "art": "studio", "writing": "studio",
    "weather": "sky", "travel": "sky", "planning": "sky",
}
WORK_THEME = {"photographer": "studio", "designer": "studio", "writer": "studio", "farmer": "forest"}
MOOD_THEMES = {"calm": ("ocean", "forest", "sky"), "bold": ("arcade", "graphite"), "bright": ("sky", "studio"),
               "dark": ("graphite", "ocean", "arcade", "forest")}

STYLES = {
    "side": {"label": "Side by side", "columns": "minmax(0, 2fr) minmax(0, 1fr)", "hide": (), "cap": None},
    "even": {"label": "Even split", "columns": "minmax(0, 1fr) minmax(0, 1fr)", "hide": ("evidence",), "cap": None},
    "focus": {"label": "Focus", "columns": "minmax(0, 3fr) minmax(0, 1fr)", "hide": ("face", "evidence"), "cap": 2},
}
STYLE_ORDER = ("side", "even", "focus")


# ---------- answers ----------
def clean_answers(raw):
    """Returns (answers, problems). Anything not on the lists is dropped, free text is cleaned and short."""
    problems = []
    raw = raw if isinstance(raw, dict) else {}
    interest_ok = {v for v, _ in INTEREST_CHIPS}
    work_ok = {v for v, _ in WORK_CHIPS}

    def pick(key, allowed, limit):
        value = raw.get(key)
        if not isinstance(value, list):
            return []
        out = []
        for v in value:
            if isinstance(v, str) and v in allowed and v not in out:
                out.append(v)
        if len(out) > limit:
            problems.append(f"Only the first {limit} {key} were kept.")
        return out[:limit]

    extra = []
    for text in raw.get("extra", []) if isinstance(raw.get("extra"), list) else []:
        if isinstance(text, str):
            text = " ".join(re.sub(r"[\x00-\x1f\x7f<>]", " ", text).lower().split()).strip(" .,;")
            if 2 <= len(text) <= 40 and text not in extra:
                extra.append(text)
    mood = raw.get("mood") if raw.get("mood") in {v for v, _ in MOODS} else ""
    busy = raw.get("busy") if raw.get("busy") in {v for v, _ in BUSY} else "balanced"
    return {"interests": pick("interests", interest_ok, 12), "work": pick("work", work_ok, 3),
            "extra": extra[:MAX_EXTRA], "mood": mood, "busy": busy}, problems


# ---------- state ----------
class Onboarding:
    def __init__(self, profile, path=None):
        self.profile = profile
        self.path = Path(path) if path else STATE_FILE
        self._lock = threading.Lock()

    def _read(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write(self, data):
        fd, tmp = tempfile.mkstemp(dir=str(self.path.resolve().parent), prefix=".onboarding-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f)
            os.replace(tmp, self.path)
        except OSError:
            try:
                os.unlink(tmp)
            except OSError:
                pass

    @property
    def done(self):
        return self._read().get("done") is True

    def answers(self):
        value = self._read().get("answers")
        return value if isinstance(value, dict) else {}

    def mark_done(self, done=True):
        with self._lock:
            data = self._read()
            data["done"] = done
            self._write(data)

    def save_answers(self, raw):
        """Stores the answers as profile facts (replacing the ones saved by an earlier setup). Returns (answers, problems)."""
        answers, problems = clean_answers(raw)
        with self._lock:
            data = self._read()
            for fact_id in data.get("fact_ids", []):
                if isinstance(fact_id, str):
                    self.profile.delete(fact_id)
            ids = []

            def add(kind, value):
                ok, result = self.profile.add(kind, value, "stated")
                if ok:
                    ids.append(result)

            for v in answers["interests"] + answers["extra"]:
                add("interest", v)
            for v in answers["work"]:
                add("work", v)
            if answers["mood"]:
                add("style", "mood:" + answers["mood"])
            add("style", "busy:" + answers["busy"])
            data["answers"] = answers
            data["fact_ids"] = ids
            self._write(data)
        return answers, problems


# ---------- generating ----------
def _theme_scores(facts):
    scores = {name: 0.0 for name in THEMES}
    for f in facts:
        value, weight = f["value"].lower(), float(f.get("weight", 1.0))
        if f["kind"] == "interest" and value in INTEREST_THEME:
            scores[INTEREST_THEME[value]] += 2.0 * weight
        elif f["kind"] == "work" and value in WORK_THEME:
            scores[WORK_THEME[value]] += 1.5 * weight
        elif f["kind"] == "style" and value in ("scheme:light", "scheme:dark"):
            for name in (("sky", "studio") if value.endswith("light") else ("graphite", "ocean")):
                scores[name] += 0.4
        elif f["kind"] == "style" and value.startswith("mood:"):
            order = MOOD_THEMES.get(value[5:], ())
            for rank, name in enumerate(order):
                scores[name] += 1.5 - 0.25 * rank
    return scores


def _prefs(facts):
    mood = next((f["value"][5:] for f in facts if f["kind"] == "style" and f["value"].startswith("mood:")), "")
    busy = next((f["value"][5:] for f in facts if f["kind"] == "style" and f["value"].startswith("busy:")), "balanced")
    return mood, busy if busy in DENSITY else "balanced"


def clean_locks(raw, ready_families):
    raw = raw if isinstance(raw, dict) else {}
    theme = raw.get("theme") if raw.get("theme") in THEMES else None
    style = raw.get("style") if raw.get("style") in STYLES else None
    mods = [f for f in (raw.get("modules") if isinstance(raw.get("modules"), list) else [])
            if isinstance(f, str) and f in ready_families]
    return {"theme": theme, "style": style, "modules": list(dict.fromkeys(mods))[:6]}


def generate(facts, catalogue, ready, seed=0, locks=None, count=3):
    """Makes `count` different layouts for these facts. The same input always gives the same output.

    facts: profile facts. catalogue: modules.load_catalogue's dict. ready: function(module id) -> bool.
    """
    seed = int(seed) if isinstance(seed, int) and not isinstance(seed, bool) else 0
    usable = {mid: e for mid, e in catalogue.items() if ready(mid)}
    families = {e["manifest"]["family"] for e in usable.values()}
    locks = clean_locks(locks, families)
    mood, busy = _prefs(facts)
    ranked = assign.rank_modules(usable, facts, k=12, min_score=0.05)
    locked = [c for c in ranked if c["family"] in locks["modules"]]
    for family in locks["modules"]:
        if family not in {c["family"] for c in locked}:
            mid = next(m for m, e in usable.items() if e["manifest"]["family"] == family)
            e = usable[mid]
            locked.append({"id": mid, "family": family, "title": e["manifest"]["title"], "score": 0.0, "because": [],
                           "reason": "Kept because you asked to keep it.", "needs_approval": not e["permissions"]["auto_ok"],
                           "level": e["permissions"]["level"]})
    rng = random.Random(f"{seed}:{sorted((f['kind'], f['value']) for f in facts)}")
    scores = _theme_scores(facts)
    names = sorted(THEMES)
    tie = {n: rng.random() * 0.4 for n in names}
    order = sorted(names, key=lambda n: -(scores[n] + tie[n]))
    themes = [locks["theme"]] * count if locks["theme"] else order[:count]
    style_start = rng.randrange(len(STYLE_ORDER))
    limit = MAX_WORDS_PER_BUSY[busy]
    previews = []
    for i in range(count):
        style_key = locks["style"] or STYLE_ORDER[(style_start + i) % len(STYLE_ORDER)]
        style = STYLES[style_key]
        n = limit if style["cap"] is None else min(limit, style["cap"])
        pool = [c for c in ranked if c["family"] not in locks["modules"]]
        jitter = {c["family"]: c["score"] + rng.random() * 0.3 for c in pool}
        pool.sort(key=lambda c: -jitter[c["family"]])
        chosen = (locked + pool)[:max(n, len(locked))]
        theme_name = themes[i]
        tokens = dict(THEMES[theme_name])
        tokens["--density"] = DENSITY[busy]
        panels = [
            {"id": "status", "type": "status", "title": "Status", "slot": "top"},
            {"id": "face", "type": "face", "title": "Face", "slot": "side"},
            {"id": "chat", "type": "chat", "title": "Conversation", "slot": "main"},
        ]
        for c in chosen:
            panels.append({"id": ("mod-" + c["family"])[:40], "type": "module", "title": c["title"], "slot": "side",
                           "options": {"family": c["family"]}})
        panels += [{"id": "evidence", "type": "evidence", "title": "How I answered", "slot": "side"},
                   {"id": "settings", "type": "settings", "title": "Settings", "slot": "side"}]
        for p in panels:
            if p["id"] in style["hide"]:
                p["hidden"] = True
        layout = {"version": ui_spec.SPEC_VERSION, "panels": panels,
                  "profiles": {"wide": {"min_width": 900, "columns": style["columns"]},
                               "compact": {"min_width": 0, "columns": "minmax(0, 1fr)"}}}
        previews.append({
            "index": i, "style": style_key, "theme": theme_name, "density": busy,
            "name": f"{THEME_LABELS[theme_name]} with {style['label'].lower()}",
            "swatch": {"bg": tokens["--bg"], "panel": tokens["--panel"], "accent": tokens["--accent"], "fg": tokens["--fg"]},
            "tokens": tokens, "layout": layout, "modules": chosen,
            "kept": [c["family"] for c in locked],
        })
    return {"previews": previews, "locks": locks, "seed": seed, "mood": mood, "busy": busy,
            "unmatched": not ranked}


def public(result):
    """What the screen is allowed to see: no tokens, no layout, only what it needs to draw a sketch."""
    out = []
    for p in result["previews"]:
        out.append({
            "index": p["index"], "name": p["name"], "style": p["style"], "theme": p["theme"], "swatch": p["swatch"],
            "wire": [{"slot": x["slot"], "type": x["type"], "title": x["title"], "hidden": bool(x.get("hidden"))}
                     for x in p["layout"]["panels"]],
            "modules": [{"family": c["family"], "title": c["title"], "reason": c["reason"],
                         "needs_approval": c["needs_approval"], "kept": c["family"] in p["kept"]} for c in p["modules"]],
        })
    return {"previews": out, "locks": result["locks"], "seed": result["seed"], "unmatched": result["unmatched"]}
