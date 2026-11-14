"""Hardware profile and model recommendation.

Detects this machine, tests the current model, and recommends the best free model
that will run well here. Nothing is downloaded or changed without a typed yes.

    python hardware_profile.py                 detect, report, test the current model
    python hardware_profile.py --no-test       same, without the speed test
    python hardware_profile.py --check         only test the current model
    python hardware_profile.py --inspect TAG   size, fit and tests for any model
    python hardware_profile.py --install TAG   download, test, then offer to switch
    python hardware_profile.py --use TAG       switch to an installed model by hand
    python hardware_profile.py --offline       never contact the Ollama registry

Anything detected can be overridden by hand in hardware_overrides.json. A manual
value always wins over a detected one.
"""

import argparse
import ctypes
import json
import os
import platform
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import requests

from model_config import role, save_role

HERE = Path(__file__).resolve().parent
PROFILE_FILE = HERE / "hardware.json"
OVERRIDES_FILE = HERE / "hardware_overrides.json"
CATALOG_FILE = HERE / "models_catalog.json"

GIB = 2**30
OVERRIDE_KEYS = ("ram_gb", "gpu_vram_gb", "gpu_name", "disk_free_gb", "reserve_vram_gb")


# ---------- small helpers ----------
def ollama_url() -> str:
    host = os.environ.get("OLLAMA_HOST", "127.0.0.1:11434").strip() or "127.0.0.1:11434"
    if not host.startswith("http"):
        host = "http://" + host
    return host.replace("0.0.0.0", "127.0.0.1").rstrip("/")


def say(text: str = "") -> None:
    print(text)


def problem(what: str, why: str, steps: list, instead: str = "") -> None:
    """Every failure says what happened, why, what to do, and what else works."""
    say()
    say("PROBLEM: " + what)
    say("Why: " + why)
    say("What to do:")
    for number, step in enumerate(steps, 1):
        say(f"  {number}. {step}")
    if instead:
        say("Instead: " + instead)


def confirm(question: str) -> bool:
    answer = input(question + " Type yes to continue: ").strip().lower()
    return answer in ("yes", "y")


def load_json(path: Path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except OSError:
        return default
    except ValueError:
        say(f"Note: {path.name} is not valid JSON, so it was ignored.")
        return default


def run(command: list, timeout: int = 10):
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
        return done.returncode, done.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return None, ""


# ---------- detection ----------
class MemoryStatus(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def cpu_name() -> str:
    system = platform.system()
    if system == "Windows":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
            ) as key:
                return str(winreg.QueryValueEx(key, "ProcessorNameString")[0]).strip()
        except OSError:
            pass
    elif system == "Linux":
        try:
            with open("/proc/cpuinfo", "r", encoding="utf-8") as f:
                for line in f:
                    if line.lower().startswith("model name"):
                        return line.split(":", 1)[1].strip()
        except OSError:
            pass
    return platform.processor() or "unknown"


def ram_total_gb():
    try:
        if platform.system() == "Windows":
            status = MemoryStatus()
            status.dwLength = ctypes.sizeof(status)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
            return round(status.ullTotalPhys / GIB, 1)
        if platform.system() == "Linux":
            with open("/proc/meminfo", "r", encoding="utf-8") as f:
                for line in f:
                    if line.startswith("MemTotal"):
                        return round(int(line.split()[1]) * 1024 / GIB, 1)
    except (OSError, ValueError, AttributeError):
        pass
    return None


def ollama_models_dir() -> Path:
    custom = os.environ.get("OLLAMA_MODELS")
    return Path(custom) if custom else Path.home() / ".ollama" / "models"


def disk_free_gb(path: Path):
    try:
        probe = Path(path)
        while not probe.exists() and probe != probe.parent:
            probe = probe.parent
        return round(shutil.disk_usage(probe).free / GIB, 1)
    except OSError:
        return None


def detect_gpu():
    """Returns (gpu dict or None, names of other adapters seen)."""
    code, out = run(
        [
            "nvidia-smi",
            "--query-gpu=name,memory.total,memory.free,driver_version",
            "--format=csv,noheader,nounits",
        ]
    )
    cards = []
    if code == 0 and out:
        for line in out.splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) >= 4:
                try:
                    cards.append(
                        {
                            "name": parts[0],
                            "vram_gb": round(float(parts[1]) / 1024, 2),
                            "vram_free_gb": round(float(parts[2]) / 1024, 2),
                            "driver": parts[3],
                            "vendor": "NVIDIA",
                        }
                    )
                except ValueError:
                    continue
    if cards:
        return max(cards, key=lambda c: c["vram_gb"]), []

    names = []
    if platform.system() == "Windows":
        code, out = run(
            ["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_VideoController).Name"],
            timeout=20,
        )
        if code == 0:
            names = [n.strip() for n in out.splitlines() if n.strip()]
    return None, names


