from urllib.parse import urlparse

MAX_RESULTS = 6
BODY_CHARS = 240
TIMEOUT = 10


def _domain(url: str) -> str:
    host = (urlparse(url or "").hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def web_search(query: str) -> list:
    """Search the web. Returns results as dicts: title, body, url, source, date.

    Raises ImportError if the ddgs package is missing, and RuntimeError when
    every search failed (usually because the computer is offline).
    """
    from ddgs import DDGS

    results = []
    seen = set()

    def add(url, title, body, date="", source=""):
        url = (url or "").strip()
        title = (title or "").strip()
        if not url or not title or url in seen:
            return
        seen.add(url)
        results.append({
            "title": title[:200],
            "body": (body or "").strip()[:BODY_CHARS],
            "url": url,
            "source": (source or "").strip() or _domain(url),
            "date": str(date or "")[:10],
        })

    client = DDGS(timeout=TIMEOUT)
    failures = 0

    try:
        for item in client.news(query, region="wt-wt", safesearch="moderate",
                                timelimit="w", max_results=MAX_RESULTS):
            add(item.get("url"), item.get("title"), item.get("body"),
                item.get("date", ""), item.get("source", ""))
    except Exception as error:
        failures += 1
        print(f"[search] news search failed: {str(error)[:80]}")

    if len(results) < 4:
        try:
            for item in client.text(query, region="wt-wt", safesearch="moderate",
                                    max_results=MAX_RESULTS):
                add(item.get("href"), item.get("title"), item.get("body"))
        except Exception as error:
            failures += 1
            print(f"[search] web search failed: {str(error)[:80]}")

    if not results and failures >= 2:
        raise RuntimeError("all searches failed")
    return results[:MAX_RESULTS]