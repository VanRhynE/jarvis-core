"""Things Jarvis remembers about you, kept in memory.json as a plain list.

The file is yours: you can open it, read it and edit it by hand. If it is ever
damaged, a copy is kept as memory.json.broken and Jarvis starts with an empty list
instead of stopping.
"""

import json
import os
import re

MEMORY_FILE = "memory.json"


def _same(a: str, b: str) -> bool:
    return re.sub(r"\s+", " ", a).strip().lower() == re.sub(r"\s+", " ", b).strip().lower()


def load_facts() -> list[str]:
    if not os.path.exists(MEMORY_FILE):
        return []
    try:
        with open(MEMORY_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        # Keep the damaged file so nothing is lost, and carry on with an empty list.
        try:
            os.replace(MEMORY_FILE, MEMORY_FILE + ".broken")
        except OSError:
            pass
        return []
    if not isinstance(data, list):
        return []
    return [item for item in data if isinstance(item, str) and item.strip()]


def save_facts(facts: list[str]) -> None:
    temp = MEMORY_FILE + ".tmp"
    with open(temp, "w", encoding="utf-8") as f:
        json.dump(facts, f, indent=2, ensure_ascii=False)
    os.replace(temp, MEMORY_FILE)


def add_fact(text: str) -> bool:
    """Save a fact. Returns False if it was already remembered."""
    facts = load_facts()
    if any(_same(text, known) for known in facts):
        return False
    facts.append(text.strip())
    save_facts(facts)
    return True


def forget_fact(number: int) -> str | None:
    facts = load_facts()
    if 1 <= number <= len(facts):
        removed = facts.pop(number - 1)
        save_facts(facts)
        return removed
    return None


LIST_PHRASES = (
    "memories",
    "my memories",
    "what do you remember",
    "what do you remember about me",
    "what do you know about me",
)


def handle_command(text: str):
    """The memory commands. Returns the reply, or None if this is not a memory command."""
    stripped = text.strip()
    lowered = stripped.lower().strip(" .!?")

    fact = None
    if lowered.startswith("remember:"):
        fact = stripped[len("remember:"):].strip()
        if not fact:
            return "Nothing to remember. Write it after 'remember:'."
    else:
        match = re.match(r"^remember that\s+(.+)$", stripped, re.IGNORECASE | re.DOTALL)
        if match:
            fact = match.group(1).strip()

    if fact is not None:
        if add_fact(fact):
            return f"Got it. I will remember: {fact}"
        return f"I already remember that: {fact}"

    if lowered in LIST_PHRASES:
        facts = load_facts()
        if not facts:
            return "I don't remember anything yet. Tell me with: remember: ..."
        return "\n".join(f"{i}. {item}" for i, item in enumerate(facts, 1)) + (
            "\n(Say 'forget 2' to remove one. They are kept in memory.json on this computer.)"
        )

    if lowered.startswith("forget "):
        number = lowered[len("forget "):].strip()
        if number.isdigit():
            removed = forget_fact(int(number))
            if removed is None:
                return "There is no memory with that number. Say 'memories' to see the list."
            return f"Forgotten: {removed}"
        return "Use 'forget 2' with the number from 'memories'."

    return None
