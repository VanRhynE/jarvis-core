"""Golden tests: behaviour Jarvis must keep. Run with:  python test_golden.py

They need no Ollama and no microphone, use a temporary folder for every file
they write, and never touch your real memory.json, records.jsonl or models.json.
When you find a wrong answer, 'mark wrong: ...' records it; later those become
tests here so the same mistake cannot come back.
"""

import json
import os
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import requests

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import channel_tools as ct  # noqa: E402
import conversation_learning  # noqa: E402
import hardware_profile as hp  # noqa: E402
import interests  # noqa: E402
import memory  # noqa: E402
import model_config  # noqa: E402
import records  # noqa: E402
import session  # noqa: E402
import news_tools as nt  # noqa: E402
import news_worker as nw  # noqa: E402
import search_worker as sw  # noqa: E402
import startup_check  # noqa: E402
import settings  # noqa: E402
import supervisor  # noqa: E402

work = Path(tempfile.mkdtemp(prefix="jarvis_golden_"))
os.chdir(work)
settings.SETTINGS_FILE = work / "settings.json"  # never read or change the real settings
memory.MEMORY_FILE = str(work / "memory.json")
records.RECORDS_FILE = work / "records.jsonl"
model_config.MODELS_FILE = work / "models.json"
hp.PROFILE_FILE = work / "hardware.json"
hp.OVERRIDES_FILE = work / "hardware_overrides.json"
conversation_learning.RULES_FILE = work / "learning_rules.json"
nt.CACHE_FILE = str(work / "news_cache.json")

passed = failed = 0


def check(label, condition):
    global passed, failed
    if condition:
        passed += 1
        print("PASS", label)
    else:
        failed += 1
        print("FAIL", label)


class FakeLLM:
    def __init__(self, text="ok", reason="stop"):
        self.text, self.reason, self.prompts = text, reason, []

    def invoke(self, prompt):
        self.prompts.append(prompt)
        return SimpleNamespace(content=self.text, response_metadata={"done_reason": self.reason})


# ---------- calculator ----------
check("calculator: precedence", supervisor.calculate("2+3*4") == 14)
try:
    supervisor.calculate("2**200")
    refused = False
except ValueError:
    refused = True
check("calculator: huge power refused", refused)
try:
    supervisor.calculate("__import__('os').system('echo hi')")
    refused = False
except ValueError:
    refused = True
check("calculator: code is never run", refused)
check("calculator: words", supervisor.expression_in_words("12*3") == "12 times 3")
check("calculator: number format", supervisor.number_in_words(1234567) == "1,234,567")
check("calculator: float tidy", supervisor.number_in_words(2.50) == "2.5")

# ---------- routing patterns ----------
for text in ("good morning", "brief me", "give me my daily briefing"):
    check(f"briefing pattern: {text!r}", bool(supervisor.BRIEFING_PATTERN.match(text)))
check("briefing pattern: ordinary talk is not a briefing", not supervisor.BRIEFING_PATTERN.match("good grief"))
for text in ("search: who won the cup", "look up the price of gold", "google rust vs go"):
    check(f"search pattern: {text!r}", bool(supervisor.SEARCH_PATTERN.match(text)))
check("search pattern: 'research' is not a search command", not supervisor.SEARCH_PATTERN.match("research is fun"))

# ---------- answer trimming ----------
check("trim: ends at the last full sentence", supervisor.trim_to_sentence("One. Two. Thr") == "One. Two.")
tail = "Hi. This is a really long unfinished tail with no more stops"
check("trim: keeps text when the cut would lose most of it", supervisor.trim_to_sentence(tail) == tail)

