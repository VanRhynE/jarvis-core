"""Choosing modules for a person.

Rules (kept in code, not in the prompt):
  * Only modules that passed the checks in modules.py are considered.
  * A module is chosen because the profile matches what it says it fits; the reason is kept.
  * No more than one module per family, so a layout is never ten versions of the same feed.
  * Modules that need account access or actions are marked so the person is asked first.
"""


def _wanted(facts):
    """Maps a lower-case word to the strongest weight among the person's facts."""
    wanted = {}
    for f in facts:
        if f["kind"] in ("interest", "work", "app"):
            key = f["value"].lower()
            wanted[key] = max(wanted.get(key, 0.0), f["weight"])
    return wanted


def score(manifest, wanted):
    fit = manifest.get("fit", {})
    names = [x.lower() for x in fit.get("interests", []) + fit.get("work", []) + manifest.get("tags", [])]
    hits = [(n, wanted[n]) for n in names if n in wanted]
    if not hits:
        return 0.0, []
    total = min(1.0, sum(w for _, w in hits) / 1.5)
    return round(total * float(fit.get("weight", 0.5)), 4), list(dict.fromkeys(n for n, _ in hits))


def rank_modules(modules, facts, k=6, min_score=0.05):
    """modules: the dict from modules.load_catalogue. Returns a list of choices, best first."""
    wanted = _wanted(facts)
    scored = []
    for mid, entry in modules.items():
        s, why = score(entry["manifest"], wanted)
        if s >= min_score:
            scored.append((s, mid, why))
    scored.sort(key=lambda t: (-t[0], t[1]))
    chosen, families = [], set()
    for s, mid, why in scored:
        entry = modules[mid]
        family = entry["manifest"]["family"]
        if family in families:
            continue
        families.add(family)
        perm = entry["permissions"]
        chosen.append({
            "id": mid, "family": family, "title": entry["manifest"]["title"], "score": s,
            "because": why,
            "reason": "Added because it fits: " + ", ".join(why[:3]) + ".",
            "needs_approval": not perm["auto_ok"],
            "level": perm["level"],
        })
        if len(chosen) >= k:
            break
    return chosen