def ollama_status() -> dict:
    info = {"installed": bool(shutil.which("ollama")), "running": False, "version": None, "models": []}
    try:
        reply = requests.get(ollama_url() + "/api/version", timeout=3)
        info["running"] = True
        info["version"] = reply.json().get("version")
        tags = requests.get(ollama_url() + "/api/tags", timeout=5).json().get("models", [])
        info["models"] = [
            {"name": m.get("name", ""), "size_gb": round(m.get("size", 0) / GIB, 1)} for m in tags
        ]
    except (requests.RequestException, ValueError):
        pass
    return info


def detect() -> dict:
    gpu, other = detect_gpu()
    store = ollama_models_dir()
    profile = {
        "detected_at": datetime.now().isoformat(timespec="seconds"),
        "os": f"{platform.system()} {platform.release()}",
        "cpu": cpu_name(),
        "cpu_threads": os.cpu_count(),
        "ram_gb": ram_total_gb(),
        "disk_path": str(store),
        "disk_free_gb": disk_free_gb(store),
        "gpu": gpu,
        "other_adapters": other,
        "reserve_vram_gb": None,
        "sources": {},
    }
    for key in ("ram_gb", "disk_free_gb"):
        profile["sources"][key] = "detected" if profile[key] is not None else "unknown"
    profile["sources"]["gpu"] = "detected" if gpu else "unknown"
    return profile


def apply_overrides(profile: dict, catalog_settings: dict) -> dict:
    overrides = load_json(OVERRIDES_FILE, {})
    if not isinstance(overrides, dict):
        overrides = {}

    def number(key):
        value = overrides.get(key)
        return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None

    if number("ram_gb") is not None:
        profile["ram_gb"], profile["sources"]["ram_gb"] = number("ram_gb"), "set by you"
    if number("disk_free_gb") is not None:
        profile["disk_free_gb"], profile["sources"]["disk_free_gb"] = number("disk_free_gb"), "set by you"
    if number("gpu_vram_gb") is not None:
        gpu = dict(profile["gpu"] or {"name": "unknown graphics card", "vendor": "unknown"})
        gpu["vram_gb"] = number("gpu_vram_gb")
        profile["gpu"], profile["sources"]["gpu"] = gpu, "set by you"
    if isinstance(overrides.get("gpu_name"), str) and overrides["gpu_name"].strip():
        gpu = dict(profile["gpu"] or {"vram_gb": 0, "vendor": "unknown"})
        gpu["name"] = overrides["gpu_name"].strip()
        profile["gpu"] = gpu
    reserve = number("reserve_vram_gb")
    if reserve is None:
        reserve = float(catalog_settings.get("reserve_vram_gb", 1.5))
    profile["reserve_vram_gb"] = reserve
    return profile


# ---------- sizes and fit ----------
def estimate_size_gb(params_b: float) -> float:
    """About 4-bit weights: roughly 0.6 GB per billion parameters plus a little."""
    return round(params_b * 0.6 + 0.4, 1)


def registry_size_gb(tag: str):
    """Exact download size from the Ollama registry, or None if it cannot be reached."""
    name, _, version = tag.partition(":")
    repo = name if "/" in name else "library/" + name
    url = f"https://registry.ollama.ai/v2/{repo}/manifests/{version or 'latest'}"
    try:
        reply = requests.get(
            url,
            headers={"Accept": "application/vnd.docker.distribution.manifest.v2+json"},
            timeout=10,
        )
        reply.raise_for_status()
        manifest = reply.json()
        total = sum(layer.get("size", 0) for layer in manifest.get("layers", []))
        total += manifest.get("config", {}).get("size", 0)
        return round(total / GIB, 1) if total else None
    except (requests.RequestException, ValueError, AttributeError):
        return None