# ---------- memory ----------
check("memory: starts empty", memory.load_facts() == [])
check("memory: add", memory.add_fact("I like tea") is True)
check("memory: duplicate ignored", memory.add_fact("  i LIKE   tea ") is False)
check("memory: forget by number", memory.forget_fact(1) == "I like tea" and memory.load_facts() == [])
check("memory: bad number", memory.forget_fact(5) is None)
check("memory: 'remember:'", "I will remember" in memory.handle_command("remember: my dog is Rex"))
check("memory: 'remember that'", "I will remember" in memory.handle_command("Remember that I live in Parys"))
check("memory: already known", "already remember" in memory.handle_command("remember: my dog is Rex"))
listing = memory.handle_command("what do you remember about me?")
check("memory: listing numbered", "1. my dog is Rex" in listing and "2. I live in Parys" in listing)
check("memory: 'forget 1' via command", memory.handle_command("forget 1").startswith("Forgotten"))
check("memory: forget needs a number", "forget 2" in memory.handle_command("forget the meeting"))
check("memory: ordinary talk is not a memory command", memory.handle_command("tell me a joke") is None)
check("memory: 'do you remember' is a question, not a command", memory.handle_command("do you remember my dog?") is None)
Path(memory.MEMORY_FILE).write_text("{ damaged", encoding="utf-8")
check("memory: damaged file gives an empty list", memory.load_facts() == [])
check("memory: damaged file kept", Path(memory.MEMORY_FILE + ".broken").exists())
memory.add_fact("fresh start")
check("memory: works again after damage", memory.load_facts() == ["fresh start"])
Path(memory.MEMORY_FILE).write_text(json.dumps(["ok", 5, None, "  "]), encoding="utf-8")
check("memory: odd entries ignored", memory.load_facts() == ["ok"])

# ---------- request record ----------
with records.capture() as lines:
    print("[news worker] topics: ['space']")
    print("partial", end="")
    print(" line")
check("records: worker output is kept", lines == ["[news worker] topics: ['space']", "partial line"])
rec = records.new_record("what is 2+2", "math", "2 plus 2 is 4.", 0.4, "qwen3:8b", evidence=[{"kind": "calculation", "result": 4}], log=lines)
check("records: saved", records.save(rec) is True)
check("records: read back", records.last_request()["id"] == rec["id"])
records.save(records.new_record("name: Jarvis", "settings", "Okay.", 0))
check("records: settings changes are not the 'last request'", records.last_request()["id"] == rec["id"])
check("records: label saved", records.add_label(rec["id"], "wrong", "should say four"))
check("records: label found", records.labels_for(rec["id"])[0]["note"] == "should say four")
with open(records.RECORDS_FILE, "a", encoding="utf-8") as f:
    f.write("{ not json\n")
check("records: damaged line skipped", records.last_request()["id"] == rec["id"])
text = records.describe(rec)
check("records: description shows question, evidence and marks", "what is 2+2" in text and "calculation" in text and "should say four" in text)
saved_path = records.RECORDS_FILE
records.RECORDS_FILE = work  # a folder cannot be written as a file
check("records: write failure does not crash", records.save(rec) is False)
records.RECORDS_FILE = saved_path

# ---------- conversation and session commands ----------
conv = session.Conversation()
for i in range(6):
    conv.add(f"q{i}", f"a{i}", "chat")
check("conversation: keeps the last four exchanges", len(conv.recent()) == 8 and conv.recent()[0]["content"] == "q2")
real_records = records.RECORDS_FILE
records.RECORDS_FILE = work / "empty.jsonl"
check("session: nothing to mark before any request", "nothing to mark" in session.handle_command("mark good", session.Conversation()).lower())
check("session: no details before any request", "no request to show" in session.handle_command("details", session.Conversation()))
records.RECORDS_FILE = real_records
conv.last_id = rec["id"]
check("session: mark wrong with note", "marked that answer as wrong" in session.handle_command("mark wrong: it should say four", conv))
check("session: mark good", "marked that answer as good" in session.handle_command("mark good", conv))
check("session: details", "You asked: what is 2+2" in session.handle_command("details", conv))
check("session: new conversation clears", "starting fresh" in session.handle_command("new conversation", conv) and conv.recent() == [])
check("session: ordinary talk is not a session command", session.handle_command("tell me a joke", conv) is None)

