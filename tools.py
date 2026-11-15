"""The tools the agent may call.

Each tool is either 'read' (looks something up) or 'act' (changes something).
Rules enforced here in code, not left to the model:

  - A tool only runs with arguments that fit its description (checked first).
  - Tools that return text from outside (web, news) are marked untrusted. Once one
    has been used in a request, the agent loop stops offering 'act' tools (see agent.py).
  - Devices go through the permission gate: allow, ask (the user must say yes), deny.
"""

from dataclasses import dataclass, field
from typing import Callable

import computer
import weather_tools
from calc import calculate, number_in_words
from channel_tools import channel_headlines
from devices import ACTIONS, device_names, execute, valid_action
from interests import load_interests, top_topics
from news_tools import collect_headlines, has_feed, match_topic_to_vocabulary
from news_worker import pick_items, split_junk
from permissions import check
from persona import load_persona
from search_tools import web_search
from web_tools import find_place

ACTION_PHRASES = {
    "on": "turn on",
    "off": "turn off",
    "lock": "lock",
    "unlock": "unlock",
    "status": "check",
}
MAX_ARG_CHARS = 300
BODY_CHARS = 300


@dataclass
class ToolResult:
    text: str
    ok: bool = True
    evidence: dict = field(default_factory=dict)
    pending: dict = field(default_factory=dict)  # an action that waits for the user's yes


@dataclass
class Context:
    """What one request has seen so far."""

    sources: dict = field(default_factory=dict)  # result number -> {source, url, title}

    def add_source(self, source, url, title) -> int:
        number = len(self.sources) + 1
        self.sources[number] = {"source": source, "url": url, "title": title}
        return number


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict
    run: Callable
    kind: str = "read"       # 'read' or 'act'
    untrusted: bool = False  # returns text from outside, which must never be obeyed

    def schema(self) -> dict:
        return {
            "type": "function",
            "function": {"name": self.name, "description": self.description, "parameters": self.parameters},
        }


def check_args(tool: Tool, args):
    """(clean arguments, None) or (None, a message the model can act on)."""
    if not isinstance(args, dict):
        return None, "The arguments must be an object."
    props = tool.parameters.get("properties", {})
    required = tool.parameters.get("required", [])
    clean = {}
    for key, spec in props.items():
        value = args.get(key)
        if value is None or (isinstance(value, str) and not value.strip()):
            if key in required:
                return None, f"Missing required argument '{key}'."
            continue
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            value = str(value)
        if not isinstance(value, str):
            return None, f"Argument '{key}' must be text."
        value = value.strip()[:MAX_ARG_CHARS]
        if "enum" in spec and value not in spec["enum"]:
            matches = [option for option in spec["enum"] if option.lower() == value.lower()]
            if not matches:
                return None, f"Argument '{key}' must be one of: {', '.join(spec['enum'])}."
            value = matches[0]
        clean[key] = value
    return clean, None


# ---------- the tools ----------
def run_weather(args: dict, ctx: Context) -> ToolResult:
    wanted = args.get("place", "")
    if wanted:
        try:
            place = find_place(wanted)
        except Exception as error:  # noqa: BLE001
            return ToolResult(f"I could not look up '{wanted}' ({error}). The user may be offline.", ok=False)
        if place is None:
            return ToolResult(f"No place called '{wanted}' was found.", ok=False)
    else:
        place = load_persona().get("location")
        if not place:
            return ToolResult(
                "The user has not set a home location. Tell them to say: location: their town",
                ok=False,
            )
    outcome = weather_tools.weather_for(place)
    if not outcome["ok"]:
        return ToolResult(f"Weather is unavailable: {outcome['problem']}", ok=False, evidence={"place": place})
    text = outcome["report"]
    if outcome["from_saved_copy"]:
        text += f"\n(This forecast was saved {outcome['age']} ago because the weather service could not be reached. Say so.)"
    return ToolResult(text, evidence={"place": place, "from_saved_copy": outcome["from_saved_copy"]})


def run_search(args: dict, ctx: Context) -> ToolResult:
    query, kind = args["query"], args.get("kind", "news")
    try:
        results = web_search(query, kind, "")
    except ImportError:
        return ToolResult("The web search add-on is not installed. The user can fix it by running: pip install ddgs", ok=False)
    except Exception as error:  # noqa: BLE001
        return ToolResult(f"The search failed ({error}). The user may be offline.", ok=False)
    if not results:
        return ToolResult("The search found nothing useful. You could try different keywords.", ok=False)
    lines, listed = [], []
    for item in results:
        number = ctx.add_source(item.get("source"), item.get("url"), item.get("title"))
        when = f"{item['date']} " if item.get("date") else ""
        body = (item.get("body") or "")[:BODY_CHARS]
        lines.append(f"[{number}] {when}{item.get('source')}: {item.get('title')} - {body}")
        listed.append({"n": number, "source": item.get("source"), "url": item.get("url"), "title": item.get("title"), "date": item.get("date")})
    return ToolResult("\n".join(lines), evidence={"query": query, "kind": kind, "results": listed})


