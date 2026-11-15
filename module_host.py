"""Runs modules: reads the checked recipes, fetches or lists their data, shapes it, and hands the screen plain items.

Rules (kept in code, not in the prompt):
  * Only recipes that passed modules.check are ever run.
  * A recipe that reads an account or performs actions is not run until the person approved it.
  * Web feeds: https only, no passwords or ports, the address and every redirect must stay on the
    recipe's own sites, a size limit, and any XML that declares entities is refused.
  * Local folders: only names, sizes and dates of the entries directly inside a standard folder.
    File contents are never read, and nothing is followed into other folders.
  * Everything fetched is untrusted text: it is cleaned, cut to length and shown as text. A link is
    kept only if it is https on one of the recipe's sites. Nothing fetched is ever obeyed.
  * When the network fails, the last good copy is shown and marked as old (if the recipe allows it).
"""

import ipaddress
import json
import os
import re
import socket
import tempfile
import threading
import urllib.error
import urllib.request
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlparse
from xml.etree import ElementTree

import computer
import modules

HERE = Path(__file__).resolve().parent
SHIPPED_DIR = HERE / "modules"
USER_DIR = HERE / "modules_user"

MAX_FEED_BYTES = 600_000
MAX_ITEMS_READ = 100
MAX_FOLDER_ENTRIES = 300
FETCH_TIMEOUT = 8
TITLE_LIMIT = 160
SUMMARY_LIMIT = 240
LINK_LIMIT = 300
NOT_CONNECTED = {"api": "This data source is not connected yet.",
                 "calendar": "Your calendar is not connected yet.",
                 "mail": "Your mail is not connected yet."}

_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_TAGS = re.compile(r"<[^>]*>")
_SPACE = re.compile(r"\s+")
_HIDDEN_NAMES = {"desktop.ini", "thumbs.db"}


# ---------- cleaning ----------
def clean_text(value, limit):
    text = _TAGS.sub(" ", str(value or ""))
    text = _CONTROL.sub(" ", text)
    text = _SPACE.sub(" ", text).strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def host_ok(host, declared):
    host = (host or "").lower()
    return any(host == d or host.endswith("." + d) for d in declared)