# ---------- conversation reaches the workers ----------
history = [
    {"role": "user", "content": "What's the weather in Parys?"},
    {"role": "assistant", "content": "Sunny and 24 degrees.", "route": "weather"},
]
check("history: formatted for a prompt", "User: What's the weather in Parys?" in supervisor.format_history(history, "Jarvis"))
check("history: previous request and worker", supervisor.previous_request(history) == ("What's the weather in Parys?", "weather"))
check("history: none gives None", supervisor.previous_request([]) is None)

router = FakeLLM("weather")
supervisor.llm = router
check("router: follow-up gets context", supervisor.supervisor({"question": "and tomorrow?", "history": history})["route"] == "weather")
check("router: context names the earlier worker", "handled by the weather worker" in router.prompts[0])
router.prompts.clear()
supervisor.supervisor({"question": "please tell me a long story about a dragon who learned to cook", "history": history})
check("router: long request gets no follow-up context", "previous request" not in router.prompts[0])
router.prompts.clear()
supervisor.supervisor({"question": "and tomorrow?"})
check("router: works with no history", "previous request" not in router.prompts[0])

chat = FakeLLM("Sure thing.")
supervisor.llm_chat = chat
memory.add_fact("my dog is Rex")
out = supervisor.chat_worker({"question": "tell me more", "history": history})
check("chat: sees the conversation", "Sunny and 24 degrees." in chat.prompts[0])
check("chat: still ends with the new message", chat.prompts[0].rstrip().endswith("User: tell me more"))
check("chat: memory facts included", "my dog is Rex" in chat.prompts[0])
check("chat: evidence says memory was used", out["evidence"] == [{"kind": "memory", "facts_given": len(memory.load_facts())}])
supervisor.llm_chat = FakeLLM("First point. Second point. And a third that was cut o", reason="length")
check("chat: cut-off answer ends at a full sentence", supervisor.chat_worker({"question": "x"})["answer"] == "First point. Second point.")

supervisor.llm = FakeLLM("2 * 21")
math = supervisor.math_worker({"question": "what is 2 times 21"})
check("math worker: answer and evidence", math["answer"] == "2 times 21 is 42." and math["evidence"][0]["result"] == 42)

# ---------- hardware change check at startup ----------
base = {
    "gpu": {"name": "NVIDIA GeForce RTX 5060 Laptop GPU", "vendor": "nvidia", "vram_gb": 7.96},
    "ram_gb": 15.4,
    "reserve_vram_gb": 1.5,
    "sources": {},
}
check("hardware: same machine, small wobble, no change", startup_check.changes(base, {**base, "ram_gb": 15.6}) == [])
check("hardware: more RAM noticed", len(startup_check.changes(base, {**base, "ram_gb": 32})) == 1)
bigger = {**base, "gpu": {**base["gpu"], "name": "NVIDIA GeForce RTX 5090", "vram_gb": 24.0}}
check("hardware: new graphics card noticed", "Graphics card" in startup_check.changes(base, bigger)[0])

catalog = hp.load_json(HERE / "models_catalog.json", None)
hp.CATALOG_FILE = HERE / "models_catalog.json"
current = {"value": base}
hp.detect = lambda: json.loads(json.dumps(current["value"]))
check("hardware: first run saves a snapshot", "first time" in startup_check.run()[0] and hp.PROFILE_FILE.exists())
check("hardware: unchanged machine says nothing", startup_check.run() == [])
current["value"] = {**base, "gpu": {**base["gpu"], "name": "NVIDIA GeForce RTX 5090", "vram_gb": 24.0}, "ram_gb": 32}
notes = " ".join(startup_check.run())
check("hardware: upgrade is reported once", "changed" in notes and "stronger model now fits" in notes)
check("hardware: upgrade not repeated on the next start", startup_check.run() == [])
current["value"] = {**base, "gpu": {**base["gpu"], "name": "Small GPU", "vram_gb": 4.0}}
model_config.save_role("thinking", {"model": "qwen3:8b", "fallback": "qwen3:4b"})
notes = " ".join(startup_check.run())
check("hardware: downgrade warns and names the fallback", "no longer fits" in notes and "--use qwen3:4b" in notes)
hp.detect = lambda: (_ for _ in ()).throw(RuntimeError("boom"))
current_note = " ".join(startup_check.run())
check("hardware: a failing check never stops Jarvis", "could not check your hardware" in current_note)


