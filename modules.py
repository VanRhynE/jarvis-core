"""Module recipes: the checked, data-only building blocks behind every panel.

A module is a small JSON recipe, not a program. It is put together from a fixed list of
blocks (sources, steps, views, actions) that are written and tested by hand. Because a
module is only data, it can be checked, compared, scored and rolled back automatically,
and thousands of variants can exist without any new code.

Rules (kept in code, not in the prompt):
  * Unknown fields, unknown blocks and oversized recipes are refused.
  * What a module is allowed to do is worked out from its blocks, never taken from what it
    claims. A recipe that claims less than its blocks need is refused.
  * Web sources must name their hosts (real domain names only, no addresses, no wildcards).
    Local sources can only name a few standard folders, never a path.
  * Everything a module fetches is untrusted text. It is shown as text and never obeyed.
  * Only recipes that read public data and perform no actions can be added without asking.
  * The id of a recipe comes from its content, so the same recipe always has the same id.
"""

import copy
import hashlib
import itertools
import json
import re
from urllib.parse import urlparse

MANIFEST_VERSION = 1
MAX_MANIFEST_BYTES = 8000
MAX_PIPELINE = 8
MAX_TAGS = 12
MAX_HOSTS = 5
MAX_PATHS = 3
MAX_URL = 300

LEVELS = ["none", "read_public", "read_local", "read_account", "act"]

# Sources: where the data comes from.
SOURCES = {
    "static": {"level": "none"},
    "rss": {"level": "read_public", "hosts": True, "url": True},
    "api": {"level": "read_public", "hosts": True, "url": True},
    "folder_list": {"level": "read_local", "paths": True},
    "file_meta": {"level": "read_local", "paths": True},
    "calendar": {"level": "read_account"},
    "mail": {"level": "read_account"},
}
PATH_ROOTS = {"desktop", "documents", "downloads", "pictures", "videos", "music"}

# Steps: how the data is shaped. Each lists the settings it accepts.
FIELD = re.compile(r"^[a-z][a-z0-9_]{0,23}$")


def _int(lo, hi):
    return lambda v: isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi


def _choice(*options):
    return lambda v: v in options


def _field(v):
    return isinstance(v, str) and bool(FIELD.match(v))


def _text(v):
    return isinstance(v, str) and 0 < len(v) <= 60 and not re.search(r"[\x00-\x1f<>]", v)


STEPS = {
    "limit": {"n": _int(1, 50)},
    "sort": {"by": _field, "order": _choice("asc", "desc")},
    "filter": {"field": _field, "contains": _text},
    "group": {"by": _field},
    "dedupe": {"by": _field},
    "rank": {"by": _choice("interests", "recency")},
    "summarise": {"max_words": _int(5, 100)},
}

# Views: how it is drawn.
VIEWS = {"feed", "cards", "grid", "gallery", "table", "timeline", "player", "stats",
         "checklist", "launcher", "note", "chart"}
VIEW_SETTINGS = {
    "density": _choice("compact", "normal", "roomy"),
    "columns": _int(1, 6),
    "size": _choice("small", "medium", "large"),
    "show": lambda v: isinstance(v, list) and len(v) <= 8 and all(_field(x) for x in v),
}

# Actions: things a module may ask to do. All of them go through the approval gate.
ACTIONS = {"open_link": "act", "launch_app": "act", "create_folder": "act", "add_event": "act"}

OFFLINE = {"show-last", "hide"}
REFRESH = re.compile(r"^([1-9][0-9]{0,2})([mh])$")
ID = re.compile(r"^[a-z][a-z0-9-]{1,40}\.[0-9a-f]{8}$")
FAMILY = re.compile(r"^[a-z][a-z0-9-]{1,40}$")
TAG = re.compile(r"^[a-z0-9][a-z0-9 -]{0,39}$")
HOST = re.compile(r"^(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$")

TOP_FIELDS = {"v", "id", "family", "title", "tags", "needs", "pipeline", "view",
              "refresh", "offline", "fit", "variant", "permissions"}


def level_rank(level):
    return LEVELS.index(level)


def content_hash(manifest: dict) -> str:
    body = {k: v for k, v in manifest.items() if k != "id"}
    text = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]


def finalize(manifest: dict) -> dict:
    """Returns a copy whose id is the family plus a hash of the content."""
    out = copy.deepcopy(manifest)
    out["id"] = f"{out.get('family', 'module')}.{content_hash(out)}"
    return out


def _hosts(value, errors, where):
    if not isinstance(value, list) or not value:
        errors.append(f"{where}: name the web sites it may use.")
        return []
    if len(value) > MAX_HOSTS:
        errors.append(f"{where}: at most {MAX_HOSTS} web sites.")
        return []
    out = []
    for h in value:
        if not isinstance(h, str) or not HOST.match(h):
            errors.append(f"{where}: '{h}' is not a plain web site name.")
        else:
            out.append(h)
    return out


