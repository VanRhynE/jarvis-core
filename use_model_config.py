"""One-time fix: make the workers read their model from model_config
instead of having "qwen3:8b" written into the code.

Run once from the jarvis-core folder:  python use_model_config.py
Safe to run again. Each changed file is backed up as <name>.bak first.
"""
import re
from pathlib import Path

FILES = ["news_worker.py", "search_worker.py", "youtube_import.py"]
IMPORT_LINE = "from model_config import thinking_kwargs"
ANCHOR = "from langchain_ollama import ChatOllama"

# ChatOllama(model="...", reasoning=False, temperature=0 [, format="json"])
PATTERN = re.compile(
    r'ChatOllama\(\s*model="[^"]+",\s*reasoning=False,\s*temperature=0(,\s*format="json")?\s*\)'
)


def replace(match):
    return 'ChatOllama(**thinking_kwargs()' + (', format="json"' if match.group(1) else "") + ")"


for name in FILES:
    path = Path(__file__).resolve().parent / name
    if not path.exists():
        print(f"{name}: not found, skipped")
        continue
    text = path.read_text(encoding="utf-8")
    new, count = PATTERN.subn(replace, text)
    if count == 0:
        print(f"{name}: nothing to change (already done?)")
        continue
    if IMPORT_LINE not in new:
        if ANCHOR not in new:
            print(f"{name}: PROBLEM: could not find '{ANCHOR}'. Not changed.")
            continue
        new = new.replace(ANCHOR, ANCHOR + "\n" + IMPORT_LINE, 1)
    path.with_suffix(path.suffix + ".bak").write_text(text, encoding="utf-8")
    path.write_text(new, encoding="utf-8")
    print(f"{name}: changed {count} line(s), backup saved as {name}.bak")
