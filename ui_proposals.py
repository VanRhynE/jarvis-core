"""Suggested changes to the screen, waiting for a yes or no.

This is the hook the Engineer uses to change the interface. It can only *suggest*: a suggestion
is checked here, shown on the screen with a preview, and nothing changes until the person
approves it. Approving saves it exactly as if they had made the change by hand in the Customise
window, so a restore point is made and it can be undone.

Rules (kept in code, not in the prompt):
  * A suggestion changes the layout, a theme, or both. Nothing else.
  * The layout and theme are checked by the same rules as the Customise window (a visible
    conversation, valid colours, size limits).
  * At most a few suggestions wait at once, and each can be answered once.
  * Only code running inside Jarvis can make a suggestion; the screen can only answer one.
"""

import itertools
import threading

import ui_spec
from events import UI_CHANGED, UI_PROPOSAL, UI_PROPOSAL_RESOLVED

MAX_PENDING = 5
MAX_TITLE = 80
MAX_WHY = 400


class ProposalBox:
    def __init__(self, bus):
        self.bus = bus
        self._pending = {}
        self._ids = itertools.count(1)
        self._lock = threading.Lock()

    def propose(self, title: str, why: str, layout=None, theme=None):
        """Returns (ok, id_or_message). theme is {"name": ..., "tokens": {...}}."""
        if not isinstance(title, str) or not title.strip():
            return False, "A suggestion needs a title."
        if layout is None and theme is None:
            return False, "A suggestion has to change the layout or a theme."
        clean_layout = None
        if layout is not None:
            errors = ui_spec.check_layout_for_save(layout)
            if errors:
                return False, errors[0]
            clean_layout, _ = ui_spec.validate_layout(layout)
        clean_theme = None
        if theme is not None:
            name = theme.get("name") if isinstance(theme, dict) else None
            tokens = theme.get("tokens") if isinstance(theme, dict) else None
            if not (isinstance(name, str) and ui_spec._ID.match(name)):
                return False, "The suggested theme needs a valid name."
            clean, _ = ui_spec.validate_theme(tokens if isinstance(tokens, dict) else {})
            if not clean or len(clean) > ui_spec.MAX_THEME_TOKENS:
                return False, "The suggested theme had no usable colours or sizes."
            clean_theme = {"name": name, "tokens": clean}
        with self._lock:
            if len(self._pending) >= MAX_PENDING:
                return False, "Too many suggestions are waiting. Answer some first."
            pid = f"p{next(self._ids)}"
            self._pending[pid] = {"layout": clean_layout, "theme": clean_theme}
        self.bus.publish(UI_PROPOSAL, id=pid, title=title.strip()[:MAX_TITLE], why=str(why or "")[:MAX_WHY],
                         layout=clean_layout, theme=clean_theme)
        return True, pid

    def pending(self) -> list:
        with self._lock:
            return sorted(self._pending)

    def answer(self, pid: str, approved: bool):
        """Returns (ok, message). A suggestion can be answered once."""
        with self._lock:
            change = self._pending.pop(pid, None)
        if change is None:
            return False, "That suggestion is no longer waiting."
        if not approved:
            self.bus.publish(UI_PROPOSAL_RESOLVED, id=pid, approved=False)
            return True, "Okay, nothing was changed."
        notes = []
        if change["layout"] is not None:
            ok, message, _ = ui_spec.save_user_layout(change["layout"])
            if not ok:
                self.bus.publish(UI_PROPOSAL_RESOLVED, id=pid, approved=False)
                return False, message
            notes.append("layout")
        if change["theme"] is not None:
            ok, message, _ = ui_spec.save_user_theme(change["theme"]["name"], change["theme"]["tokens"])
            if not ok:
                self.bus.publish(UI_PROPOSAL_RESOLVED, id=pid, approved=False)
                return False, message
            notes.append("theme")
        self.bus.publish(UI_CHANGED, what=notes[-1])
        self.bus.publish(UI_PROPOSAL_RESOLVED, id=pid, approved=True,
                         use_theme=change["theme"]["name"] if change["theme"] else None)
        return True, "Done. You can undo it from History in the Customise window."


def sample_proposal() -> dict:
    """A harmless example, so the suggestion card can be tried before the Engineer exists."""
    layout = ui_spec.load_layout(safe=True)[0]
    layout = {**layout, "panels": [dict(p) for p in layout["panels"]]}
    for panel in layout["panels"]:
        if panel["type"] == "evidence":
            panel["mode"] = "expert"
    themes = ui_spec.load_themes(safe=True)[0]
    tokens = {**themes["dark"], "--accent": "#e0a458", "--accent-fg": "#241503", "--user-bubble": "#2f2a22"}
    return {
        "title": "Try a warmer look and tidy the side column",
        "why": "This is a sample suggestion. It shows 'How I answered' only in expert view and adds a warm amber theme called dusk. Nothing changes unless you apply it.",
        "layout": layout,
        "theme": {"name": "dusk", "tokens": tokens},
    }