def size_for(tag: str, entry, offline: bool):
    """(size in GB, 'exact' or 'estimate' or 'unknown')."""
    if not offline:
        exact = registry_size_gb(tag)
        if exact is not None:
            return exact, "exact"
    if entry and entry.get("params_b"):
        return estimate_size_gb(float(entry["params_b"])), "estimate"
    return None, "unknown"


def fit_for(size_gb, profile: dict) -> str:
    """'gpu', 'partial', 'cpu', 'too_big' or 'unknown'."""
    if size_gb is None:
        return "unknown"
    need = size_gb * 1.1 + 0.6  # room for the working memory the model uses while answering
    gpu = profile.get("gpu")
    vram = float(gpu["vram_gb"]) if gpu and gpu.get("vram_gb") else 0.0
    usable = max(0.0, vram - float(profile.get("reserve_vram_gb") or 0))
    ram = float(profile.get("ram_gb") or 0)
    ram_budget = max(0.0, ram * 0.5 - 2)
    if vram and need <= usable:
        return "gpu"
    if need <= usable + ram_budget:
        return "partial" if vram else "cpu"
    return "too_big"


FIT_TEXT = {
    "gpu": "fits on the graphics card (fast)",
    "partial": "shares graphics card and RAM (slower)",
    "cpu": "runs on the CPU only (slow)",
    "too_big": "too big for this machine",
    "unknown": "size unknown",
}


def recommend(profile: dict, catalog: dict) -> dict:
    models = [m for m in catalog.get("models", []) if m.get("trusted") and m.get("tools")]
    rows = []
    for entry in sorted(models, key=lambda m: m.get("tier", 0)):
        size = estimate_size_gb(float(entry["params_b"])) if entry.get("params_b") else None
        rows.append({"entry": entry, "size_gb": size, "fit": fit_for(size, profile)})
    on_gpu = [r for r in rows if r["fit"] == "gpu"]
    best = max(on_gpu, key=lambda r: r["entry"].get("tier", 0)) if on_gpu else None
    floor = best["entry"].get("tier", 0) if best else -1
    slower = [r for r in rows if r["fit"] in ("partial", "cpu") and r["entry"].get("tier", 0) > floor]
    stretch = max(slower, key=lambda r: r["entry"].get("tier", 0)) if slower else None
    if best is None and stretch is None:
        small = [r for r in rows if r["fit"] in ("partial", "cpu")]
        stretch = min(small, key=lambda r: r["entry"].get("tier", 0)) if small else None
    return {"rows": rows, "best": best, "stretch": stretch}


# ---------- talking to Ollama ----------
def chat(model: str, messages: list, options=None, tools=None, fmt=None, think=None, timeout=300):
    payload = {"model": model, "messages": messages, "stream": False, "options": options or {}}
    if tools:
        payload["tools"] = tools
    if fmt:
        payload["format"] = fmt
    if think is not None:
        payload["think"] = think
    reply = requests.post(ollama_url() + "/api/chat", json=payload, timeout=timeout)
    reply.raise_for_status()
    return reply.json()


def model_capabilities(tag: str):
    """What the model says it can do (for example tools, thinking), or None if unknown."""
    try:
        reply = requests.post(ollama_url() + "/api/show", json={"model": tag}, timeout=10)
        reply.raise_for_status()
        caps = reply.json().get("capabilities")
        return [str(c) for c in caps] if isinstance(caps, list) else None
    except (requests.RequestException, ValueError):
        return None


def gpu_share_percent(tag: str):
    """How much of the loaded model sits on the graphics card, if it is loaded."""
    try:
        loaded = requests.get(ollama_url() + "/api/ps", timeout=5).json().get("models", [])
    except (requests.RequestException, ValueError):
        return None
    for item in loaded:
        name = item.get("name") or item.get("model") or ""
        if name == tag or name == tag + ":latest":
            size = item.get("size") or 0
            if size:
                return round(100 * (item.get("size_vram") or 0) / size)
    return None


