"""Small helpers for model output."""

import re


def trim_to_sentence(text: str) -> str:
    """If an answer was cut off at the length limit, end it at the last full sentence."""
    text = text.strip()
    cut = max(text.rfind("."), text.rfind("!"), text.rfind("?"))
    if cut >= len(text) * 0.4:
        return text[: cut + 1]
    return text


def strip_thinking(text: str) -> str:
    """Remove <think>...</think> blocks that some models write before their answer."""
    return re.sub(r"<think>.*?</think>", "", text or "", flags=re.DOTALL | re.IGNORECASE).strip()
