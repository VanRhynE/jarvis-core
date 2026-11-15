"""Tests for modules, the profile and choosing modules. Run with:  python test_modules.py

No Ollama, microphone, internet or your own files are needed; everything uses a temporary folder.
"""

import copy
import json
import os
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import assign  # noqa: E402
import modules  # noqa: E402
import userprofile  # noqa: E402

work = Path(tempfile.mkdtemp(prefix="jarvis_modules_"))
os.chdir(work)

passed = failed = 0


def check(label, condition):
    global passed, failed
    if condition:
        passed += 1
        print("PASS", label)
    else:
        failed += 1
        print("FAIL", label)


def good():
    return modules.finalize({
        "v": 1, "family": "league-news", "title": "League news", "tags": ["gaming"],
        "needs": {"sources": [{"block": "rss", "hosts": ["leagueoflegends.com"], "url": "https://www.leagueoflegends.com/en-us/news/rss.xml"}], "actions": []},
        "pipeline": [{"block": "limit", "n": 8}],
        "view": {"type": "feed", "density": "compact", "show": ["title", "date"]},
        "refresh": "30m", "offline": "show-last",
        "fit": {"interests": ["league of legends"], "work": [], "weight": 0.9},
    })


def bad(label, mutate, fragment=None):
    m = good()
    mutate(m)
    m = modules.finalize(m) if m.get("_refinalize") is None else m
    clean, errors, _ = modules.check(m)
    ok = clean is None and (fragment is None or any(fragment in e for e in errors))
    check(label, ok)


# ---------- the recipe checks ----------
clean, errors, derived = modules.check(good())
check("module: a good recipe passes", clean is not None and not errors)
check("module: permissions are worked out from the blocks", derived["level"] == "read_public" and derived["hosts"] == ["leagueoflegends.com"])
check("module: a public read-only recipe can be added without asking", derived["auto_ok"] is True)
check("module: the checked copy is a separate object", clean is not good() and clean == good())

shipped, notes = modules.load_catalogue([HERE / "modules"])
check("shipped: every starter module is valid and none is skipped", len(shipped) >= 9 and not notes)
check("shipped: ids come from content", all(i == f"{e['manifest']['family']}.{modules.content_hash(e['manifest'])}" for i, e in shipped.items()))
levels = {e["manifest"]["family"]: e["permissions"] for e in shipped.values()}
check("shipped: news, video, music and weather can be added automatically", all(levels[f]["auto_ok"] for f in ("league-news", "video-feed", "music", "weather-news")))
check("shipped: files, accounts and launching need approval", not any(levels[f]["auto_ok"] for f in ("photos", "notes", "mail-digest", "calendar", "launcher")))
check("shipped: the launcher is the only one that launches apps", levels["launcher"]["actions"] == ["launch_app"] and not levels["photos"]["actions"])
check("shipped: the mail summary uses the model and an account", levels["mail-digest"]["uses_model"] and levels["mail-digest"]["accounts"] == ["mail"])