WEATHER_TOOL = {
    "type": "function",
    "function": {
        "name": "get_weather",
        "description": "Get the current weather for a city",
        "parameters": {
            "type": "object",
            "properties": {"city": {"type": "string", "description": "City name"}},
            "required": ["city"],
        },
    },
}


def run_checks(tag: str, think) -> dict:
    """Speed, tool calling and JSON output, measured on this machine."""
    results = {"tag": tag, "speed": None, "tools": None, "json": None, "error": None}
    prompt = [{"role": "user", "content": "Write two short sentences about the sea."}]
    try:
        first = chat(tag, prompt, options={"num_predict": 64, "temperature": 0}, think=think)
        second = chat(tag, prompt, options={"num_predict": 64, "temperature": 0}, think=think)
    except requests.RequestException as error:
        results["error"] = str(error)
        return results
    except ValueError as error:
        results["error"] = f"unreadable reply: {error}"
        return results

    seconds = (second.get("eval_duration") or 0) / 1e9
    count = second.get("eval_count") or 0
    results["speed"] = {
        "tokens_per_s": round(count / seconds, 1) if seconds and count else None,
        "load_s": round((first.get("load_duration") or 0) / 1e9, 1),
        "gpu_percent": gpu_share_percent(tag),
    }

    try:
        reply = chat(
            tag,
            [{"role": "user", "content": "What is the weather in Paris right now?"}],
            options={"num_predict": 120, "temperature": 0},
            tools=[WEATHER_TOOL],
            think=think,
        )
        calls = (reply.get("message") or {}).get("tool_calls") or []
        ok = False
        detail = "no tool call was made"
        if calls:
            function = calls[0].get("function", {})
            arguments = function.get("arguments") or {}
            ok = function.get("name") == "get_weather" and "city" in arguments
            detail = "called get_weather correctly" if ok else "made a call, but with wrong details"
        results["tools"] = {"ok": ok, "detail": detail}
    except (requests.RequestException, ValueError) as error:
        results["tools"] = {"ok": False, "detail": f"could not test ({error})"}

    try:
        reply = chat(
            tag,
            [{"role": "user", "content": 'Reply only with this JSON: {"ok": true}'}],
            options={"num_predict": 40, "temperature": 0},
            fmt="json",
            think=think,
        )
        parsed = json.loads((reply.get("message") or {}).get("content", ""))
        results["json"] = {"ok": isinstance(parsed, dict), "detail": "valid JSON"}
    except (requests.RequestException, ValueError) as error:
        results["json"] = {"ok": False, "detail": f"not valid JSON ({error})"}
    return results


def verdict(results: dict, min_speed: float) -> tuple:
    """(good enough, list of reasons it is not)."""
    reasons = []
    if results.get("error"):
        return False, [f"the model did not answer: {results['error']}"]
    speed = (results.get("speed") or {}).get("tokens_per_s")
    if speed is None:
        reasons.append("speed could not be measured")
    elif speed < min_speed:
        reasons.append(f"too slow for voice: {speed} tokens per second, wanted {min_speed} or more")
    if not (results.get("tools") or {}).get("ok"):
        reasons.append("it did not call a tool correctly, which Jarvis needs from step 3 on")
    if not (results.get("json") or {}).get("ok"):
        reasons.append("it did not return valid JSON")
    return not reasons, reasons


def print_checks(results: dict, min_speed: float) -> bool:
    say(f"Tests for {results['tag']}:")
    if results.get("error"):
        say(f"  The model did not answer: {results['error']}")
    else:
        speed = results["speed"]
        line = f"  Speed: {speed['tokens_per_s']} tokens per second once loaded; first load took {speed['load_s']} s"
        if speed.get("gpu_percent") is not None:
            line += f"; {speed['gpu_percent']}% of it is on the graphics card"
        say(line)
        say(f"  Tool calling: {'passed' if results['tools']['ok'] else 'FAILED'} ({results['tools']['detail']})")
        say(f"  JSON output: {'passed' if results['json']['ok'] else 'FAILED'} ({results['json']['detail']})")
    good, reasons = verdict(results, min_speed)
    if good:
        say("  Result: good enough for Jarvis.")
    else:
        say("  Result: not good enough yet:")
        for reason in reasons:
            say(f"    - {reason}")
    return good