def _paths(value, errors, where):
    if not isinstance(value, list) or not value:
        errors.append(f"{where}: name the folders it may look at.")
        return []
    if len(value) > MAX_PATHS:
        errors.append(f"{where}: at most {MAX_PATHS} folders.")
        return []
    out = []
    for p in value:
        if p not in PATH_ROOTS:
            errors.append(f"{where}: '{p}' is not one of the standard folders.")
        else:
            out.append(p)
    return out


def check(manifest):
    """Returns (clean, errors, derived). clean is None if there are errors."""
    errors = []
    if not isinstance(manifest, dict):
        return None, ["A module has to be a JSON object."], None
    try:
        size = len(json.dumps(manifest))
    except (TypeError, ValueError):
        return None, ["A module has to be plain JSON."], None
    if size > MAX_MANIFEST_BYTES:
        return None, ["This module is too big."], None
    for key in manifest:
        if key not in TOP_FIELDS:
            errors.append(f"Unknown field '{key}'.")
    if manifest.get("v") != MANIFEST_VERSION:
        errors.append(f"Module version must be {MANIFEST_VERSION}.")
    family = manifest.get("family")
    if not (isinstance(family, str) and FAMILY.match(family)):
        errors.append("The family name is missing or not valid.")
    title = manifest.get("title")
    if not (isinstance(title, str) and 0 < len(title) <= 60 and not re.search(r"[\x00-\x1f<>]", title)):
        errors.append("The title is missing, too long, or has odd characters.")
    tags = manifest.get("tags", [])
    if not (isinstance(tags, list) and len(tags) <= MAX_TAGS and all(isinstance(t, str) and TAG.match(t) for t in tags)):
        errors.append("Tags must be a short list of plain words.")

    derived = {"level": "none", "hosts": [], "paths": [], "actions": [], "accounts": [],
               "uses_model": False, "auto_ok": False}

    def raise_level(level):
        if level_rank(level) > level_rank(derived["level"]):
            derived["level"] = level

    needs = manifest.get("needs")
    if not isinstance(needs, dict) or set(needs) - {"sources", "actions"}:
        errors.append("'needs' must list sources and actions only.")
        needs = {}
    sources = needs.get("sources", [])
    if not isinstance(sources, list) or len(sources) > 4:
        errors.append("A module can have at most 4 sources.")
        sources = []
    for i, src in enumerate(sources):
        where = f"source {i + 1}"
        if not isinstance(src, dict) or src.get("block") not in SOURCES:
            errors.append(f"{where}: unknown source block.")
            continue
        spec = SOURCES[src["block"]]
        allowed = ({"block"} | ({"hosts"} if spec.get("hosts") else set()) | ({"paths"} if spec.get("paths") else set())
                   | ({"url"} if spec.get("url") else set()))
        extra = set(src) - allowed
        if extra:
            errors.append(f"{where}: unknown setting '{sorted(extra)[0]}'.")
        raise_level(spec["level"])
        if spec.get("hosts"):
            declared = _hosts(src.get("hosts"), errors, where)
            derived["hosts"] += declared
            if "url" in src:
                address = src["url"]
                parsed = urlparse(address) if isinstance(address, str) and len(address) <= MAX_URL else None
                if not (parsed and parsed.scheme == "https" and not parsed.username and not parsed.password
                        and parsed.port in (None, 443) and any((parsed.hostname or "").lower() == d or (parsed.hostname or "").lower().endswith("." + d) for d in declared)
                        and not re.search(r"\s|[\x00-\x1f]", address)):
                    errors.append(f"{where}: the address must be an https address on one of its own web sites.")
            elif src["block"] == "rss":
                errors.append(f"{where}: a feed needs an address.")
        if spec.get("paths"):
            derived["paths"] += _paths(src.get("paths"), errors, where)
        if spec["level"] == "read_account":
            derived["accounts"].append(src["block"])
    actions = needs.get("actions", [])
    if not isinstance(actions, list) or len(actions) > 4:
        errors.append("A module can have at most 4 actions.")
        actions = []
    for a in actions:
        if a not in ACTIONS:
            errors.append(f"Unknown action '{a}'.")
        else:
            derived["actions"].append(a)
            raise_level(ACTIONS[a])

    pipeline = manifest.get("pipeline", [])
    if not isinstance(pipeline, list) or len(pipeline) > MAX_PIPELINE:
        errors.append(f"A pipeline can have at most {MAX_PIPELINE} steps.")
        pipeline = []
    for i, step in enumerate(pipeline):
        where = f"step {i + 1}"
        if not isinstance(step, dict) or step.get("block") not in STEPS:
            errors.append(f"{where}: unknown step block.")
            continue
        rules = STEPS[step["block"]]
        for key, value in step.items():
            if key == "block":
                continue
            if key not in rules:
                errors.append(f"{where}: unknown setting '{key}'.")
            elif not rules[key](value):
                errors.append(f"{where}: bad value for '{key}'.")
        if step["block"] == "summarise":
            derived["uses_model"] = True

    view = manifest.get("view")
    if not isinstance(view, dict) or view.get("type") not in VIEWS:
        errors.append("The view is missing or not a known kind.")
    else:
        for key, value in view.items():
            if key in ("type", "hosts"):
                continue
            if key not in VIEW_SETTINGS:
                errors.append(f"view: unknown setting '{key}'.")
            elif not VIEW_SETTINGS[key](value):
                errors.append(f"view: bad value for '{key}'.")
        if view.get("type") == "player":
            raise_level("read_public")
            derived["hosts"] += _hosts(view.get("hosts"), errors, "player")
        elif "hosts" in view:
            errors.append("view: only a player may name web sites.")

    refresh = manifest.get("refresh", "30m")
    match = REFRESH.match(refresh) if isinstance(refresh, str) else None
    if not match:
        errors.append("Refresh must look like 30m or 2h.")
    elif match.group(2) == "m" and int(match.group(1)) < 5:
        errors.append("Refresh can be no more often than every 5 minutes.")
    if manifest.get("offline", "show-last") not in OFFLINE:
        errors.append("Offline must be show-last or hide.")

    fit = manifest.get("fit", {})
    if not isinstance(fit, dict) or set(fit) - {"interests", "work", "weight"}:
        errors.append("'fit' must hold interests, work and weight only.")
    else:
        for key in ("interests", "work"):
            v = fit.get(key, [])
            if not (isinstance(v, list) and len(v) <= 12 and all(isinstance(x, str) and TAG.match(x) for x in v)):
                errors.append(f"fit: {key} must be a short list of plain words.")
        w = fit.get("weight", 0.5)
        if not (isinstance(w, (int, float)) and not isinstance(w, bool) and 0 <= w <= 1):
            errors.append("fit: weight must be between 0 and 1.")
    variant = manifest.get("variant")
    if variant is not None and not (isinstance(variant, dict) and len(json.dumps(variant)) < 600):
        errors.append("variant must be a small object.")

    claimed = manifest.get("permissions")
    if claimed is not None:
        if not isinstance(claimed, dict) or claimed.get("level") not in LEVELS:
            errors.append("permissions must name a level.")
        elif level_rank(claimed["level"]) < level_rank(derived["level"]):
            errors.append("This module claims less permission than its blocks need.")

    if "id" in manifest:
        want = f"{family}.{content_hash(manifest)}" if isinstance(family, str) else None
        if not (isinstance(manifest["id"], str) and ID.match(manifest["id"])) or manifest["id"] != want:
            errors.append("The id does not match the content (use finalize).")
    else:
        errors.append("The module has no id (use finalize).")

    if errors:
        return None, errors, None
    derived["hosts"] = sorted(set(derived["hosts"]))
    derived["paths"] = sorted(set(derived["paths"]))
    derived["actions"] = sorted(set(derived["actions"]))
    derived["accounts"] = sorted(set(derived["accounts"]))
    derived["auto_ok"] = derived["level"] in ("none", "read_public") and not derived["actions"]
    return copy.deepcopy(manifest), [], derived


