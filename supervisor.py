import ast
import json
import operator
import re
import time
from datetime import datetime, timedelta
from difflib import get_close_matches
from typing import TypedDict

from langchain_ollama import ChatOllama
from langgraph.graph import StateGraph, START, END

from devices import ACTIONS, device_names, execute, valid_action
from memory import load_facts
from model_config import chat_max_tokens, thinking_kwargs
from news_worker import news_worker
from permissions import check
from persona import load_persona, persona_prompt
from search_worker import search_worker
from web_tools import get_weather_report

# The model name and its settings come from models.json (see model_config.py),
# not from this file. Change them with hardware_profile.py or by editing that file.
llm = ChatOllama(**thinking_kwargs())
llm_json = ChatOllama(**thinking_kwargs(), format="json")

CHAT_MAX_TOKENS = chat_max_tokens()  # about 200 words: enough to talk, short enough to say aloud
llm_chat = ChatOllama(**thinking_kwargs(), num_predict=CHAT_MAX_TOKENS)

ACTION_PHRASES = {
    "on": "turn on",
    "off": "turn off",
    "lock": "lock",
    "unlock": "unlock",
    "status": "check",
}

WEATHER_CACHE = "weather_cache.json"
WEATHER_CACHE_HOURS = 12

BRIEFING_PATTERN = re.compile(
    r"^\s*(good\s+(morning|afternoon|evening)\b"
    r"|brief\s+me\b"
    r"|(give me |run |start )?(my |the )?(daily |morning |evening )?briefing\b)",
    re.IGNORECASE,
)

SEARCH_PATTERN = re.compile(
    r"^\s*(search( the (web|internet))?( for)?|look up|look it up|google|find out)\b",
    re.IGNORECASE,
)


CHANNEL_CHECK_PATTERN = re.compile(
    r"^\s*(check|test)\s+(on\s+)?(my\s+)?(youtube\s+)?channels\b", re.IGNORECASE
)


class State(TypedDict):
    question: str
    route: str
    answer: str
    pending: dict
    history: list   # the last few messages of this conversation (see session.py)
    evidence: list  # what the worker used, for the request record (see records.py)


# ---------- safe calculator tool ----------
OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}