# ---------- interests: learning and fading ----------
today = date.today()
check("interests: empty list explains itself", "don't know your interests yet" in interests.describe_interests())
interests.add_topic("security news")
far_future = today + timedelta(days=400)
manual = interests.load_interests()["topics"]["security news"]
check("interests: topics you set never fade", interests.effective_weight(manual, far_future) == 0.8)

def aged(weight, days, source="youtube"):
    return {"weight": weight, "source": source, "updated": (today - timedelta(days=days)).isoformat()}

check("interests: no fading in the first two weeks", interests.effective_weight(aged(0.5, 14)) == 0.5)
check("interests: one week of fading after that", interests.effective_weight(aged(0.5, 21)) == 0.47)
check("interests: fading never goes below zero", interests.effective_weight(aged(0.5, 14 + 7 * 40)) == 0.0)
check("interests: unreadable date means no fading", interests.effective_weight({"weight": 0.4, "source": "youtube", "updated": "??"}) == 0.4)

learned = interests.learn_topics(["Space   Exploration"])
check("interests: first mention starts small", learned == [("space exploration", 0.3)])
check("interests: asking again raises it", interests.learn_topics(["space exploration"]) == [("space exploration", 0.35)])
check("interests: topics you set yourself are left alone", interests.learn_topics(["security news"]) == [])
interests.add_topic("space news")
check("interests: 'space' is the same as the saved 'space news'", interests.learn_topics(["space"]) == [] and "space" not in interests.load_interests()["topics"])
data = interests.load_interests()
data["topics"]["machine learning"] = aged(0.5, 0, "youtube")
interests.save_interests(data)
check("interests: a longer name bumps the saved shorter one", interests.learn_topics(["AI and machine learning"]) == [("machine learning", 0.55)])
data = interests.load_interests()
data["topics"]["world cup"] = aged(0.6, 0, "youtube")
interests.save_interests(data)
check("interests: one word never merges into a longer topic", interests.learn_topics(["world"]) == [("world", 0.3)])
interests.remove_topic("world")
interests.remove_topic("world cup")
interests.remove_topic("machine learning")
interests.block_topic("football")
check("interests: a blocked topic stays blocked under another name", interests.learn_topics(["football news"]) == [])
check("interests: blocked topics are never learned", interests.learn_topics(["football"]) == [])
check("interests: long phrases are not topics", interests.learn_topics(["one two three four five six seven"]) == [])
data = interests.load_interests()
data["topics"]["old hobby"] = aged(0.4, 14 + 7 * 20)
interests.save_interests(data)
data["topics"]["half faded"] = aged(0.5, 28)
interests.save_interests(data)
listing = interests.describe_interests()
check("interests: faded topics are marked", "half faded (0.44, from youtube, fading)" in listing)
ranked = [t for t, _ in interests.top_topics(10)]
check("interests: fully faded topics are not used", "old hobby" not in ranked and "security news" in ranked)
check("interests: ranking uses the current weight", ranked.index("security news") < ranked.index("half faded"))
check("interests: startup cleanup reports what faded", interests.remove_stale() == ["old hobby"])
check("interests: cleanup keeps everything else", "half faded" in interests.load_interests()["topics"] and "security news" in interests.load_interests()["topics"])
check("interests: learning can be switched off", "stop learning" in interests.set_learning(False) and interests.learn_topics(["astronomy"]) == [])
check("interests: learning can be switched on", "notice topics" in interests.set_learning(True) and interests.learn_topics(["astronomy"]) == [("astronomy", 0.3)])
check("interests: forget conversation removes only those", interests.remove_by_source("conversation") == 2 and "half faded" in interests.load_interests()["topics"])
Path("interests.json").write_text("{ damaged", encoding="utf-8")
check("interests: damaged file gives an empty list", interests.load_interests()["topics"] == {})
check("interests: damaged file kept", Path("interests.json.broken").exists())
interests.clear_interests()