def clean_link(value, declared):
    """Returns the link if it is a plain https address on one of the sites, else None."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not value or len(value) > LINK_LIMIT or re.search(r"\s|[\x00-\x1f]", value):
        return None
    try:
        parsed = urlparse(value)
        port = parsed.port
    except ValueError:
        return None
    if parsed.scheme != "https" or parsed.username or parsed.password or port not in (None, 443):
        return None
    return value if host_ok(parsed.hostname, declared) else None


def parse_date(value):
    """Returns an ISO time in UTC, or '' when the text is not a date."""
    if not value or not isinstance(value, str):
        return ""
    value = value.strip()
    parsed = None
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return ""
    if parsed is None:
        return ""
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat(timespec="seconds")


# ---------- feeds ----------
def parse_feed(data: bytes, declared, source=""):
    """Reads RSS or Atom. Raises ValueError when it cannot be trusted or understood."""
    if len(data) > MAX_FEED_BYTES:
        raise ValueError("The feed was too large.")
    head = data[:4096].lower()
    if b"<!doctype" in head or b"<!entity" in data.lower():
        raise ValueError("The feed used a feature that is not allowed.")
    try:
        root = ElementTree.fromstring(data)
    except ElementTree.ParseError as error:
        raise ValueError("The feed could not be read.") from error

    def local(tag):
        return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""

    def child_text(node, *names):
        for child in node:
            if local(child.tag) in names and (child.text or "").strip():
                return child.text
        return ""

    entries = [n for n in root.iter() if local(n.tag) in ("item", "entry")][:MAX_ITEMS_READ]
    items = []
    for node in entries:
        title = clean_text(child_text(node, "title"), TITLE_LIMIT)
        if not title:
            continue
        link = None
        for child in node:
            if local(child.tag) != "link":
                continue
            candidate = child.attrib.get("href") or (child.text or "")
            link = clean_link(candidate, declared)
            if link:
                break
        items.append({
            "title": title,
            "link": link,
            "date": parse_date(child_text(node, "pubDate", "published", "updated", "date")),
            "summary": clean_text(child_text(node, "description", "summary", "content"), SUMMARY_LIMIT),
            "tags": clean_text(" ".join((c.text or c.attrib.get("term", "")) for c in node if local(c.tag) == "category"), 120),
            "source": source,
        })
    return items


def _public_address(host):
    """Best effort: the site must not point at this computer or the home network."""
    try:
        infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except OSError as error:
        raise ValueError("The site could not be found.") from error
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise ValueError("The site points somewhere that is not public.")


class _StayOnSites(urllib.request.HTTPRedirectHandler):
    def __init__(self, declared):
        self.declared = declared

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not clean_link(newurl, self.declared):
            raise urllib.error.URLError("The feed moved to a place that is not allowed.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def default_fetch(url, declared):
    """Returns the bytes at an https address on the declared sites. Raises ValueError or OSError."""
    if not clean_link(url, declared):
        raise ValueError("That address is not allowed.")
    _public_address(urlparse(url).hostname)
    opener = urllib.request.build_opener(_StayOnSites(declared))
    request = urllib.request.Request(url, headers={"User-Agent": "Jarvis/1.0 (+local assistant)",
                                                   "Accept": "application/rss+xml, application/atom+xml, application/xml;q=0.9"})
    with opener.open(request, timeout=FETCH_TIMEOUT) as response:
        if not clean_link(response.geturl(), declared):
            raise ValueError("The feed moved to a place that is not allowed.")
        data = response.read(MAX_FEED_BYTES + 1)
    if len(data) > MAX_FEED_BYTES:
        raise ValueError("The feed was too large.")
    return data


# ---------- local folders ----------
def list_folder(place, with_size=False):
    """Names, kinds, sizes and dates of what is directly in a standard folder. No contents, no sub-folders."""
    if place not in modules.PATH_ROOTS:
        return []
    folder = computer.place_path(place)
    items = []
    try:
        with os.scandir(folder) as scan:
            for entry in scan:
                if len(items) >= MAX_FOLDER_ENTRIES:
                    break
                name = entry.name
                if name.startswith(".") or name.lower() in _HIDDEN_NAMES:
                    continue
                try:
                    stat = entry.stat(follow_symlinks=False)
                    is_dir = entry.is_dir(follow_symlinks=False)
                except OSError:
                    continue
                item = {"title": clean_text(name, TITLE_LIMIT), "link": None,
                        "date": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(timespec="seconds"),
                        "summary": "Folder" if is_dir else (name.rsplit(".", 1)[-1].lower() + " file" if "." in name else "File"),
                        "source": place.capitalize(), "kind": "folder" if is_dir else "file"}
                if with_size and not is_dir:
                    item["size"] = stat.st_size
                items.append(item)
    except OSError:
        return []
    return items


# ---------- steps ----------
def _key_date(item):
    return item.get("date") or ""


def apply_steps(items, pipeline, interests=()):
    words = [w.lower() for w in interests if isinstance(w, str) and w]
    for step in pipeline:
        block = step["block"]
        if block == "limit":
            items = items[: step["n"]]
        elif block == "sort":
            field = {"modified": "date", "title": "title", "date": "date"}.get(step["by"], step["by"])
            items = sorted(items, key=lambda i: str(i.get(field) or ""), reverse=step.get("order", "desc") == "desc")
        elif block == "filter":
            # Several words can be given with "|" (any of them). Matched against the title, summary and tags.
            needles = [n.strip() for n in step["contains"].lower().split("|") if n.strip()]
            if step["field"] in ("title", "summary", "tags"):
                def text(i):
                    return " ".join(str(i.get(k) or "") for k in ("title", "summary", "tags")).lower()
            else:
                def text(i):
                    return str(i.get(step["field"]) or i.get("title") or "").lower()
            items = [i for i in items if any(n in text(i) for n in needles)]
        elif block == "dedupe":
            field = step["by"] if step["by"] in ("title", "link", "source") else "title"
            seen, kept = set(), []
            for i in items:
                key = str(i.get(field) or i.get("title")).lower()
                if key not in seen:
                    seen.add(key)
                    kept.append(i)
            items = kept
        elif block == "rank":
            if step["by"] == "interests" and words:
                def hits(i):
                    text = (i.get("title", "") + " " + i.get("summary", "")).lower()
                    return sum(1 for w in words if w in text)
                items = sorted(items, key=lambda i: (hits(i), _key_date(i)), reverse=True)
            else:
                items = sorted(items, key=_key_date, reverse=True)
        elif block == "group":
            items = sorted(items, key=lambda i: str(i.get(step["by"]) or ""))
        # 'summarise' needs the language model and is skipped here; items already carry a short summary.
    return items


# ---------- the host ----------
def _atomic_write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def _read(path: Path, default):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, type(default)) else default
    except (OSError, ValueError):
        return default


def _refresh_seconds(manifest):
    match = modules.REFRESH.match(manifest.get("refresh", "30m"))
    if not match:
        return 1800
    return int(match.group(1)) * (60 if match.group(2) == "m" else 3600)


class ModuleHost:
    def __init__(self, shipped=None, user=None, fetch=None, interests=None, now=None):
        self.shipped = Path(shipped or SHIPPED_DIR)
        self.user = Path(user or USER_DIR)
        self.fetch = fetch or default_fetch
        self.interests = interests or (lambda: [])
        self.now = now or (lambda: datetime.now(timezone.utc))
        self._lock = threading.Lock()
        self.catalogue, self.notes = {}, []
        self.reload()

    # --- catalogue and state ---
    def reload(self):
        self.catalogue, self.notes = modules.load_catalogue([self.shipped, self.user])

    @property
    def _state_file(self):
        return self.user / "state.json"

    @property
    def _cache_file(self):
        return self.user / "cache.json"

    def enabled(self) -> dict:
        """family -> module id, only for modules that still exist."""
        raw = _read(self._state_file, {}).get("enabled", {})
        if not isinstance(raw, dict):
            return {}
        return {f: m for f, m in raw.items() if isinstance(m, str) and m in self.catalogue
                and self.catalogue[m]["manifest"]["family"] == f}

    def find(self, name):
        """Finds a module by id, family or title (the whole name first, then part of it)."""
        text = (name or "").strip().lower()
        if not text:
            return None
        text = re.sub(r"^(the|my|a)\s+", "", text)
        text = re.sub(r"\s+module$", "", text)
        for mid, entry in self.catalogue.items():
            m = entry["manifest"]
            if text in (mid, m["family"], m["title"].lower()):
                return mid
        matches = [mid for mid, e in self.catalogue.items()
                   if text in e["manifest"]["title"].lower() or text in e["manifest"]["family"].replace("-", " ")]
        return matches[0] if len(matches) == 1 else None

    def describe_needs(self, mid):
        perm = self.catalogue[mid]["permissions"]
        parts = []
        if perm["hosts"]:
            parts.append("read " + ", ".join(perm["hosts"]))
        if perm["paths"]:
            parts.append("list the names in your " + ", ".join(perm["paths"]) + " folder")
        if perm["accounts"]:
            parts.append("read your " + ", ".join(perm["accounts"]))
        if perm["actions"]:
            parts.append("be able to ask to " + ", ".join(a.replace("_", " ") for a in perm["actions"]))
        return "; ".join(parts) if parts else "use nothing outside itself"

    # Recipes whose data cannot be fetched yet are not suggested to anyone. video-feed needs a channel list.
    NOT_READY = {"video-feed"}

    def ready(self, mid):
        """True when every source of the recipe can be read today (so a person is not offered an empty panel)."""
        entry = self.catalogue.get(mid)
        if entry is None:
            return False
        manifest = entry["manifest"]
        if manifest["family"] in self.NOT_READY:
            return False
        return all(s["block"] not in NOT_CONNECTED for s in manifest["needs"]["sources"])

    def status(self):
        enabled = set(self.enabled().values())
        out = []
        for mid, entry in sorted(self.catalogue.items(), key=lambda kv: kv[1]["manifest"]["title"].lower()):
            m, perm = entry["manifest"], entry["permissions"]
            out.append({"id": mid, "family": m["family"], "title": m["title"], "view": m["view"]["type"],
                        "level": perm["level"], "auto_ok": perm["auto_ok"], "needs": self.describe_needs(mid), "ready": self.ready(mid),
                        "enabled": mid in enabled})
        return out

    def enable(self, name, approved=False):
        """Returns (ok, message, module id). A module that is not auto_ok needs approved=True."""
        mid = self.find(name)
        if mid is None:
            return False, "I do not have a module called that. Say 'modules' to see the list.", None
        entry = self.catalogue[mid]
        if not entry["permissions"]["auto_ok"] and not approved:
            return False, f"'{entry['manifest']['title']}' needs your approval first.", mid
        with self._lock:
            state = _read(self._state_file, {})
            enabled = state.get("enabled") if isinstance(state.get("enabled"), dict) else {}
            enabled[entry["manifest"]["family"]] = mid
            _atomic_write(self._state_file, {"enabled": enabled})
        return True, f"'{entry['manifest']['title']}' is on.", mid

    def disable(self, name):
        mid = self.find(name)
        if mid is None:
            return False, "I do not have a module called that.", None
        family = self.catalogue[mid]["manifest"]["family"]
        with self._lock:
            state = _read(self._state_file, {})
            enabled = state.get("enabled") if isinstance(state.get("enabled"), dict) else {}
            enabled.pop(family, None)
            _atomic_write(self._state_file, {"enabled": enabled})
        return True, f"'{self.catalogue[mid]['manifest']['title']}' is off.", mid

    # --- data ---
    def resolve(self, key):
        """A module id, or a family name (meaning the one that is on, else the shipped one)."""
        if key in self.catalogue:
            return key
        enabled = self.enabled()
        if key in enabled:
            return enabled[key]
        for mid, e in self.catalogue.items():
            if e["manifest"]["family"] == key:
                return mid
        return None

    def _gather(self, mid):
        """Reads every source. Returns (items, notes, failed)."""
        entry = self.catalogue[mid]
        manifest = entry["manifest"]
        items, notes, failures, tried = [], [], 0, 0
        for src in manifest["needs"]["sources"]:
            block = src["block"]
            if block in NOT_CONNECTED:
                notes.append(NOT_CONNECTED[block])
            elif block == "rss":
                tried += 1
                declared = src["hosts"]
                host = urlparse(src["url"]).hostname or declared[0]
                try:
                    items += parse_feed(self.fetch(src["url"], declared), declared, source=host.removeprefix("www."))
                except (ValueError, OSError) as error:
                    failures += 1
                    notes.append(f"{host.removeprefix('www.')}: {clean_text(error, 100).rstrip('.') or 'could not be reached'}.")
            elif block in ("folder_list", "file_meta"):
                for place in src["paths"]:
                    items += list_folder(place, with_size=block == "file_meta")
            elif block == "static":
                if "launch_app" in manifest["needs"]["actions"]:
                    items += self._launcher_items()
        # The same story from two feeds is shown once (the first copy that has a link wins).
        merged = {}
        for item in sorted(items, key=lambda i: i.get("link") is None):
            merged.setdefault((item["kind"] if "kind" in item else "", item["title"].lower()), item)
        items = [i for i in items if merged.get(((i["kind"] if "kind" in i else ""), i["title"].lower())) is i]
        return items, notes, tried > 0 and failures == tried

    def _launcher_items(self):
        cfg = computer.load()
        out = []
        for name, app in sorted(cfg["apps"].items()):
            if app["level"] == "never":
                continue
            out.append({"title": clean_text(app["label"], 60), "link": None, "date": "", "summary": "",
                        "source": "Apps", "kind": "app", "command": f"launch {name}"})
        return out

    def data(self, key):
        """What a panel shows. Never raises. Returns a dict the screen can draw as it is."""
        mid = self.resolve(key)
        if mid is None:
            return {"ok": False, "message": "That module is not available.", "items": []}
        entry = self.catalogue[mid]
        manifest, perm = entry["manifest"], entry["permissions"]
        if not perm["auto_ok"] and mid not in self.enabled().values():
            return {"ok": False, "message": "This module has not been approved yet.", "items": []}
        base = {"ok": True, "id": mid, "family": manifest["family"], "title": manifest["title"],
                "view": manifest["view"], "needs_approval": not perm["auto_ok"]}
        # Local lists and the launcher are cheap and should always be current; only web data is kept.
        online = any(s["block"] == "rss" for s in manifest["needs"]["sources"])
        cache = _read(self._cache_file, {})
        cached = cache.get(mid) if isinstance(cache.get(mid), dict) else None
        if online and cached:
            try:
                age = (self.now() - datetime.fromisoformat(cached["at"])).total_seconds()
            except (KeyError, ValueError, TypeError):
                age = None
            if age is not None and 0 <= age < _refresh_seconds(manifest):
                return {**base, "items": cached["items"], "notes": cached.get("notes", []), "stale": False,
                        "updated": cached["at"]}
        with self._lock:
            items, notes, all_failed = self._gather(mid)
        items = apply_steps(items, manifest["pipeline"], self.interests())
        now = self.now().isoformat(timespec="seconds")
        if online and all_failed:
            if cached and manifest.get("offline", "show-last") == "show-last":
                return {**base, "items": cached["items"], "notes": notes + ["Showing the last copy."], "stale": True,
                        "updated": cached.get("at", "")}
            return {**base, "items": [], "notes": notes, "stale": False, "updated": ""}
        if online:
            cache[mid] = {"at": now, "items": items, "notes": notes}
            _atomic_write(self._cache_file, dict(list(cache.items())[-30:]))
        return {**base, "items": items, "notes": notes, "stale": False, "updated": now}