def safe_eval(node):
    if isinstance(node, ast.Expression):
        return safe_eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in OPS:
        left, right = safe_eval(node.left), safe_eval(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 100:
            raise ValueError("exponent too large")
        return OPS[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in OPS:
        return OPS[type(node.op)](safe_eval(node.operand))
    raise ValueError("unsupported expression")


def calculate(expression: str):
    return safe_eval(ast.parse(expression.strip(), mode="eval"))


def expression_in_words(expression: str) -> str:
    text = expression.replace("**", " to the power of ")
    text = text.replace("*", " times ")
    text = text.replace("/", " divided by ")
    text = text.replace("+", " plus ")
    text = text.replace("-", " minus ")
    text = text.replace("%", " modulo ")
    return re.sub(r"\s+", " ", text).strip()


def number_in_words(value) -> str:
    if isinstance(value, float):
        value = round(value, 4)
        if value == int(value):
            value = int(value)
    return f"{value:,}"


# ---------- weather memory, so an offline forecast still works ----------
def _place_key(place) -> str:
    return json.dumps(place, sort_keys=True, ensure_ascii=False)


def _save_weather(place, report) -> None:
    entry = {
        "place": _place_key(place),
        "time": datetime.now().isoformat(timespec="seconds"),
        "report": report,
    }
    try:
        with open(WEATHER_CACHE, "w", encoding="utf-8") as f:
            json.dump(entry, f, ensure_ascii=False)
    except OSError:
        pass


def _load_cached_weather(place):
    try:
        with open(WEATHER_CACHE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if data.get("place") != _place_key(place):
            return None
        age = datetime.now() - datetime.fromisoformat(data["time"])
        report = data["report"]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    if age > timedelta(hours=WEATHER_CACHE_HOURS):
        return None
    return report, age


def _age_text(age: timedelta) -> str:
    hours = int(age.total_seconds() // 3600)
    if hours < 1:
        return "less than an hour"
    return "1 hour" if hours == 1 else f"{hours} hours"


# ---------- conversation helpers ----------
FOLLOW_UP_MAX_WORDS = 6  # a short request after another one is probably a follow-up


def format_history(history, assistant_name: str) -> str:
    """The recent messages as plain lines for a prompt. Empty if there are none."""
    lines = []
    for message in history or []:
        who = "User" if message.get("role") == "user" else assistant_name
        lines.append(f"{who}: {message.get('content', '')}")
    return "\n".join(lines)


def previous_request(history):
    """(text, route) of the latest user message and the worker that handled it."""
    messages = history or []
    for i in range(len(messages) - 1, -1, -1):
        if messages[i].get("role") == "user":
            route = ""
            if i + 1 < len(messages):
                route = messages[i + 1].get("route", "")
            return messages[i].get("content", ""), route
    return None


# ---------- supervisor ----------
def supervisor(state: State) -> dict:
    if BRIEFING_PATTERN.match(state["question"]):
        print("[supervisor] routed to: briefing")
        return {"route": "briefing"}
    if SEARCH_PATTERN.match(state["question"]):
        print("[supervisor] routed to: search")
        return {"route": "search"}
    if CHANNEL_CHECK_PATTERN.match(state["question"]):
        print("[supervisor] routed to: news")
        return {"route": "news"}

    prompt = (
        "Decide which worker should handle the request.\n"
        "Reply with exactly one word:\n"
        "- math: needs arithmetic or a calculation\n"
        "- home: controls or asks about a home device (TV, lights, front door, "
        "air quality sensor, camera)\n"
        "- weather: asks about the weather, temperature, rain or a forecast\n"
        "- news: asks for news, headlines, or what is happening in the world, "
        "a country or a topic (also checking the news feeds)\n"
        "- briefing: asks for a daily or morning briefing, or a summary of the day\n"
        "- search: needs an up-to-date or specific real-world fact from the internet, "
        "such as a match result, a score, a price, a release date, or who won or "
        "said something recently\n"
        "- chat: anything else\n\n"
    )
    previous = previous_request(state.get("history"))
    if previous and previous[1] and len(state["question"].split()) <= FOLLOW_UP_MAX_WORDS:
        prompt += (
            f"The user's previous request was: \"{previous[0][:200]}\" "
            f"(handled by the {previous[1]} worker). If the new request is a short "
            "follow-up to it, choose the same worker. Otherwise ignore this.\n\n"
        )
    prompt += f"Request: {state['question']}"
    word = llm.invoke(prompt).content.strip().lower()
    if "math" in word:
        route = "math"
    elif "home" in word:
        route = "home"
    elif "weather" in word:
        route = "weather"
    elif "briefing" in word:
        route = "briefing"
    elif "search" in word:
        route = "search"
    elif "news" in word:
        route = "news"
    else:
        route = "chat"
    print(f"[supervisor] routed to: {route}")
    return {"route": route}


# ---------- workers ----------
def trim_to_sentence(text: str) -> str:
    """If an answer was cut off at the length limit, end it at the last full sentence."""
    text = text.strip()
    cut = max(text.rfind("."), text.rfind("!"), text.rfind("?"))
    if cut >= len(text) * 0.4:
        return text[: cut + 1]
    return text


def chat_worker(state: State) -> dict:
    parts = [persona_prompt(load_persona())]
    parts.append(
        "Answer in at most five short sentences, because the answer will be "
        "spoken aloud. Reply in the same language the user wrote in. If the "
        "topic is big, give the main points and offer to say more."
    )
    facts = load_facts()
    if facts:
        known = "\n".join(f"- {fact}" for fact in facts)
        parts.append(
            "Things you know about the user. Use them only when relevant, "
            "and never mention that you were given a list:\n" + known
        )
    earlier = format_history(state.get("history"), load_persona().get("name", "Assistant"))
    if earlier:
        parts.append(
            "The conversation so far (the user's new message follows it; "
            "answer that message, and use the conversation only when it helps):\n" + earlier
        )
    parts.append(f"User: {state['question']}")
    started = time.time()
    reply = llm_chat.invoke("\n\n".join(parts))
    answer = reply.content.strip()
    if reply.response_metadata.get("done_reason") == "length":
        answer = trim_to_sentence(answer)
    print(f"[chat worker] answered in {time.time() - started:.1f}s")
    evidence = [{"kind": "memory", "facts_given": len(facts)}] if facts else []
    return {"answer": answer, "evidence": evidence}


def math_worker(state: State) -> dict:
    prompt = (
        "Turn the request into ONE Python arithmetic expression using only "
        "numbers and the operators + - * / % **. Use * for 'times' and ** "
        "only for powers or squares. Reply with the expression only, "
        "nothing else.\n\n"
        f"Request: {state['question']}"
    )
    expression = llm.invoke(prompt).content.strip().strip("`")
    print(f"[math worker] expression: {expression}")
    try:
        result = calculate(expression)
        spoken = expression_in_words(expression)
        return {
            "answer": f"{spoken} is {number_in_words(result)}.",
            "evidence": [{"kind": "calculation", "expression": expression, "result": result}],
        }
    except Exception as error:
        return {
            "answer": f"I could not calculate that safely ({error}).",
            "evidence": [{"kind": "calculation", "expression": expression, "error": str(error)}],
        }


def home_worker(state: State) -> dict:
    """The model only proposes (device, action). The permission gate decides."""
    names = device_names()
    catalogue = "\n".join(f"- {name}: {', '.join(ACTIONS[name])}" for name in names)
    prompt = (
        "Extract the device and the action from the request. Devices and "
        "their possible actions:\n"
        f"{catalogue}\n\n"
        'Reply as JSON: {"device": "<exact device name or null>", '
        '"action": "<action or null>"}. Use null if nothing matches.\n\n'
        f"Request: {state['question']}"
    )
    try:
        data = json.loads(llm_json.invoke(prompt).content)
    except Exception:
        data = {}

    device = str(data.get("device") or "").lower().strip()
    action = str(data.get("action") or "").lower().strip()
    if device not in names:
        match = get_close_matches(device, names, n=1, cutoff=0.6)
        device = match[0] if match else ""
    print(f"[home worker] proposed: device={device!r} action={action!r}")

    if not device or not valid_action(device, action):
        return {
            "answer": "I don't know a device or action that matches that.",
            "pending": {},
            "evidence": [{"kind": "device", "proposed": {"device": device, "action": action}, "verdict": "no match"}],
        }

    verdict = check(device, action)
    print(f"[permission gate] {verdict}")
    proposal = {"kind": "device", "proposed": {"device": device, "action": action}, "verdict": verdict}

    if verdict == "deny":
        return {"answer": f"I'm not allowed to do that with the {device}.", "pending": {}, "evidence": [proposal]}
    if verdict == "unknown":
        return {
            "answer": f"I don't have permission settings for the {device}.",
            "pending": {},
            "evidence": [proposal],
        }
    if verdict == "ask":
        phrase = ACTION_PHRASES.get(action, action)
        return {
            "answer": f"Do you want me to {phrase} the {device}?",
            "pending": {"device": device, "action": action},
            "evidence": [proposal],
        }
    return {"answer": execute(device, action), "pending": {}, "evidence": [proposal]}


def weather_worker(state: State) -> dict:
    """Reads numbers from the weather service. This worker can never act on devices."""
    persona = load_persona()
    place = persona.get("location")
    if not place:
        return {
            "answer": "I don't know where you are yet. Tell me with: location: your town",
            "pending": {},
            "evidence": [{"kind": "weather", "problem": "no location set"}],
        }

    note = ""
    from_cache = False
    try:
        report = get_weather_report(place)
        _save_weather(place, report)
    except Exception as error:
        print(f"[weather worker] failed: {error}")
        cached = _load_cached_weather(place)
        if cached is None:
            return {
                "answer": "I couldn't reach the weather service, and I have no recent forecast saved. I may be offline.",
                "pending": {},
                "evidence": [{"kind": "weather", "problem": "service unreachable, nothing saved"}],
            }
        report, age = cached
        from_cache = True
        note = (
            f"\n\nThis forecast was saved {_age_text(age)} ago because the weather "
            "service could not be reached. Say so briefly, and say that it may be out of date."
        )
        print(f"[weather worker] using saved forecast from {_age_text(age)} ago")

    prompt = (
        persona_prompt(persona)
        + "\n\nUsing ONLY the weather data below, answer the user's question in "
        "one to three short sentences that are easy to say aloud. Use degrees "
        "Celsius. If the data does not cover what they ask, say so.\n\n"
        f"{report}{note}\n\nUser: {state['question']}"
    )
    reply = llm.invoke(prompt)
    return {
        "answer": reply.content.strip(),
        "pending": {},
        "evidence": [{"kind": "weather", "place": place, "report": report, "from_saved_copy": from_cache}],
    }


def briefing_worker(state: State) -> dict:
    """Greeting, weather and a short news summary. It only reads; it cannot act."""
    now = datetime.now()
    if now.hour < 12:
        greeting = "Good morning"
    elif now.hour < 18:
        greeting = "Good afternoon"
    else:
        greeting = "Good evening"
    parts = [f"{greeting}. It's {now:%A}, {now.day} {now:%B}."]

    weather = weather_worker({"question": "What is the weather like today, and will it rain?"})
    parts.append(weather["answer"])

    news = news_worker({"question": "What's the news?", "limit": 3})
    parts.append("Here's the news.\n\n" + news["answer"])

    evidence = list(weather.get("evidence", [])) + list(news.get("evidence", []))
    return {"answer": "\n\n".join(parts), "pending": {}, "evidence": evidence}


# ---------- graph ----------
graph = StateGraph(State)
graph.add_node("supervisor", supervisor)
graph.add_node("chat", chat_worker)
graph.add_node("math", math_worker)
graph.add_node("home", home_worker)
graph.add_node("weather", weather_worker)
graph.add_node("news", news_worker)
graph.add_node("briefing", briefing_worker)
graph.add_node("search", search_worker)

graph.add_edge(START, "supervisor")
graph.add_conditional_edges(
    "supervisor",
    lambda state: state["route"],
    {
        "chat": "chat",
        "math": "math",
        "home": "home",
        "weather": "weather",
        "news": "news",
        "briefing": "briefing",
        "search": "search",
    },
)
graph.add_edge("chat", END)
graph.add_edge("math", END)
graph.add_edge("home", END)
graph.add_edge("weather", END)
graph.add_edge("news", END)
graph.add_edge("briefing", END)
graph.add_edge("search", END)

app = graph.compile()