# ---------- learning from conversation ----------
conversation_learning.match_topic_to_vocabulary = None  # your real feed vocabulary must not change these tests
asked = FakeLLM(json.dumps({"topics": ["Space Exploration", "diabetes", "x" * 50, 7]}))
check("learning: private and odd topics are dropped", conversation_learning.extract_topics("tell me about the Artemis mission", asked) == ["space exploration"])
conversation_learning.match_topic_to_vocabulary = lambda topic: "space news" if "space" in topic else None
check("learning: topics line up with the news feed names", conversation_learning.extract_topics("tell me about the Artemis mission", asked) == ["space news"])
conversation_learning.match_topic_to_vocabulary = None
check("learning: bad JSON learns nothing", conversation_learning.extract_topics("anything at all here", FakeLLM("not json")) == [])
quiet = FakeLLM(json.dumps({"topics": ["cybersecurity"]}))
check("learning: weather questions are not learned from", conversation_learning.learn_from_exchange("what is the weather like today", "weather", quiet) == [] and quiet.prompts == [])
check("learning: very short messages are not learned from", conversation_learning.learn_from_exchange("tell me another", "chat", quiet) == [] and quiet.prompts == [])
check("learning: private messages are not even sent to the model", conversation_learning.learn_from_exchange("I think I have diabetes, what now", "chat", quiet) == [] and quiet.prompts == [])
check("learning: a chat question teaches a topic", conversation_learning.learn_from_exchange("what is the latest in cyber attacks", "chat", quiet) == [("cybersecurity", 0.3)])
Path(conversation_learning.RULES_FILE).write_text(json.dumps({"never_learn": ["rockets"]}), encoding="utf-8")
check("learning: the private-subject list can be edited", conversation_learning.is_private("model rockets") and not conversation_learning.is_private("diabetes"))
Path(conversation_learning.RULES_FILE).unlink()
check("learning: a failing model never raises", conversation_learning.learn_from_exchange("this will break the call", "chat", SimpleNamespace(invoke=lambda p: 1 / 0)) == [])
interests.clear_interests()

# ---------- news: junk filter and evidence ----------
check("news: internal code is junk", nw.looks_like_junk("FN4069MARKER X2 title"))
check("news: a stub is junk", nw.looks_like_junk("Hi there"))
check("news: a real headline is kept", not nw.looks_like_junk("Indian authorities demolished homes of 132 Muslim families in Assam"))
check("news: aircraft names are not junk", not nw.looks_like_junk("A380 lands in Johannesburg after record flight"))
check("news: a missing title is junk", nw.looks_like_junk(None))
good = {"title": "Space agency confirms new moon landing date", "summary": "", "source": "Space.com", "published": "2026-11-14T10:00:00+00:00"}
bad = {"title": "FN4069MARKER X2 title", "summary": "", "source": "Fox News", "published": "2026-11-14T10:00:00+00:00"}
nw.requested_topic = lambda question: None
nw.collect_headlines = lambda topics, blocked: ([good, bad], [])
nw.channel_headlines = lambda topics, blocked: ([], [])
nw.rewrite_outlet_items = lambda outlets: {}
result = nw.news_worker({"question": "what's the news"})
check("news: junk never reaches the answer", "MARKER" not in result["answer"] and "moon landing" in result["answer"])
check("news: junk is listed in the evidence", result["evidence"][0]["ignored_junk"] == ["Fox News: FN4069MARKER X2 title"])
check("news: evidence lists what was read out", result["evidence"][0]["outlets"][0]["title"] == good["title"])
nw.collect_headlines = lambda topics, blocked: ([bad], [])
check("news: only junk means an honest 'nothing found'", "couldn't find any recent headlines" in nw.news_worker({"question": "what's the news"})["answer"])

