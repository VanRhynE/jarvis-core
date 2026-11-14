import json
import os

MEMORY_FILE = "memory.json"


def load_facts() -> list[str]:
    if not os.path.exists(MEMORY_FILE):
        return []
    with open(MEMORY_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def save_facts(facts: list[str]) -> None:
    with open(MEMORY_FILE, "w", encoding="utf-8") as f:
        json.dump(facts, f, indent=2, ensure_ascii=False)


def add_fact(text: str) -> None:
    facts = load_facts()
    facts.append(text)
    save_facts(facts)


def forget_fact(number: int) -> str | None:
    facts = load_facts()
    if 1 <= number <= len(facts):
        removed = facts.pop(number - 1)
        save_facts(facts)
        return removed
    return None