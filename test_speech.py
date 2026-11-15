"""Tests for how Jarvis words things aloud. Run with:  python test_speech.py

No microphone, speaker, model or internet needed; your own pronunciations are never touched.
"""

import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import speech_text as st  # noqa: E402

work = Path(tempfile.mkdtemp(prefix="jarvis_speech_"))
os.chdir(work)
st.PRONUNCIATIONS_FILE = work / "pronunciations.json"

passed = failed = 0


def check(label, condition):
    global passed, failed
    if condition:
        passed += 1
        print("PASS", label)
    else:
        failed += 1
        print("FAIL", label)


def say(text, **kw):
    return st.to_spoken(text, **kw)


# ---------- numbers ----------
check("numbers: small", [st.number_words(n) for n in (0, 7, 13, 21, 40, 99)] == ["zero", "seven", "thirteen", "twenty one", "forty", "ninety nine"])
check("numbers: hundreds use 'and'", st.number_words(250) == "two hundred and fifty" and st.number_words(100) == "one hundred")
check("numbers: thousands", st.number_words(1250) == "one thousand two hundred and fifty" and st.number_words(2000) == "two thousand" and st.number_words(2005) == "two thousand and five")
check("numbers: millions", st.number_words(1234567) == "one million two hundred and thirty four thousand five hundred and sixty seven")
check("numbers: years", st.year_words(1999) == "nineteen ninety nine" and st.year_words(2026) == "twenty twenty six" and st.year_words(2005) == "two thousand and five" and st.year_words(1905) == "nineteen oh five" and st.year_words(1900) == "nineteen hundred")
check("numbers: negative", st.number_words(-5) == "minus five")

# ---------- things in answers ----------
check("units: temperature, percent and speed", say("21°C with a 40% chance and 12 km/h wind") == "twenty one degrees with a forty percent chance and twelve kilometres per hour wind")
check("units: negative temperature", say("It is -3°C tonight") == "It is minus three degrees tonight" or "three degrees" in say("It is -3°C tonight"))
check("units: rain and decimals", say("3.5 mm of rain") == "three point five millimetres of rain")
check("money: rand and cents", say("It costs R1,250.50") == "It costs one thousand two hundred and fifty rand fifty cents" and say("R250") == "two hundred and fifty rand")
check("time: 24 hour clock", say("at 14:30") == "at two thirty in the afternoon" and say("at 18:00") == "at six o'clock in the evening" and say("at 7:45") == "at seven forty five")
check("time: am and pm keep the sentence end", say("back at 9:05 AM. Then 12:00 pm. Done.") == "back at nine oh five in the morning. Then twelve o'clock in the afternoon. Done.")
check("dates: ordinals and years", say("on the 3rd of March 2026") == "on the third of March twenty twenty six")
check("big numbers: thousands separators", say("1,234 people") == "one thousand two hundred and thirty four people")
check("abbreviations", say("e.g. a TV or an AI tool") == "for example a T V or an A I tool")
check("symbols: and, or", say("rain & wind") == "rain and wind" and say("rain/wind") == "rain or wind")

# ---------- clean-up ----------
check("links are dropped", "http" not in say("See https://example.com/x?y=1 for more") and "example" not in say("See https://example.com/x?y=1 for more"))
check("markdown and emoji are dropped", say("**Bold** and `code` \U0001F600 done") == "Bold and code done")
check("list marks are dropped", say("Today:\n- one\n- two\n1. three") == "Today:. one. two. three" or say("Today:\n- one\n- two\n1. three").count("-") == 0)
check("citation markers are dropped", say("It is true [1]. And so [2].") == "It is true. And so.")
check("an empty text stays empty", say("") == "" and say(None) == "")

# ---------- sources ----------
check("sources: one", say("It rained. Sources: BBC News.") == "It rained. I got that from BBC News.")
check("sources: two", say("It rained. Sources: BBC News, News24.") == "It rained. I got that from BBC News and News24.")
check("sources: three or more are not read out", say("It rained. Sources: A, B, C.") == "It rained. I used three sources. Their names are in the written answer.")
check("sources: the written text is untouched (spoken is a copy)", (lambda t: (say(t), t)[1] == t)("It rained. Sources: A, B."))
check("sources: no source line, nothing added", "source" not in say("It rained.").lower())
check("the 'could not tie' warning is still spoken", "double-check" in say("Maybe. I couldn't tie that to a specific source, so double-check it."))

# ---------- names and places ----------
check("built in: Parys is not Paris", "pah rayss" in say("It is sunny in Parys.").lower())
check("built in: whole words only", say("Parysian").lower() == "parysian")
check("pronounce: your word wins over the built-in", (st.add_word("Parys", "puh rays"), "puh rays" in say("In Parys"))[1])
check("pronounce: matching ignores capitals", "puh rays" in say("in PARYS today"))
check("pronounce: a new word", (st.add_word("Hennops", "hen ops"), say("the Hennops river") == "the hen ops river")[1])
check("pronounce: the file survives a restart", "Hennops" in st.load()["words"])
check("pronounce: forgetting goes back to the built-in", st.remove_word("Parys") and "pah rayss" in say("In Parys") and not st.remove_word("Nothing"))
check("pronunciations are listed with built-ins marked", "(built in)" in st.describe() and "Hennops" in st.describe())
check("a damaged file is kept and defaults are used", (open(st.PRONUNCIATIONS_FILE, "w").write("{ nope"), st.load() == {"words": {}, "mishear": {}} and Path(str(st.PRONUNCIATIONS_FILE) + ".broken").exists())[1])
st.add_word("Hennops", "hen ops")

# ---------- brief mode ----------
long = "First sentence here. Second one is also here. Third one follows. Fourth is long and goes on and on. Fifth."
brief = say(long, brief=True)
check("brief: only the first sentences, then a pointer to the screen", brief.startswith("First sentence here.") and brief.endswith("The rest is on the screen.") and "Fifth" not in brief)
check("brief: a short answer is said whole", say("Done.", brief=True) == "Done.")
check("brief: sources are still summarised", say(long + " Sources: A, B.", brief=True).endswith("I got that from A and B."))

# ---------- speech in ----------
st.add_mishear("paris", "Parys")
check("misheard: corrected as a whole word, ignoring capitals", st.fix_heard("What is the weather in Paris") == "What is the weather in Parys")
check("misheard: other words are left alone", st.fix_heard("Parisian bread") == "Parisian bread")
check("misheard: forgetting works", st.remove_mishear("paris") and st.fix_heard("Paris") == "Paris")
vocab = st.vocabulary("Jarvis", {"name": "Parys"}, ["lounge tv", "front door"])
check("vocabulary: the assistant's name, the place, your words and devices", vocab.startswith("Jarvis, hey Jarvis.") and "Parys" in vocab and "lounge tv" in vocab and "Hennops" in vocab)
check("vocabulary: kept short for the recogniser", len(st.vocabulary("Jarvis", "Parys", ["x" * 400])) <= 220)
check("vocabulary: a place written as text works", "Parys" in st.vocabulary("Jarvis", "Parys, South Africa"))

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