# ---------- search: evidence ----------
sw.plan_search = lambda question: {"needs_web": True, "prefer": "news", "query": "world cup", "alt": ""}
sw.web_search = lambda query, prefer, alt: [{"source": "BBC", "url": "https://bbc.example/a", "title": "Final", "body": "Spain won", "date": "2026-07-20"}]
sw.llm_json = FakeLLM(json.dumps({"answer": "Spain won.", "confirmed": True, "used": [1]}))
found = sw.search_worker({"question": "who won the world cup"})
check("search: answer carries its sources", found["answer"] == "Spain won. Sources: BBC.")
check("search: evidence has the results and what was used", found["evidence"][0]["results"][0]["url"] == "https://bbc.example/a" and found["evidence"][0]["used"] == [1])
sw.llm_json = FakeLLM(json.dumps({"answer": "I could not confirm that.", "confirmed": False, "used": []}))
check("search: unconfirmed answers say so in the evidence", sw.search_worker({"question": "who won"})["evidence"][0]["outcome"] == "could not confirm")
sw.web_search = lambda query, prefer, alt: (_ for _ in ()).throw(ConnectionError("offline"))
failed_search = sw.search_worker({"question": "who won"})
check("search: a failed search is explained and recorded", "may be offline" in failed_search["answer"] and failed_search["evidence"][0]["outcome"] == "search failed")


# ---------- YouTube feeds: retries, readable errors, one summary note ----------
RSS = b"<rss><channel><item><title>A real headline about space</title><pubDate>Fri, 14 Nov 2026 10:00:00 GMT</pubDate></item></channel></rss>"


class Reply:
    def __init__(self, status=200, content=RSS):
        self.status_code, self.content, self.reason = status, content, "Not Found" if status == 404 else "OK"

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code}", response=self)


def counting_get(statuses):
    calls = []

    def fake_get(url, **kwargs):
        calls.append(url)
        return Reply(statuses[min(len(calls) - 1, len(statuses) - 1)])

    return fake_get, calls


sleeps = []
nt.time.sleep = lambda seconds: sleeps.append(seconds)
real_get = requests.get
youtube_feed = {"name": "Chan", "url": "https://www.youtube.com/feeds/videos.xml?channel_id=x", "topics": []}
outlet_feed = {"name": "Outlet", "url": "https://example.com/rss", "topics": []}

nt.requests.get, calls = counting_get([404])
try:
    nt._fetch(youtube_feed)
    gave_up = False
except requests.HTTPError:
    gave_up = True
check("youtube: three tries with pauses, then gives up", gave_up and len(calls) == 3 and len(sleeps) == 2 and all(1.0 <= pause <= 1.5 for pause in sleeps))
sleeps.clear()
nt.requests.get, calls = counting_get([404])
try:
    nt._fetch(outlet_feed)
except requests.HTTPError:
    pass
check("other feeds: one quick retry, no pause", len(calls) == 2 and sleeps == [])
nt.requests.get, calls = counting_get([404, 200])
check("a retry that works returns the items", nt._fetch(youtube_feed)[0]["title"] == "A real headline about space" and len(calls) == 2)
check("errors are described briefly", nt.describe_error(requests.HTTPError("x", response=Reply(404))) == "404 Not Found" and nt.describe_error(ConnectionError()) == "ConnectionError")

