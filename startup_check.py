"""Notice when the computer's hardware has changed since the last run.

Called once when Jarvis starts. It only detects and compares; it never downloads
or switches a model. When something changed it says so once, saves the new
snapshot in hardware.json, and points at the tool that gives model advice:

    python hardware_profile.py

If anything goes wrong here, Jarvis still starts normally.
"""

import json

RAM_TOLERANCE_GB = 0.75  # detection wobbles a little between runs; real changes are bigger
VRAM_TOLERANCE_GB = 0.5


def _gpu_text(profile: dict) -> str:
    gpu = profile.get("gpu")
    if gpu and gpu.get("vram_gb"):
        return f"{gpu.get('name', 'unknown graphics card')} ({float(gpu['vram_gb']):.0f} GB)"
    return "no graphics card with readable memory"


def changes(old: dict, new: dict) -> list:
    """Plain sentences describing what is different, empty if nothing important is."""
    found = []
    old_gpu, new_gpu = old.get("gpu") or {}, new.get("gpu") or {}
    old_name, new_name = old_gpu.get("name"), new_gpu.get("name")
    old_vram, new_vram = float(old_gpu.get("vram_gb") or 0), float(new_gpu.get("vram_gb") or 0)
    if old_name != new_name or abs(old_vram - new_vram) > VRAM_TOLERANCE_GB:
        found.append(f"Graphics card: {_gpu_text(old)} -> {_gpu_text(new)}.")
    old_ram, new_ram = old.get("ram_gb"), new.get("ram_gb")
    if old_ram and new_ram and abs(float(old_ram) - float(new_ram)) > RAM_TOLERANCE_GB:
        found.append(f"Memory (RAM): {float(old_ram):.0f} GB -> {float(new_ram):.0f} GB.")
    return found


def run() -> list:
    """Lines to show the user. Empty when nothing changed or there is nothing to say."""
    try:
        import hardware_profile as hp
        from model_config import role

        catalog = hp.load_json(hp.CATALOG_FILE, None)
        if not isinstance(catalog, dict) or not isinstance(catalog.get("models"), list):
            return []
        current = hp.apply_overrides(hp.detect(), catalog.get("settings", {}))
        old = hp.load_json(hp.PROFILE_FILE, None)

        if not isinstance(old, dict) or "gpu" not in old:
            _save(hp, current)
            return [
                "I checked this computer for the first time: "
                f"{_gpu_text(current)}, {float(current.get('ram_gb') or 0):.0f} GB RAM.",
                "For advice on which model suits it, run: python hardware_profile.py",
            ]

        diff = changes(old, current)
        if not diff:
            return []
        _save(hp, current)

        notes = ["Your computer's hardware changed since I last looked:"]
        notes.extend("  " + line for line in diff)

        cfg = role("thinking")
        tag = cfg["model"]
        entry = hp.find_entry(catalog, tag)
        size, _ = hp.size_for(tag, entry, offline=True)
        before = hp.fit_for(size, old if old.get("reserve_vram_gb") is not None else {**old, "reserve_vram_gb": current.get("reserve_vram_gb")})
        after = hp.fit_for(size, current)

        if before == "gpu" and after != "gpu":
            notes.append(f"Your current model ({tag}) no longer fits comfortably, so answers may be slower.")
            fallback = (cfg.get("fallback") or "").strip()
            if fallback:
                notes.append(f"To switch to your saved fallback: python hardware_profile.py --use {fallback}")
            else:
                notes.append("To see a smaller model that fits: python hardware_profile.py")
        else:
            rec = hp.recommend(current, catalog)
            best = rec.get("best")
            tier = entry.get("tier", 0) if entry else None
            if best and tier is not None and best["entry"].get("tier", 0) > tier:
                notes.append(f"A stronger model now fits on your graphics card: {best['entry']['tag']}.")
                notes.append(f"To see for yourself: python hardware_profile.py --install {best['entry']['tag']}")
            else:
                notes.append("Your current model still suits it. For the full picture: python hardware_profile.py")
        return notes
    except Exception as error:  # never stop Jarvis from starting
        return [
            f"(I could not check your hardware this time: {error}.)",
            "(Jarvis works normally. To look into it: python hardware_profile.py)",
        ]


def _save(hp, profile: dict) -> None:
    try:
        with open(hp.PROFILE_FILE, "w", encoding="utf-8") as f:
            json.dump(profile, f, indent=2)
    except OSError:
        pass
