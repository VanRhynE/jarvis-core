import json
import os

PERSONA_FILE = "persona.json"

DEFAULT_PERSONA = {
    "name": "Jarvis",
    "tone": "friendly and relaxed",
    "voice": {"provider": "piper", "model": "en_US-lessac-medium", "speed": 1.0},
}


def save_persona(persona: dict) -> None:
    with open(PERSONA_FILE, "w", encoding="utf-8") as f:
        json.dump(persona, f, indent=2, ensure_ascii=False)


def load_persona() -> dict:
    persona = json.loads(json.dumps(DEFAULT_PERSONA))
    if os.path.exists(PERSONA_FILE):
        with open(PERSONA_FILE, "r", encoding="utf-8") as f:
            stored = json.load(f)
        persona.update({k: v for k, v in stored.items() if k != "voice"})
        persona["voice"].update(stored.get("voice", {}))
    else:
        save_persona(persona)
    return persona


def persona_prompt(persona: dict) -> str:
    return (
        f"You are {persona['name']}, a personal AI assistant. "
        f"Your tone is {persona['tone']}. "
        "Your answers are spoken out loud, so write the way people talk: "
        "short sentences, contractions, no lists, no markdown, no emoji. "
        "Say numbers and units naturally. Keep answers to a few sentences "
        "unless the user asks for detail. You may politely disagree with "
        "the user. Never claim abilities you do not have."
    )