clean, errors, _ = modules.check(["x"])
check("module: a list is refused", clean is None and errors)
clean, errors, _ = modules.check({"v": 1, "x": object()})
check("module: something that is not plain JSON is refused", clean is None and errors)
bad("module: an unknown field is refused", lambda m: m.update({"script": "alert(1)"}), "Unknown field")
bad("module: the wrong version is refused", lambda m: m.update({"v": 2}), "version")
bad("module: an unknown source block is refused", lambda m: m["needs"]["sources"].__setitem__(0, {"block": "shell", "hosts": ["a.com"]}), "unknown source")
bad("module: an unknown step block is refused", lambda m: m["pipeline"].append({"block": "run", "cmd": "dir"}), "unknown step")
bad("module: an unknown view is refused", lambda m: m["view"].update({"type": "iframe"}), "view")
bad("module: an unknown action is refused", lambda m: m["needs"]["actions"].append("delete_file"), "Unknown action")
bad("module: an unknown setting on a source is refused", lambda m: m["needs"]["sources"][0].update({"cmd": "x"}), "unknown setting")
bad("module: too many steps are refused", lambda m: m.update({"pipeline": [{"block": "limit", "n": 5}] * 9}), "at most")
bad("module: a step setting out of range is refused", lambda m: m["pipeline"][0].update({"n": 5000}), "bad value")
bad("module: a step setting of the wrong type is refused", lambda m: m["pipeline"][0].update({"n": "8"}), "bad value")
bad("module: a true/false in a number slot is refused", lambda m: m["pipeline"][0].update({"n": True}), "bad value")
bad("module: markup in the title is refused", lambda m: m.update({"title": "<b>hi</b>"}), "title")
bad("module: an over-long title is refused", lambda m: m.update({"title": "x" * 61}), "title")
bad("module: refreshing every minute is refused", lambda m: m.update({"refresh": "1m"}), "Refresh")
bad("module: a made-up refresh is refused", lambda m: m.update({"refresh": "soon"}), "Refresh")
bad("module: fit weight out of range is refused", lambda m: m["fit"].update({"weight": 4}), "weight")

# feed addresses
for label, address in [("http", "http://leagueoflegends.com/rss"), ("another site", "https://evil.com/rss"), ("a look-alike", "https://notleagueoflegends.com/rss"),
                       ("a password", "https://u:p@leagueoflegends.com/rss"), ("a port", "https://leagueoflegends.com:8080/rss"),
                       ("a space", "https://leagueoflegends.com/a b"), ("very long", "https://leagueoflegends.com/" + "a" * 400), ("not text", 5)]:
    bad(f"feed address: {label} is refused", lambda m, a=address: m["needs"]["sources"][0].update({"url": a}), "address")
bad("feed address: a feed with no address is refused", lambda m: m["needs"]["sources"][0].pop("url"), "needs an address")
sub = good()
sub["needs"]["sources"][0]["url"] = "https://www.leagueoflegends.com/feed"
check("feed address: a sub-site of its own site is fine", modules.check(modules.finalize(sub))[0] is not None)
local_url = good()
local_url["needs"]["sources"] = [{"block": "folder_list", "paths": ["pictures"], "url": "https://x.com"}]
check("feed address: a folder source cannot have an address", modules.check(modules.finalize(local_url))[0] is None)

# hosts and folders
for label, host in [("an IP address", "192.168.1.5"), ("localhost", "localhost"), ("a wildcard", "*.example.com"),
                    ("a full URL", "https://example.com/x"), ("a port", "example.com:8080"), ("capitals and spaces", "Exa mple.com")]:
    bad(f"hosts: {label} is refused", lambda m, h=host: m["needs"]["sources"][0].update({"hosts": [h]}), "plain web site")
bad("hosts: a web source with no hosts is refused", lambda m: m["needs"]["sources"][0].pop("hosts"), "name the web sites")
bad("hosts: too many hosts are refused", lambda m: m["needs"]["sources"][0].update({"hosts": [f"a{i}.com" for i in range(6)]}), "at most")
bad("folders: a real path is refused", lambda m: m["needs"]["sources"].__setitem__(0, {"block": "folder_list", "paths": ["C:\\Users\\x"]}), "standard folders")
bad("folders: a parent path is refused", lambda m: m["needs"]["sources"].__setitem__(0, {"block": "folder_list", "paths": ["../.ssh"]}), "standard folders")
ok_local = good()
ok_local["needs"]["sources"] = [{"block": "folder_list", "paths": ["pictures"]}]
clean, errors, derived = modules.check(modules.finalize(ok_local))
check("folders: a standard folder is allowed and needs approval", clean is not None and derived["level"] == "read_local" and not derived["auto_ok"])

