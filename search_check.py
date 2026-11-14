"""Tries every search engine one by one, so we can see which ones work on this computer.

Run it from the Terminal (not inside Jarvis):
    python search_check.py
    python search_check.py "your own query here"
"""
import sys
import time

from ddgs import DDGS
from ddgs.engines import ENGINES

query = " ".join(sys.argv[1:]).strip() or "League of Legends Worlds 2026 final"
print(f"Query: {query}\n")

for category in ("text", "news"):
    for backend in sorted(ENGINES.get(category, {})):
        started = time.time()
        try:
            search = getattr(DDGS(timeout=10), category)
            results = search(query, region="us-en", backend=backend, max_results=5)
            title = (results[0].get("title") or "")[:50] if results else ""
            print(f"{category:5} {backend:12} OK    {len(results)} results  "
                  f"{time.time() - started:.1f}s  {title}")
        except Exception as error:
            print(f"{category:5} {backend:12} FAIL  {time.time() - started:.1f}s  {str(error)[:60]}")