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
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import hardware_profile as hp  # noqa: E402
import memory  # noqa: E402
import model_config  # noqa: E402
import records  # noqa: E402
import session  # noqa: E402
import startup_check  # noqa: E402
import supervisor  # noqa: E402

work = Path(tempfile.mkdtemp(prefix="jarvis_golden_"))
os.chdir(work)
memory.MEMORY_FILE = str(work / "memory.json")
records.RECORDS_FILE = work / "records.jsonl"
model_config.MODELS_FILE = work / "models.json"
hp.PROFILE_FILE = work / "hardware.json"
hp.OVERRIDES_FILE = work / "hardware_overrides.json"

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

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