nt.requests.get, calls = counting_get([404])
failed_feeds = []
results, notes = nt.load_feeds([youtube_feed], failed_feeds)
check("load_feeds reports which feeds failed", failed_feeds == ["Chan"] and results == {} and notes == ["Chan could not be reached"])
nt.requests.get, calls = counting_get([200])
failed_feeds = []
results, notes = nt.load_feeds([youtube_feed], failed_feeds)
check("load_feeds: a working feed is not reported", failed_feeds == [] and "Chan" in results)
cache_data = json.loads(Path(nt.CACHE_FILE).read_text(encoding="utf-8"))
cache_data[youtube_feed["url"]]["fetched"] = (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat()
Path(nt.CACHE_FILE).write_text(json.dumps(cache_data), encoding="utf-8")
nt.requests.get, calls = counting_get([404])
failed_feeds = []
results, notes = nt.load_feeds([youtube_feed], failed_feeds)
check("load_feeds: a saved copy is used, and the failure is still reported", failed_feeds == ["Chan"] and "Chan" in results and "saved" in notes[0])

# channel notes and the channel check
interests.add_topic("world news", 0.9, "youtube")
Path("channels.json").write_text(json.dumps({
    "Dead One": {"id": "dead", "score": 3, "topics": ["world news"]},
    "Good One": {"id": "ok", "score": 2, "topics": ["world news"]},
}), encoding="utf-8")
fresh = datetime.now(timezone.utc).isoformat()


def fake_load(feeds, failed=None):
    failed.append("Dead One")
    return {"Good One": [{"title": "A fresh video about something", "summary": "", "published": fresh}]}, []


real_load = ct.load_feeds
ct.load_feeds = fake_load
videos, notes = ct.channel_headlines(["world news"], [])
check("channels: videos still come from the working channel", len(videos) == 1 and videos[0]["source"] == "Good One")
check("channels: one plain note about the failures", notes == ["1 of your 2 YouTube channels couldn't be reached right now"])
ct.load_feeds = real_load

Path("channels.json").write_text(json.dumps({
    "Fine": {"id": "ok", "score": 5}, "Flaky": {"id": "flaky", "score": 4},
    "Dead": {"id": "dead", "score": 3}, "NoId": {"score": 1},
}), encoding="utf-8")
seen = {}


def channel_get(url, **kwargs):
    channel = url.rsplit("=", 1)[1]
    seen[channel] = seen.get(channel, 0) + 1
    if channel == "ok":
        return Reply(200)
    if channel == "flaky":
        return Reply(404 if seen[channel] == 1 else 200)
    return Reply(404)


ct.requests.get = channel_get
ct.time.sleep = lambda seconds: None
report = ct.test_channels()
check("channel check: counts the ones that work", report.startswith("1 of 4 YouTube channels worked straight away."))
check("channel check: names the flaky one", "after a retry" in report and "Flaky" in report)
check("channel check: names the dead ones with the reason", "Failed all 2 tries: Dead (404), NoId (no saved address)." in report)
check("channel check: tells you what to do", "forget youtube" in report and "learn from youtube" in report)
Path("channels.json").unlink()
check("channel check: no saved channels is explained", "don't have any saved YouTube channels" in ct.test_channels())
ct.requests.get = real_get
interests.clear_interests()

check("routing: 'check my channels'", bool(supervisor.CHANNEL_CHECK_PATTERN.match("check my channels")))
check("routing: 'test youtube channels'", bool(supervisor.CHANNEL_CHECK_PATTERN.match("Test YouTube channels")))
check("routing: the weather is not a channel check", not supervisor.CHANNEL_CHECK_PATTERN.match("check the weather"))
nw.test_channels = lambda: "channel report"
check("news worker: 'check my channels' runs the channel check", nw.news_worker({"question": "check my channels"})["answer"] == "channel report")
nw.collect_headlines = lambda topics, blocked: ([good], [])
nw.channel_headlines = lambda topics, blocked: ([], ["1 of your 2 YouTube channels couldn't be reached right now"])
spoken = nw.news_worker({"question": "what's the news"})["answer"]
check("news worker: failed channels are mentioned once, plainly", spoken.count("couldn't be reached right now") == 1)


# ---------- being gentle with YouTube ----------
def youtube_feeds(count):
    return [{"name": f"Chan{i}", "url": f"https://www.youtube.com/feeds/videos.xml?channel_id=c{i}", "topics": []} for i in range(count)]


Path(nt.CACHE_FILE).unlink(missing_ok=True)
nt.requests.get, calls = counting_get([200])
nt.load_feeds(youtube_feeds(2), [])
first_calls = len(calls)
failed_feeds = []
results, _ = nt.load_feeds(youtube_feeds(2), failed_feeds)
check("youtube: a copy under half an hour old is used without asking again", len(calls) == first_calls and len(results) == 2 and failed_feeds == [])

Path(nt.CACHE_FILE).unlink(missing_ok=True)
nt.requests.get, calls = counting_get([404])
failed_feeds = []
nt.load_feeds(youtube_feeds(4), failed_feeds)
check("youtube: when most requests are refused, lookups pause", nt.youtube_paused() and len(failed_feeds) == 4)
calls.clear()
failed_feeds = []
results, _ = nt.load_feeds(youtube_feeds(4), failed_feeds)
check("youtube: while paused nobody is asked", calls == [] and failed_feeds == ["Chan0", "Chan1", "Chan2", "Chan3"])

cache_data = json.loads(Path(nt.CACHE_FILE).read_text(encoding="utf-8"))
for i in range(2):
    cache_data[youtube_feeds(4)[i]["url"]] = {
        "fetched": (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat(),
        "items": [{"title": "Saved video about something", "summary": "", "published": ""}],
    }
Path(nt.CACHE_FILE).write_text(json.dumps(cache_data), encoding="utf-8")
results, _ = nt.load_feeds(youtube_feeds(4), [])
check("youtube: while paused, saved copies are still used", sorted(results) == ["Chan0", "Chan1"])

cache_data = json.loads(Path(nt.CACHE_FILE).read_text(encoding="utf-8"))
cache_data["_meta"]["youtube_pause_until"] = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
Path(nt.CACHE_FILE).write_text(json.dumps(cache_data), encoding="utf-8")
check("youtube: the pause ends by itself", not nt.youtube_paused())
Path(nt.CACHE_FILE).write_text("{ damaged", encoding="utf-8")
check("youtube: a damaged cache never raises", nt.youtube_paused() is False and nt.load_feeds(youtube_feeds(1), [])[1] != None)

Path(nt.CACHE_FILE).unlink(missing_ok=True)
nt.requests.get, calls = counting_get([404])
nt.load_feeds(youtube_feeds(1), [])
check("youtube: one failure is not enough to pause", not nt.youtube_paused())

# the channel summary note explains a pause
Path("channels.json").write_text(json.dumps({"A": {"id": "a", "score": 2, "topics": ["world news"]}, "B": {"id": "b", "score": 1, "topics": ["world news"]}}), encoding="utf-8")
interests.add_topic("world news", 0.9, "youtube")
ct.load_feeds = lambda feeds, failed=None: (failed.extend(["A", "B"]) or ({}, []))
nt.pause_youtube()
videos, notes = ct.channel_headlines(["world news"], [])
check("channels: a pause is explained, not blamed on the channels", notes and "limiting requests" in notes[0])
ct.load_feeds = real_load

# the channel check stops early when YouTube refuses everything
Path(nt.CACHE_FILE).unlink(missing_ok=True)
Path("channels.json").write_text(json.dumps({f"Ch{i}": {"id": f"x{i}", "score": 10 - i} for i in range(8)}), encoding="utf-8")
asked = []
ct.requests.get = lambda url, **kwargs: (asked.append(url), Reply(404))[1]
report = ct.test_channels()
check("channel check: stops after four refusals", len(asked) == 8 and "YouTube refused every one" in report)
check("channel check: says the list is probably fine", "should not rebuild it" in report and "forget youtube" not in report)
check("channel check: pauses YouTube lookups", nt.youtube_paused())
Path("channels.json").unlink()
ct.requests.get = real_get
interests.clear_interests()
Path(nt.CACHE_FILE).unlink(missing_ok=True)

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