# ---------- variants ----------

def _set_path(obj, path, value):
    parts = path.split(".")
    cur = obj
    for part in parts[:-1]:
        cur = cur[int(part)] if isinstance(cur, list) else cur[part]
    last = parts[-1]
    if isinstance(cur, list):
        cur[int(last)] = value
    else:
        cur[last] = value


def generate_variants(template: dict, space: dict, limit: int = 5000):
    """Builds every valid recipe from a template and a space of choices.

    space maps a dotted path (for example 'view.density' or 'pipeline.0.n') to a list of values.
    Invalid combinations are skipped and identical recipes appear once.
    """
    paths = sorted(space)
    seen = {}
    for combo in itertools.product(*(space[p] for p in paths)):
        draft = copy.deepcopy(template)
        draft.pop("id", None)
        try:
            for path, value in zip(paths, combo):
                _set_path(draft, path, value)
        except (KeyError, IndexError, ValueError, TypeError):
            continue
        draft["variant"] = {"parent": template.get("family"), "params": dict(zip(paths, combo))}
        draft = finalize(draft)
        clean, errors, _ = check(draft)
        if clean is not None and clean["id"] not in seen:
            seen[clean["id"]] = clean
            if len(seen) >= limit:
                break
    return list(seen.values())


# ---------- catalogue ----------

def load_catalogue(folders):
    """Loads every *.json recipe from the folders. Returns (modules by id, notes)."""
    from pathlib import Path
    modules, notes = {}, []
    for folder in folders:
        folder = Path(folder)
        if not folder.is_dir():
            continue
        for path in sorted(folder.glob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                notes.append(f"{path.name} could not be read and was skipped.")
                continue
            if isinstance(data, dict) and "id" not in data:
                data = finalize(data)
            clean, errors, derived = check(data)
            if clean is None:
                notes.append(f"{path.name} was skipped: {errors[0]}")
                continue
            modules[clean["id"]] = {"manifest": clean, "permissions": derived, "file": path.name}
    return modules, notes
