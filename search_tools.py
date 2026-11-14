import re
from urllib.parse import urlparse

MAX_RESULTS = 6
BODY_CHARS = 240
TIMEOUT = 10
REGION = "us-en"  # must look like 'us-en': some engines use the part after the dash as a language code


def _domain(url: str) -> str:
    host = (urlparse(url or "").hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def _clean_source(source: str, url: str) -> str:
    """'Space · via Yahoo Tech' becomes 'Space'; an empty source becomes the site's domain."""
    name = re.split(r"\s+·\s+", (source or "").strip())[0].strip()
    return name or _domain(url)


def web_search(query: str, prefer: str = "news") -> list:
    """Search the web. Returns results as dicts: title, body, url, source, date.

    prefer="news" (recent events) mixes the top news results with the top normal
    web results, because news search alone can return unrelated stories;
    prefer="web" uses the normal web only (for prices, facts and how-tos), because
    news results are the wrong kind of answer for those.

    Raises ImportError if the ddgs package is missing, and RuntimeError when
    every search failed (usually because the computer is offline).
    """
    from ddgs import DDGS

    results = []
    seen = set()
    client = DDGS(timeout=TIMEOUT)
    attempts = []
    failures = []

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
            "source": _clean_source(source, url),
            "date": str(date or "")[:10],
        })

    def run_news():
        attempts.append("news")
        try:
            for item in client.news(query, region=REGION, safesearch="moderate",
                                    timelimit="w", max_results=MAX_RESULTS):
                add(item.get("url"), item.get("title"), item.get("body"),
                    item.get("date", ""), item.get("source", ""))
        except Exception as error:
            failures.append("news")
            print(f"[search] news search failed: {str(error)[:80]}")

    def run_web():
        attempts.append("web")
        try:
            for item in client.text(query, region=REGION, safesearch="moderate",
                                    max_results=MAX_RESULTS):
                add(item.get("href"), item.get("title"), item.get("body"))
        except Exception as error:
            failures.append("web")
            print(f"[search] web search failed: {str(error)[:80]}")

    if prefer == "web":
        run_web()
    else:
        run_news()
        news_count = len(results)
        run_web()
        news_part, web_part = results[:news_count], results[news_count:]
        results = news_part[:3] + web_part[:3] + news_part[3:] + web_part[3:]

    if not results and failures and len(failures) == len(attempts):
        raise RuntimeError("all searches failed")
    return results[:MAX_RESULTS]