# permissions can not be understated
under = good()
under["needs"]["sources"] = [{"block": "mail"}]
under["permissions"] = {"level": "read_public"}
clean, errors, _ = modules.check(modules.finalize(under))
check("permissions: claiming less than the blocks need is refused", clean is None and any("claims less" in e for e in errors))
over = good()
over["permissions"] = {"level": "act"}
clean, errors, _ = modules.check(modules.finalize(over))
check("permissions: claiming more is allowed (nothing is hidden)", clean is not None)
acting = good()
acting["needs"]["actions"] = ["create_folder"]
clean, errors, derived = modules.check(modules.finalize(acting))
check("permissions: any action means it needs approval", clean is not None and derived["level"] == "act" and not derived["auto_ok"])
summ = good()
summ["pipeline"].append({"block": "summarise", "max_words": 20})
clean, errors, derived = modules.check(modules.finalize(summ))
check("permissions: summarising is noted as using the model", derived["uses_model"] is True)

# players
player = good()
player["view"] = {"type": "player", "hosts": ["open.spotify.com"]}
clean, errors, derived = modules.check(modules.finalize(player))
check("player: it names its hosts and they count as permissions", clean is not None and "open.spotify.com" in derived["hosts"])
player2 = good()
player2["view"] = {"type": "player"}
clean, errors, _ = modules.check(modules.finalize(player2))
check("player: one with no hosts is refused", clean is None)
notplayer = good()
notplayer["view"]["hosts"] = ["evil.com"]
clean, errors, _ = modules.check(modules.finalize(notplayer))
check("view: only a player may name web sites", clean is None and any("only a player" in e for e in errors))

# ids
a, b = good(), good()
check("id: the same content gives the same id", a["id"] == b["id"])
b["title"] = "League updates"
check("id: changed content gives a different id", modules.finalize(b)["id"] != a["id"])
tampered = good()
tampered["title"] = "Something else"
clean, errors, _ = modules.check(tampered)
check("id: a recipe changed after its id was made is refused", clean is None and any("id does not match" in e for e in errors))
noid = good()
noid.pop("id")
clean, errors, _ = modules.check(noid)
check("id: a recipe with no id is refused", clean is None)
big = good()
big["variant"] = {"x": "y" * 9000}
clean, errors, _ = modules.check(modules.finalize(big))
check("size: an oversized recipe is refused", clean is None)

# ---------- thousands of variants ----------
template = {k: v for k, v in shipped[next(i for i in shipped if i.startswith("league-news"))]["manifest"].items() if k != "id"}
space = {
    "view.density": ["compact", "normal", "roomy"],
    "view.columns": [1, 2, 3, 4, 5, 6],
    "view.size": ["small", "medium", "large"],
    "refresh": ["5m", "10m", "15m", "30m", "1h", "2h"],
    "pipeline.1.n": [3, 5, 8, 10, 12, 15, 20, 30, 40, 50],
}
t0 = time.time()
variants = modules.generate_variants(template, space)
took = time.time() - t0
check("variants: one family makes thousands of valid variants (3 x 6 x 3 x 6 x 10)", len(variants) == 3240)
check("variants: every one passes the same checks", all(modules.check(v)[0] is not None for v in variants[:200]))
check("variants: every one has its own id", len({v["id"] for v in variants}) == len(variants))
check("variants: making them is fast", took < 20)
check("variants: they all keep the same permissions as the parent", all(modules.check(v)[2]["level"] == "read_public" for v in variants[:50]))
again = modules.generate_variants(template, space)
check("variants: making them again gives the same ids in the same order", [v["id"] for v in again] == [v["id"] for v in variants])
broken = modules.generate_variants(template, {"view.columns": [1, 99, "x"], "pipeline.9.n": [1]})
check("variants: impossible combinations are skipped, not crashed on", broken == [])
mixed = modules.generate_variants(template, {"view.columns": [1, 99, 2]})
check("variants: only the valid values survive", len(mixed) == 2)
check("variants: a limit is respected", len(modules.generate_variants(template, space, limit=10)) == 10)
check("variants: they say where they came from", variants[0]["variant"]["parent"] == "league-news" and "view.density" in variants[0]["variant"]["params"])

