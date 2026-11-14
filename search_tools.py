import re
from urllib.parse import urlparse

MAX_RESULTS = 6
BODY_CHARS = 240
TIMEOUT = 10
TRIES = 3  # the first try uses the engines below, later tries let the package pick at random
PREFERRED = {  # engines that answered in `python search_check.py` on this computer
    "news": "bing,duckduckgo",
    "web": "yahoo,wikipedia",
}
REGION = "us-en"  # must look like 'us-en': some engines use the part after the dash as a language code


def _domain(url: str) -> str:
    host = (urlparse(url or "").hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def _clean_source(source: str, url: str) -> str:
    """'Space · via Yahoo Tech' becomes 'Space'; an empty source becomes the site's domain."""
    name = re.split(r"\s+·\s+", (source or "").strip())[0].strip()
    return name or _domain(url)


def web_search(query: str, prefer: str = "news", alt_query: str = "") -> list:
    """Search the web. Returns results as dicts: title, body, url, source, date.

    prefer="news" (recent events) mixes the top news results with the top normal
    web results, because news search alone can return unrelated stories;
    prefer="web" uses the normal web only (for prices, facts and how-tos), because
    news results are the wrong kind of answer for those.

    alt_query is a shorter version of the query. It is tried for any kind of
    search that found nothing, because long queries sometimes return no results.

    Raises ImportError if the ddgs package is missing, and RuntimeError when
    every search failed (usually because the computer is offline).
    """
    from ddgs import DDGS

    found = {"news": [], "web": []}
    seen = set()
    client = DDGS(timeout=TIMEOUT)
    attempts = []
    failures = []

    def add(kind, url, title, body, date="", source=""):
        url = (url or "").strip()
        title = (title or "").strip()
        if not url or not title or url in seen:
            return
        seen.add(url)
        found[kind].append({
            "title": title[:200],
            "body": (body or "").strip()[:BODY_CHARS],
            "url": url,
            "source": _clean_source(source, url),
            "date": str(date or "")[:10],
        })

    def note_failure(error, kind) -> bool:
        """Returns True for a real failure. "No results found" is an empty answer, not a broken connection."""
        if "no results found" in str(error).lower():
            print(f"[search] {kind} search found nothing, trying again")
            return False
        failures.append(kind)
        print(f"[search] {kind} search failed: {str(error)[:80]}")
        return True

    def run_news(q):
        attempts.append("news")
        for attempt in range(TRIES):
            backend = PREFERRED["news"] if attempt == 0 else "auto"
            try:
                items = client.news(q, region=REGION, safesearch="moderate",
                                    timelimit="w", max_results=MAX_RESULTS,
                                    backend=backend)
            except Exception as error:
                if note_failure(error, "news"):
                    return  # a real error such as being offline: do not repeat
                continue
            for item in items:
                add("news", item.get("url"), item.get("title"), item.get("body"),
                    item.get("date", ""), item.get("source", ""))
            return

    def run_web(q):
        attempts.append("web")
        for attempt in range(TRIES):
            backend = PREFERRED["web"] if attempt == 0 else "auto"
            try:
                items = client.text(q, region=REGION, safesearch="moderate",
                                    max_results=MAX_RESULTS, backend=backend)
            except Exception as error:
                if note_failure(error, "web"):
                    return
                continue
            for item in items:
                add("web", item.get("href"), item.get("title"), item.get("body"))
            return

    alt = (alt_query or "").strip()
    if alt.lower() == query.strip().lower():
        alt = ""

    if prefer != "web":
        run_news(query)
        if alt and not found["news"]:
            run_news(alt)
    run_web(query)
    if alt and not found["web"]:
        run_web(alt)

    if prefer == "web":
        results = found["web"]
    else:
        news, web = found["news"], found["web"]
        results = news[:3] + web[:3] + news[3:] + web[3:]

    if not results and failures and len(failures) == len(attempts):
        raise RuntimeError("all searches failed")
    return results[:MAX_RESULTS]