# ---------- problems with Ollama itself ----------
def explain_ollama_problem(status: dict) -> bool:
    """Prints help and returns True if Ollama is ready to use."""
    if status["running"]:
        return True
    if not status["installed"]:
        problem(
            "Ollama is not installed, so there is no model to run.",
            "The ollama command was not found on this computer.",
            [
                "Download Ollama from ollama.com/download and run the installer.",
                "Open a new Terminal window and run: ollama --version",
                "Run this tool again.",
            ],
            "Jarvis can use a hosted model instead once you add a key (planned).",
        )
    else:
        problem(
            "Ollama is installed but not running.",
            f"Nothing answered at {ollama_url()}.",
            [
                "Open Ollama from the Start menu. It then runs in the tray near the clock.",
                "Or open a second Terminal window and run: ollama serve",
                "Run this tool again.",
            ],
        )
    return False


def is_installed(tag: str, status: dict) -> bool:
    names = {m["name"] for m in status["models"]}
    return tag in names or tag + ":latest" in names


# ---------- report ----------
def reasoning_for(tag: str, entry) -> object:
    """False switches thinking off for models that think; None leaves other models alone."""
    caps = model_capabilities(tag)
    if caps is not None:
        return False if "thinking" in caps else None
    if entry is not None:
        return False if entry.get("thinking") else None
    return None


def describe_gpu(profile: dict) -> str:
    gpu = profile.get("gpu")
    source = profile["sources"].get("gpu", "unknown")
    if gpu and gpu.get("vram_gb"):
        return f"{gpu['name']}, {gpu['vram_gb']} GB graphics memory ({source})"
    if profile.get("other_adapters"):
        return ", ".join(profile["other_adapters"]) + " (graphics memory could not be read)"
    return "none found"


def explain_missing_values(profile: dict) -> None:
    gpu = profile.get("gpu")
    if not gpu or not gpu.get("vram_gb"):
        problem(
            "The size of your graphics memory could not be read.",
            "nvidia-smi was not found or found no NVIDIA card, so only the CPU can be assumed.",
            [
                "Press Ctrl+Shift+Esc to open Task Manager, open the Performance tab, click GPU.",
                "Read the 'Dedicated GPU memory' figure at the bottom, in GB.",
                f"Create a file called hardware_overrides.json in {HERE} containing: "
                '{"gpu_vram_gb": 8}  (use your own number).',
                "Run this tool again.",
            ],
            "Until then, only small models that run on the CPU are recommended.",
        )
    if profile.get("ram_gb") is None:
        problem(
            "The amount of RAM could not be read.",
            "This system did not answer the memory query.",
            [
                "Open Settings, System, About and read 'Installed RAM'.",
                f'Put it in {HERE / "hardware_overrides.json"} as {{"ram_gb": 16}} (your own number).',
                "Run this tool again.",
            ],
        )


def print_report(profile: dict, status: dict, rec: dict) -> None:
    say("Your machine")
    say(f"  System:   {profile['os']}")
    say(f"  CPU:      {profile['cpu']} ({profile['cpu_threads']} threads)")
    say(f"  RAM:      {profile['ram_gb']} GB ({profile['sources'].get('ram_gb')})")
    say(f"  Graphics: {describe_gpu(profile)}")
    say(
        f"  Disk:     {profile['disk_free_gb']} GB free where models are stored "
        f"({profile['sources'].get('disk_free_gb')})"
    )
    if status["running"]:
        say(f"  Ollama:   running, version {status['version']}, {len(status['models'])} model(s) installed")
    elif status["installed"]:
        say("  Ollama:   installed but not running")
    else:
        say("  Ollama:   not installed")

    say()
    say("Models that suit Jarvis (sizes are estimates until you inspect one):")
    for row in rec["rows"]:
        entry = row["entry"]
        size = f"~{row['size_gb']} GB" if row["size_gb"] else "size unknown"
        mark = ""
        if status["running"] and is_installed(entry["tag"], status):
            mark = "  [installed]"
        say(f"  {entry['tag']:<14} {size:<10} {FIT_TEXT[row['fit']]}{mark}")
        if entry.get("note"):
            say(f"                 {entry['note']}")

    say()
    best, stretch = rec["best"], rec["stretch"]
    if best:
        say(f"Best fit: {best['entry']['tag']}, the strongest model that fits on your graphics card.")
    if stretch:
        tag = stretch["entry"]["tag"]
        say(f"Worth a try: {tag}. It {FIT_TEXT[stretch['fit']]}, so expect slower answers.")
        say(f"  See for yourself with: python hardware_profile.py --install {tag}")
    if not best and not stretch:
        say("No catalog model fits this machine. Check the notes above.")
    say("Newer models are not auto-recommended. Try one with: python hardware_profile.py --inspect <tag>")