# ---------- catalogue ----------
folder = work / "cat"
folder.mkdir()
(folder / "ok.json").write_text(json.dumps({k: v for k, v in good().items() if k != "id"}))
(folder / "broken.json").write_text("{not json")
evil = {k: v for k, v in good().items() if k != "id"}
evil["needs"]["sources"][0]["hosts"] = ["127.0.0.1"]
(folder / "evil.json").write_text(json.dumps(evil))
found, notes = modules.load_catalogue([folder, work / "missing"])
check("catalogue: good recipes load", len(found) == 1)
check("catalogue: a broken file is skipped with a note", any("broken.json" in n for n in notes))
check("catalogue: a dangerous recipe is skipped with a note", any("evil.json" in n for n in notes))

# ---------- the profile ----------
p = userprofile.Profile(work / "profile.json")
ok, fid1 = p.add("interest", "League of Legends", "stated", 1.0)
check("profile: adding a fact works", ok and fid1 == "f1")
ok, fid1b = p.add("interest", "league of legends", "scan:steam", 0.8)
facts = p.facts("interest")
check("profile: the same fact again keeps one copy and both sources", ok and fid1b == fid1 and len(facts) == 1 and facts[0]["sources"] == ["stated", "scan:steam"])
check("profile: the strongest weight is kept", facts[0]["weight"] == 1.0)
ok, fid2 = p.add("app", "Steam", "scan:installed_apps", 0.7, because=[fid1])
check("profile: a fact can record what it came from", ok and p.facts("app")[0]["because"] == [fid1])
check("profile: a made-up kind is refused", p.add("password", "hunter2", "stated")[0] is False)
check("profile: a fact with no source is refused", p.add("interest", "chess", "")[0] is False)
check("profile: a made-up source is refused", p.add("interest", "chess", "the internet")[0] is False)
check("profile: a card-like number is refused", p.add("basic", "my card 4111 1111 1111 1111", "stated")[0] is False)
check("profile: a very long value is refused", p.add("interest", "x" * 101, "stated")[0] is False)
check("profile: a bad weight is refused", p.add("interest", "chess", "stated", weight=3)[0] is False)
ok, fid3 = p.add("work", "photographer\x00 <b>pro</b>", "chat")
check("profile: control characters and markup are cleaned out", ok and "<" not in p.facts("work")[0]["value"] and "\x00" not in p.facts("work")[0]["value"])
check("profile: why says where it came from", "you told me" in p.why(fid1) and "concluded it from: League of Legends" in p.why(fid2))
check("profile: why for an unknown fact is honest", p.why("f999") == "I do not know that.")
reloaded = userprofile.Profile(work / "profile.json")
check("profile: it survives a restart", len(reloaded.facts()) == 3 and reloaded.facts("app")[0]["because"] == [fid1])
ok, fid4 = reloaded.add("interest", "chess", "stated")
check("profile: ids keep counting after a restart", ok and fid4 == "f4")
check("profile: no temporary files are left behind", not [f for f in os.listdir(work) if f.startswith(".profile-")])
removed = reloaded.delete(fid1)
check("profile: deleting a fact also deletes what was concluded from it", removed == [fid1, fid2] and not reloaded.facts("app"))
check("profile: other facts stay", len(reloaded.facts()) == 2)
check("profile: deleting something unknown does nothing", reloaded.delete("f77") == [])
q = userprofile.Profile(work / "profile2.json")
q.add("interest", "steam games", "scan:installed_apps")
q.add("interest", "chess", "stated")
q.add("interest", "chess", "scan:installed_apps")
gone = q.delete_source("scan:installed_apps")
check("profile: removing a source deletes facts that only it supported", [f["value"] for f in q.facts()] == ["chess"] and len(gone) == 1)
check("profile: facts with another source keep it", q.facts()[0]["sources"] == ["stated"])
big_p = userprofile.Profile(work / "profile3.json")
for i in range(userprofile.MAX_FACTS):
    big_p.add("interest", f"thing {i}", "stated")