def run_news(args: dict, ctx: Context) -> ToolResult:
    wanted = args.get("topic", "")
    blocked = load_interests()["blocked"]
    if wanted:
        topic = match_topic_to_vocabulary(wanted)
        if topic is None:
            return ToolResult(
                f"No news feed covers '{wanted}'. Use search_web with kind 'news' for that instead.",
                ok=False,
            )
        topics = channel_topics = [topic]
    else:
        topics = [name for name, _ in top_topics(12) if has_feed(name)][:4]
        channel_topics = [name for name, _ in top_topics(6)]
    notes = []
    try:
        headlines, feed_notes = collect_headlines(topics, blocked)
        notes += list(feed_notes)
    except Exception as error:  # noqa: BLE001
        headlines = []
        notes.append(f"the news outlets could not be reached ({error})")
    try:
        videos, channel_notes = channel_headlines(channel_topics, blocked)
        notes += list(channel_notes)
    except Exception:  # noqa: BLE001
        videos = []
    headlines, ignored_a = split_junk(headlines)
    videos, ignored_b = split_junk(videos)
    outlets, picked = pick_items(headlines, videos, 6)
    if not outlets and not picked:
        return ToolResult("No recent headlines were found. The user may be offline, or the feeds are down.", ok=False,
                          evidence={"topics": topics, "notes": notes})
    lines = []
    for item in outlets:
        summary = f" - {item['summary']}" if item.get("summary") else ""
        number = ctx.add_source(item.get("source"), item.get("url"), item.get("title"))
        lines.append(f"[{number}] {item['source']}: {item['title']}{summary}")
    for item in picked:
        number = ctx.add_source(item.get("source"), item.get("url"), item.get("title"))
        lines.append(f"[{number}] {item['source']} (YouTube video): {item['title']}")
    lines += [f"Note: {note}" for note in notes]
    evidence = {
        "topics": topics,
        "outlets": [{"source": i.get("source"), "title": i.get("title"), "published": i.get("published")} for i in outlets],
        "videos": [{"source": i.get("source"), "title": i.get("title")} for i in picked],
        "notes": notes,
        "ignored_junk": ignored_a + ignored_b,
    }
    return ToolResult("\n".join(lines), evidence=evidence)


def run_calculate(args: dict, ctx: Context) -> ToolResult:
    expression = args["expression"]
    try:
        value = calculate(expression)
    except Exception as error:  # noqa: BLE001
        return ToolResult(f"I could not calculate that safely ({error}). Use only numbers and + - * / % **.", ok=False)
    return ToolResult(f"{expression} = {number_in_words(value)}", evidence={"expression": expression, "result": value})


def run_device(args: dict, ctx: Context) -> ToolResult:
    device, action = args["device"], args["action"]
    if not valid_action(device, action):
        return ToolResult(f"The {device} cannot '{action}'. It can: {', '.join(ACTIONS.get(device, []))}.", ok=False)
    verdict = check(device, action)
    evidence = {"device": device, "action": action, "verdict": verdict}
    if verdict == "deny":
        return ToolResult(f"Refused: the user's permission settings do not allow this with the {device}.", ok=False, evidence=evidence)
    if verdict == "unknown":
        return ToolResult(f"Refused: there are no permission settings for the {device}.", ok=False, evidence=evidence)
    if verdict == "ask":
        return ToolResult("The user has been asked to approve this. Say nothing more about it.", evidence=evidence,
                          pending={"device": device, "action": action})
    return ToolResult(execute(device, action), evidence=evidence)


def run_computer(args: dict, ctx: Context) -> ToolResult:
    out = computer.run_tool(args)
    return ToolResult(out["text"], ok=out["ok"], evidence=out["evidence"], pending=out["pending"])


def build_tools() -> dict:
    """The tools for one request. Built each time so the device list is always current."""
    names = device_names()
    every_action = sorted({a for n in names for a in ACTIONS.get(n, [])})
    catalogue = "; ".join(f"{n}: {', '.join(ACTIONS.get(n, []))}" for n in names) or "none"
    tools = [
        Tool(
            "get_weather",
            "Get the current weather and the forecast. Use for any question about weather, temperature, rain, "
            "wind or what to wear. Leave place empty for the user's home town.",
            {"type": "object", "properties": {"place": {"type": "string", "description": "A town or city, only if the user named one"}}, "required": []},
            run_weather,
        ),
        Tool(
            "search_web",
            "Search the internet. Use for current or specific facts: match results and scores, prices, release "
            "dates, recent events, or anything you are not sure of. Returns numbered results.",
            {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "3 to 8 keywords; keep names, places and events exactly as written"},
                    "kind": {"type": "string", "enum": ["news", "web"], "description": "'news' for recent events and results, 'web' for prices, specs and how-to"},
                },
                "required": ["query"],
            },
            run_search,
            untrusted=True,
        ),
        Tool(
            "get_news",
            "Get current headlines from the user's news sources. Use for 'what is the news' or news about a broad "
            "topic such as world news, security, space, gaming, esports or South African news. For a specific "
            "story or a niche topic use search_web instead.",
            {"type": "object", "properties": {"topic": {"type": "string", "description": "A broad topic, only if the user asked for one"}}, "required": []},
            run_news,
            untrusted=True,
        ),
        Tool(
            "calculate",
            "Calculate arithmetic exactly. Use for any sum, percentage, conversion or other number work. Pass one "
            "expression using only numbers and + - * / % ** and brackets.",
            {"type": "object", "properties": {"expression": {"type": "string", "description": "For example: 15 / 100 * 849.99"}}, "required": ["expression"]},
            run_calculate,
        ),
    ]
    if names:
        tools.append(
            Tool(
                "control_device",
                f"Ask to control a home device. The user's permission settings decide whether it happens, is refused, "
                f"or needs their approval first. Devices and actions: {catalogue}.",
                {
                    "type": "object",
                    "properties": {
                        "device": {"type": "string", "enum": names},
                        "action": {"type": "string", "enum": every_action},
                    },
                    "required": ["device", "action"],
                },
                run_device,
                kind="act",
            )
        )
    tools.append(
        Tool(
            "computer",
            computer.tool_description(),
            computer.tool_parameters(),
            run_computer,
            kind="act",
        )
    )
    return {tool.name: tool for tool in tools}