# ---------- actions ----------
def current_thinking() -> dict:
    return role("thinking")


def cmd_report(args, catalog) -> int:
    profile = apply_overrides(detect(), catalog.get("settings", {}))
    with open(PROFILE_FILE, "w", encoding="utf-8") as f:
        json.dump(profile, f, indent=2)
    status = ollama_status()
    print_report(profile, status, recommend(profile, catalog))
    explain_missing_values(profile)
    say()
    say(f"Saved to {PROFILE_FILE.name}.")
    if not explain_ollama_problem(status):
        return 1
    cfg = current_thinking()
    tag = cfg["model"]
    say()
    say(f"Current thinking model: {tag}")
    if not is_installed(tag, status):
        problem(
            f"The model {tag} is not installed.",
            "Jarvis is set to use it, but Ollama does not have it.",
            [f"Run: ollama pull {tag}", "Run this tool again."],
            "Or pick another with: python hardware_profile.py --use <installed model>",
        )
        return 1
    if args.no_test:
        say("Speed test skipped (--no-test).")
        return 0
    say("Testing it now. This takes up to a minute.")
    results = run_checks(tag, cfg.get("reasoning"))
    print_checks(results, float(catalog.get("settings", {}).get("min_tokens_per_second", 15)))
    return 0


def cmd_check(args, catalog) -> int:
    status = ollama_status()
    if not explain_ollama_problem(status):
        return 1
    cfg = current_thinking()
    if not is_installed(cfg["model"], status):
        problem(
            f"The model {cfg['model']} is not installed.",
            "Jarvis is set to use it, but Ollama does not have it.",
            [f"Run: ollama pull {cfg['model']}"],
        )
        return 1
    results = run_checks(cfg["model"], cfg.get("reasoning"))
    print_checks(results, float(catalog.get("settings", {}).get("min_tokens_per_second", 15)))
    return 0


def find_entry(catalog: dict, tag: str):
    for entry in catalog.get("models", []):
        if entry.get("tag") == tag:
            return entry
    return None


def switch_to(tag: str, entry) -> None:
    cfg = current_thinking()
    values = {"model": tag, "reasoning": reasoning_for(tag, entry)}
    if cfg["model"] != tag:
        values["fallback"] = cfg["model"]
    save_role("thinking", values)
    say(f"Done. Jarvis will now use {tag}.")
    if values.get("fallback"):
        say(f"The previous model, {values['fallback']}, is kept as the fallback.")
        say(f"To go back at any time: python hardware_profile.py --use {values['fallback']}")
    say("Restart Jarvis for this to take effect.")


def cmd_inspect(args, catalog) -> int:
    tag = args.inspect
    profile = apply_overrides(detect(), catalog.get("settings", {}))
    entry = find_entry(catalog, tag)
    size, source = size_for(tag, entry, args.offline)
    fit = fit_for(size, profile)
    say(f"{tag}")
    if size is None:
        say("  Size: unknown (the registry could not be reached and this model is not in the catalog)")
    else:
        say(f"  Size: {size} GB ({source})")
    say(f"  On this machine: {FIT_TEXT[fit]}")
    if not entry or not entry.get("trusted"):
        say("  Not in the trusted list, so it is never recommended automatically. Judge it by the tests.")
    status = ollama_status()
    if not explain_ollama_problem(status):
        return 1
    if not is_installed(tag, status):
        say(f"  Not installed. To try it: python hardware_profile.py --install {tag}")
        return 0
    caps = model_capabilities(tag)
    if caps is not None:
        say(f"  The model says it can: {', '.join(caps) or 'nothing listed'}")
    results = run_checks(tag, reasoning_for(tag, entry))
    print_checks(results, float(catalog.get("settings", {}).get("min_tokens_per_second", 15)))
    return 0