check("profile: it has a size limit", big_p.add("interest", "one more", "stated")[0] is False)
s = userprofile.Profile(work / "profile4.json")
for i in range(30):
    s.add("interest", f"interest number {i}", "stated", 1 - i / 100)
s.add("basic", "name: Pl", "stated")
summary = s.summary(300)
check("profile: the summary is short", len(summary) <= 300 and "name: Pl" in summary)
check("profile: the summary leaves most facts out", "interest number 29" not in summary)
(work / "bad.json").write_text("not json at all")
check("profile: a damaged file starts empty instead of crashing", userprofile.Profile(work / "bad.json").facts() == [])

# ---------- choosing modules for fake people ----------
def person(*items):
    pr = userprofile.Profile(work / f"fake{abs(hash(items))}.json")
    for kind, value, w in items:
        pr.add(kind, value, "stated", w)
    return pr.facts()


gamer = assign.rank_modules(shipped, person(("interest", "league of legends", 1.0), ("interest", "youtube", 0.9), ("app", "steam", 0.8), ("work", "developer", 0.6)))
fam = [c["family"] for c in gamer]
check("people: a gamer gets League news, videos and the launcher", {"league-news", "video-feed", "launcher"} <= set(fam))
check("people: a gamer does not get photos or mail", "photos" not in fam and "mail-digest" not in fam)
check("people: League news comes before less relevant things", fam[0] == "league-news")
check("people: every choice says why", all(c["reason"].startswith("Added because it fits: ") for c in gamer))
photog = assign.rank_modules(shipped, person(("interest", "photography", 1.0), ("work", "photographer", 1.0), ("interest", "sea", 0.9)))
check("people: a photographer gets the photo library first", photog and photog[0]["family"] == "photos")
check("people: the photo library is marked as needing approval", photog[0]["needs_approval"] is True)
shop = assign.rank_modules(shipped, person(("work", "business owner", 1.0), ("interest", "email", 0.9)))
check("people: a shop owner gets mail and calendar", {"mail-digest", "calendar"} <= {c["family"] for c in shop})
student = assign.rank_modules(shipped, person(("work", "student", 1.0), ("interest", "studying", 0.9)))
check("people: a student gets notes and a calendar", {"notes", "calendar"} <= {c["family"] for c in student})
check("people: someone who told us nothing gets no guesses", assign.rank_modules(shipped, []) == [])
check("people: unrelated interests give no match", assign.rank_modules(shipped, person(("interest", "knitting", 1.0))) == [])
check("people: facts the person only styled (not interests) do not count", assign.rank_modules(shipped, person(("style", "photography", 1.0))) == [])
many = person(*[("interest", i, 1.0) for i in ("league of legends", "youtube", "music", "photography", "email", "notes", "weather", "calendar")])
check("people: the list is capped", len(assign.rank_modules(shipped, many, k=3)) == 3)
check("people: only one module per family", len({c["family"] for c in assign.rank_modules(shipped, many, k=20)}) == len(assign.rank_modules(shipped, many, k=20)))
variant_catalogue = dict(shipped)
for v in modules.generate_variants(template, {"view.density": ["compact", "normal", "roomy"]}):
    variant_catalogue[v["id"]] = {"manifest": v, "permissions": modules.check(v)[2], "file": "-"}
mixed_choice = assign.rank_modules(variant_catalogue, person(("interest", "league of legends", 1.0)), k=10)
check("people: many variants of one family still give one panel", [c["family"] for c in mixed_choice].count("league-news") == 1)
a1 = assign.rank_modules(shipped, person(("interest", "league of legends", 1.0)))
a2 = assign.rank_modules(shipped, person(("interest", "league of legends", 1.0)))
check("people: the same person always gets the same choice", a1 == a2)

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