def cmd_install(args, catalog) -> int:
    tag = args.install
    status = ollama_status()
    if not explain_ollama_problem(status):
        return 1
    profile = apply_overrides(detect(), catalog.get("settings", {}))
    entry = find_entry(catalog, tag)
    size, source = size_for(tag, entry, args.offline)
    fit = fit_for(size, profile)

    if is_installed(tag, status):
        say(f"{tag} is already installed. Running the tests instead.")
    else:
        say(f"Model: {tag}")
        say(f"  Download size: {'unknown' if size is None else str(size) + ' GB (' + source + ')'}")
        say(f"  On this machine: {FIT_TEXT[fit]}")
        free = profile.get("disk_free_gb")
        if size is not None and free is not None and free < size * 1.3:
            problem(
                f"There is not enough disk space for {tag}.",
                f"It needs about {round(size * 1.3, 1)} GB including working room, and {free} GB is free.",
                [
                    "List installed models with: ollama list",
                    "Remove one you do not use with: ollama rm <name>",
                    "Or move the model folder to a bigger drive by setting the OLLAMA_MODELS variable, then restart Ollama.",
                ],
                "Pick a smaller model from the catalog.",
            )
            return 1
        if fit == "too_big":
            say("  Warning: this is likely too big for the machine and may run very slowly or fail.")
        if not confirm("Download it now?"):
            say("Nothing was downloaded.")
            return 0
        try:
            code = subprocess.run(["ollama", "pull", tag]).returncode
        except OSError:
            code = None
        if code != 0:
            problem(
                f"The download of {tag} did not finish.",
                "The ollama pull command failed or was interrupted. A wrong model name also causes this.",
                [
                    "Check the name against ollama.com/library.",
                    "Check your internet connection and try the same command again; it resumes where it stopped.",
                    f"Run it yourself to see the error: ollama pull {tag}",
                ],
            )
            return 1

    results = run_checks(tag, reasoning_for(tag, entry))
    good = print_checks(results, float(catalog.get("settings", {}).get("min_tokens_per_second", 15)))
    say()
    if not good:
        say("Jarvis keeps using its current model. You can still switch by hand with:")
        say(f"  python hardware_profile.py --use {tag}")
        say(f"To free the space: ollama rm {tag}")
        return 0
    if confirm(f"Make {tag} the thinking model? The old one stays as the fallback."):
        switch_to(tag, entry)
    else:
        say("Left as it was.")
    return 0


def cmd_use(args, catalog) -> int:
    tag = args.use
    status = ollama_status()
    if not explain_ollama_problem(status):
        return 1
    if not is_installed(tag, status):
        problem(
            f"{tag} is not installed.",
            "Ollama only knows the models that have been downloaded.",
            [f"Run: python hardware_profile.py --install {tag}", f"Or: ollama pull {tag}"],
        )
        return 1
    switch_to(tag, find_entry(catalog, tag))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Hardware profile and model recommendation")
    parser.add_argument("--no-test", action="store_true", help="skip the speed test")
    parser.add_argument("--check", action="store_true", help="only test the current model")
    parser.add_argument("--inspect", metavar="TAG", help="size, fit and tests for any model")
    parser.add_argument("--install", metavar="TAG", help="download, test, then offer to switch")
    parser.add_argument("--use", metavar="TAG", help="switch to an installed model by hand")
    parser.add_argument("--offline", action="store_true", help="do not contact the Ollama registry")
    args = parser.parse_args()

    catalog = load_json(CATALOG_FILE, None)
    if not isinstance(catalog, dict) or not isinstance(catalog.get("models"), list):
        problem(
            "The model catalog could not be read.",
            f"{CATALOG_FILE.name} is missing or damaged.",
            [
                "Get a fresh copy of models_catalog.json from the project's GitHub repository.",
                f"Put it in {HERE}.",
                "Run this tool again.",
            ],
        )
        return 1

    if args.use:
        return cmd_use(args, catalog)
    if args.install:
        return cmd_install(args, catalog)
    if args.inspect:
        return cmd_inspect(args, catalog)
    if args.check:
        return cmd_check(args, catalog)
    return cmd_report(args, catalog)


if __name__ == "__main__":
    sys.exit(main())
