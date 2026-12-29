"""The page Connect your brain: who does the thinking, the steps for each way, your keys, and the answers that an agent wrote for you."""

from __future__ import annotations

import html
import json
import re
import subprocess
from html.parser import HTMLParser
from pathlib import Path

import pytest
from ai import GOOD_AUDIT
from test_app import BAD, Page, alone, jobs_end  # noqa: F401  alone closes the internet for each test here

from brain import agent, approval, choice, claude, connect, db, keys, lanes, onboard, paths, teach

KEY = "fake-key-for-tests-"
SECOND = "2030-01-01T10:00:00+00:00"
HERE = str(paths.ROOT)
FORMS = {
    "/do/connect": {"way": "claude", "keys_too": "1"}, "/do/connect/first": {"smart": "groq", "fast": "nvidia"},
    "/do/connect/models": {"smart": "opus", "fast": "opus"}, "/do/connect/test-claude": {}, "/do/connect/test-muse": {}, "/do/ask/read": {"mark": "x"},
}  # fmt: skip


@pytest.fixture(autouse=True)
def apps(tmp_path, monkeypatch):
    """The real Applications folder of this Mac is never looked at."""
    monkeypatch.setattr(connect, "APPS", (str(tmp_path / "Applications"),))
    return tmp_path / "Applications"


@pytest.fixture
def page(me):
    return Page()


@pytest.fixture
def signed_in(monkeypatch):
    """Claude Code is on this Mac and you are signed in. The test can change both."""
    now = {"state": "in", "plan": "Team", "pays": False}
    monkeypatch.setattr(claude, "find", lambda: None if now["state"] == "missing" else Path("/somewhere/claude"))
    monkeypatch.setattr(claude, "status", lambda: dict(now))
    return now


def give(name, *numbers):
    """Saves invented keys, and gives back what must never be on a page."""
    p = lanes.plan()["providers"][name]
    for n in numbers or (1,):
        keys.save(p, f"{KEY}{name}-{n}", "a" * 32 if p.get("id_service") else "")
    return KEY


def refused(name):
    """The last test of the first key said no."""
    lanes._remember(name, False, f"{lanes.plan()['providers'][name]['models']['smart']['model']}: key refused.")


def section(text, name):
    return re.search(rf'<section class="card" id="{name}">(.*?)</section>', text, re.S)[1]


def card(text, name):
    return re.search(rf'<div class="card[^"]*"><header><h2>{name}</h2>.*?(?:</form>|You picked this)', text, re.S)[0]


def words(text):
    """What a person reads, without the code around it."""
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", text)).split())


class Look(HTMLParser):
    """Collects what a page must have: a label for each box, one place for each name, and safe links to other websites."""

    def __init__(self, text):
        super().__init__()
        self.inside, self.ids, self.copies, self.bare, self.links = 0, [], [], [], []
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        self.inside += tag == "label"
        self.ids += [a["id"]] if a.get("id") else []
        self.copies += [a["data-copy"]] if a.get("data-copy") else []
        if tag in ("input", "select", "textarea") and a.get("type") != "hidden" and not self.inside and not a.get("aria-label"):
            self.bare.append(a)
        if tag == "a" and str(a.get("href")).startswith("http"):
            self.links.append((a["href"], a.get("target"), a.get("rel")))

    def handle_endtag(self, tag):
        self.inside -= tag == "label"


# The three ways


def test_the_page_shows_three_ways_with_cost_and_limits(page):
    text = page.get("/connect").text
    assert re.findall(r'<div class="card[^"]*"><header><h2>(.+?)</h2>', text) == ["Free AI keys", "Claude", "Muse"]
    costs = {"Free AI keys": "free plans", "Claude": "The free Claude plan does not include Claude Code", "Muse": "A free plan with a limit"}
    for (name, cost), button in zip(costs.items(), ("Use free AI keys", "Use Claude", "Use Muse"), strict=True):
        said = words(card(text, name))
        assert all(x in said for x in ("Good for", "What it costs", "Limits", "Now", button, cost)), name
    assert "no email leaves without your yes" in text and "You did not pick yet" in text and "You picked this" not in text
    assert [n for n in ("keys", "claude", "muse") if "<details>" not in section(text, n)] == ["keys"]


def test_claude_and_muse_ask_you_first_and_say_where_your_words_go(page):
    text = page.get("/connect").text
    asks = {name: re.search(r'data-ask="([^"]+)"', card(text, name)) for name in ("Free AI keys", "Claude", "Muse")}
    assert asks["Free AI keys"] is None
    for name, company in (("Claude", "Anthropic"), ("Muse", "Meta")):
        ask = asks[name][1].lower()
        assert company.lower() in ask and "no command says yes to an email" in ask and ask.endswith("?")
        assert all(x in ask for x in ("your answers", "facts about brands", "emails", "replies", "notes that are not private"))


@pytest.mark.parametrize("way, name, tick", [
    ("claude", "Claude", ""), ("claude", "Claude", "1"), ("muse", "Muse", ""), ("muse", "Muse", "1"), ("keys", "Free AI keys", "1"),
])  # fmt: skip
def test_what_you_pick_is_saved_and_its_steps_are_open(page, way, name, tick):
    got = page.press("/do/connect", referer="/connect", way=way, keys_too=tick)
    now = choice.load()
    assert got.url.path == "/connect" and now.way == way and now.at and now.keys_too == (bool(tick) and way != "keys")
    assert ("Your free AI keys may be used too." in got.text) == now.keys_too and ("Your free AI keys are not used." in got.text) == (not now.uses_keys)
    assert "You picked this" in card(got.text, name) and got.text.count("You picked this") == 1 and "You did not pick yet" not in got.text
    assert [n for n in ("keys", "claude", "muse") if "<details>" not in section(got.text, n)] == [way]


def test_the_tick_can_change_later_and_the_day_of_your_pick_stays(page):
    page.press("/do/connect", way="muse", keys_too="1")
    choice.file().write_text(choice.file().read_text().replace(choice.load().at, SECOND))
    box = lambda: re.search(r'name="keys_too"[^>]*>', section(page.get("/connect").text, "muse"))[0]
    assert "checked" in box()
    assert "Your free AI keys are not used." in page.press("/do/connect", referer="/connect", way="muse").text and "checked" not in box()
    assert choice.load() == choice.Choice(way="muse", at=SECOND)
    page.press("/do/connect", way="claude")
    assert choice.load().at != SECOND


def test_the_tick_starts_so_that_nothing_new_is_asked(page):
    ticked = lambda name: "checked" in card(page.get("/connect").text, name)
    assert ticked("Muse") and not ticked("Claude")  # the free keys work now, and next to Claude they stay out until you say so
    choice.save(way="claude")
    assert not ticked("Muse")


def test_only_the_way_that_you_picked_shows_a_warning(page):
    looks = lambda: [re.search(r'<span class="tag (\w*)">', card(page.get("/connect").text, n))[1] for n in ("Free AI keys", "Claude", "Muse")]
    assert looks() == ["", "", ""]
    choice.save(way="claude")
    assert looks() == ["", "bad", ""]
    choice.save(way="muse")
    assert looks() == ["", "", "warn"]


def test_a_pick_without_a_day_is_still_your_pick(page):
    choice.file().write_text('{"way": "claude"}')
    text = page.get("/connect").text
    assert "You picked this" in card(text, "Claude") and "You did not pick yet" not in text  # the page must not say that no other AI is used


def test_wrong_picks_are_refused_in_words(page):
    before, no_way, no_service = choice.save(way="claude"), "Pick free AI keys, Claude or Muse.", "This service may not do this work."
    for path, data, said in (("", {"way": "robot"}, no_way), ("", {}, no_way), ("/first", {"smart": "nvidia"}, no_service), ("/first", {"fast": BAD}, no_service),
                             ("/models", {"smart": "robot", "fast": "haiku"}, "Pick a Claude model from the list.")):  # fmt: skip
        got = page.press(f"/do/connect{path}", referer="/connect", **data)
        assert said in got.text and BAD not in got.text and choice.load() == before, path


@pytest.mark.parametrize("path", FORMS)
def test_a_form_that_is_not_from_our_page_changes_nothing(page, conn, monkeypatch, path):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("A command was started."))
    monkeypatch.setattr(lanes, "test_claude", lambda: pytest.fail("Claude was asked."))
    approval.agent_wrote(conn, "Claude", "offer")
    for token in ("", "wrong"):
        assert page.press(path, token=token, **FORMS[path]).status_code == 403
    assert page.press(path, headers={"origin": "https://evil.example.com"}, **FORMS[path]).status_code == 403
    assert not choice.file().exists() and approval.to_read(conn) and not page.get("/busy").json()["working"]


# A damaged file


def test_a_damaged_file_asks_no_ai_until_you_pick_again(page, conn):
    give("groq")
    choice.file().write_text('{"way": "claude"')
    text = page.get("/connect").text
    assert f'<p class="notice bad" role="alert">{connect.BROKEN}</p>' in text and "You picked this" not in text and "You did not pick yet" not in text
    assert connect.view(conn)["orders"] == {"smart": [], "fast": []} and "Order now" not in text and text.count("Nobody can be asked") == 2
    assert "Pick again" in section(page.get("/setup").text, "ai") and connect.BROKEN in page.get("/").text
    ready = page.get("/welcome/ready").text
    assert "Pick again who does the thinking" in ready and "Ready, AI" not in ready and "The app cannot read what you picked. Pick again." in ready
    assert "cannot read what you picked" in page.press("/do/ai-key", referer="/connect", name="gemini", key=f"{KEY}x").text
    for path, data in (("/do/connect/first", {"smart": "groq"}), ("/do/connect/models", {"smart": "opus", "fast": "opus"})):
        assert "Pick free AI keys, Claude or Muse." in page.press(path, referer="/connect", **data).text and choice.load().way == ""
    page.press("/do/connect", way="keys")
    assert connect.view(conn)["orders"]["smart"] == ["Gemini", "Groq"]


# Your keys


def test_each_key_has_its_own_line_and_is_never_on_a_page(page, conn):
    secret = give("groq", 1, 2, 3)
    give("cloudflare")
    lanes._rest("groq:smart", 3000, "free limit reached")
    lanes._remember("groq#2", True, "It works.")
    lanes._remember("groq#3", False, "some-model: key refused.")
    text = page.get("/connect").text
    rows = re.findall(r'<div class="row full key">(.*?</form>.*?</form>)', section(text, "keys"), re.S)
    said = [words(r) for r in rows]
    assert [s[:5] for s in said] == ["Key 1", "Key 2", "Key 3", "Key 1"]
    assert re.search(r"Rests until \d\d:\d\d.*Free limit reached\.", said[0]) and "Works" in said[1]
    assert "Does not work" in said[2] and "some-model: key refused." in said[2] and "Saved, not tested" in said[3]
    assert 'aria-label="Test key 2 of Groq"' in rows[1] and "Remove key 2 of Groq from the Keychain?" in rows[1] and rows[1].count('name="n" value="2"') == 2
    assert "3 keys are the most for one service." in text and text.count("Paste one more key") == 1 and text.count("Paste the key<") == 6
    for path in ("/connect", "/welcome/ai", "/welcome/ready", "/setup", "/"):
        assert secret not in page.get(path).text and "a" * 32 not in page.get(path).text, path
    assert secret not in json.dumps(connect.view(conn), default=str)


def test_one_of_several_keys_is_tested_and_removed_alone(page, monkeypatch):
    p, asked = lanes.plan()["providers"]["groq"], []
    monkeypatch.setattr(lanes, "test", lambda name, n: asked.append((name, n)) or {"ok": n != 3, "say": "It rests.", "busy": False})
    press = lambda path, **data: words(page.press(path, referer="/connect", name="groq", **data).text)
    assert "Groq key saved in the Keychain. Now press Test." in press("/do/ai-key", key=f"{KEY}1")
    assert "Groq works." in press("/do/ai-test")
    assert "Groq key 2 saved in the Keychain. Now press Test." in press("/do/ai-key", key=f"{KEY}2")
    press("/do/ai-key", key=f"{KEY}3")
    assert "3 keys are the most" in press("/do/ai-key", key=f"{KEY}4")
    assert "Groq key 2 works." in press("/do/ai-test", n="2") and "Groq key 3: It rests." in press("/do/ai-test", n="3")
    assert asked == [("groq", 1), ("groq", 2), ("groq", 3)]
    lanes._remember("groq#2", True, "It works.")
    assert "The Groq key 2 is gone from the Keychain." in press("/do/ai-key/remove", n="2")
    assert keys.slots(p) == [1, 3] and keys.get(p, 3) == f"{KEY}3" and "groq#2" not in lanes._tests()
    assert "Groq has no key 2." in press("/do/ai-test", n="2") and len(asked) == 3
    for wrong in ("0", "4", "-1", "x"):
        for path in ("/do/ai-test", "/do/ai-key/remove"):
            assert page.press(path, name="groq", n=wrong).status_code == 422
    assert keys.slots(p) == [1, 3]


def test_get_a_key_leads_to_the_website_of_each_service(page):
    text = page.get("/connect").text
    links = re.findall(r'<a class="button" href="([^"]*)" target="_blank" rel="noopener noreferrer" aria-label="Get a key for [^"]+">Get a key</a>', text)
    assert links == [p["get"] for p in lanes.plan()["providers"].values()] and all(x.startswith(("https://", "http://127.0.0.1:")) for x in links)


@pytest.mark.parametrize("way, too, said", [
    ("keys", False, ""), ("claude", False, "you picked Claude only"), ("muse", False, "you picked Muse only"), ("claude", True, ""),
])  # fmt: skip
def test_a_new_key_says_when_it_is_not_used(page, way, too, said):
    choice.save(way=way, keys_too=too)
    got = page.press("/do/ai-key", referer="/connect", name="groq", key=f"{KEY}1").text
    assert "Now press Test." in got and ("It is not used now" in got) == bool(said) and said in got
    assert ("Your free AI keys are not used now" in section(got, "keys")) == bool(said)


def test_the_order_is_said_in_words(page, signed_in):
    order = lambda: [words(x) for x in re.findall(r'<p class="soft">(Order now: .*?|Nobody can be asked for this now\.)</p>', page.get("/connect").text)]
    assert order() == ["Nobody can be asked for this now."] * 2
    for name in ("groq", "gemini", "nvidia"):
        give(name)
    assert order() == ["Order now: Gemini, then Groq.", "Order now: Groq, then NVIDIA, then Gemini."]  # NVIDIA gets only website text
    got = page.press("/do/connect/first", referer="/connect", smart="groq", fast="nvidia").text
    assert "Smart work: Groq is asked first. Simple work: NVIDIA is asked first." in got
    assert order() == ["Order now: Groq, then Gemini.", "Order now: NVIDIA, then Groq, then Gemini."]
    assert '<option value="groq" selected>Groq</option>' in got and "Z.ai, no key yet" in got
    smart = re.search(r'<select name="smart"><option value="">Automatic.*?</select>', got, re.S)[0]
    assert "nvidia" not in smart and 'value="nvidia"' in got
    assert "Smart work: Z.ai has no key yet." in page.press("/do/connect/first", referer="/connect", smart="zai", fast="nvidia").text
    page.press("/do/connect/first", smart="groq", fast="nvidia")
    choice.save(way="claude", keys_too=True)
    assert order() == ["Order now: Claude, then Groq, then Gemini.", "Order now: Claude, then NVIDIA, then Groq, then Gemini."]
    assert "Groq is asked right after Claude." in page.press("/do/connect/first", smart="groq", referer="/connect").text
    choice.save(keys_too=False)
    assert order() == ["Order now: Claude."] * 2
    assert "It counts when your free AI keys are used again." in page.press("/do/connect/first", smart="groq", referer="/connect").text
    choice.save(way="muse")
    assert order() == ["Nobody can be asked for this now."] * 2
    assert "The app picks the order by itself." in page.press("/do/connect/first", referer="/connect").text and not any(choice.load().first.values())


@pytest.mark.parametrize("prepare, tag, say", [
    (lambda: None, "No key yet", "You have no key yet."),
    (lambda: give("nvidia"), "Only websites", "The key you have helps only with websites."),
    (lambda: give("groq"), "Not tested", "Saved, but not tested yet: Groq."),
    (lambda: (give("groq"), lanes._remember("groq", True, "It works.")), "Works", "Tested: Groq."),
    (lambda: (give("groq", 1, 2), refused("groq")), "Not tested", "Saved, but not tested yet: Groq."),
    (lambda: (give("groq", 1, 2), refused("groq"), lanes._remember("groq#2", True, "It works.")), "Works", "Tested: Groq."),
    (lambda: (give("groq"), refused("groq")), "Does not work now", "key refused."),
    (lambda: (give("groq"), lanes._remember("groq", False, f"{lanes.KEY_IS_GOOD} x: {lanes.BUSY}.")), "Busy now", "Groq: The key is good"),
    (lambda: (give("groq"), lanes._remember("groq", False, "small-one: model not found.")), "The test failed", "Groq: small-one: model not found."),
    (lambda: (give("groq"), lanes._rest("groq:smart", 3000, "key refused")), "Does not work now", "Groq rests until"),
])  # fmt: skip
def test_the_state_of_your_keys_in_one_line(page, prepare, tag, say):
    prepare()
    found = words(card(page.get("/connect").text, "Free AI keys"))
    assert found.startswith(f"Free AI keys {tag} ") and say in found


# Claude


@pytest.mark.parametrize("state, there, gone", [
    ("missing", ["Claude Code is not on this Mac.", claude.INSTALL, claude.SIGN_IN, "Look again"], ["Test Claude", claude.UPDATE]),
    ("out", ["Claude Code is not signed in.", claude.SIGN_IN, "Look again"], ["Test Claude", claude.UPDATE, claude.INSTALL]),
    ("odd", ["Claude Code did not say if you are signed in.", claude.UPDATE, claude.SIGN_IN, "Test Claude"], [claude.INSTALL]),
    ("in", ["You are signed in with your Team plan.", "Test Claude"], [claude.INSTALL, claude.SIGN_IN, claude.UPDATE, "Look again", "Still to do"]),
])  # fmt: skip
def test_only_the_open_steps_for_claude_are_shown(page, signed_in, state, there, gone):
    signed_in |= {"state": state} | ({} if state == "in" else {"plan": ""})
    choice.save(way="claude")
    said = words(section(page.get("/connect").text, "claude"))
    assert [x for x in there if x not in said] == [] and [x for x in gone if x in said] == []
    assert "never asks for your Claude password and never sees your sign-in" in said and "It cannot open a file or go online for this app." in said


def test_an_account_that_pays_for_each_use_is_warned(page, signed_in):
    warned = lambda: "each use costs money" in page.get("/connect").text
    assert not warned()
    signed_in |= {"plan": "", "pays": True}
    assert warned()


@pytest.mark.parametrize("where", ["/connect", "/welcome/ai"])
def test_the_test_button_asks_claude_and_the_page_shows_the_answer(page, conn, signed_in, monkeypatch, where):
    choice.save(way="claude")

    def test(ok, say):
        lanes._remember(lanes.CLAUDE, ok, say)
        return {"ok": ok, "say": say, "models": ["claude-sonnet-9", "claude-haiku-9"]}

    monkeypatch.setattr(lanes, "test_claude", lambda: test(True, "It works."))
    got = page.work("/do/connect/test-claude", referer=where)
    assert "Claude works, with claude-sonnet-9 and claude-haiku-9." in got and "Works" in card(got, "Claude")
    monkeypatch.setattr(lanes, "test_claude", lambda: test(False, "opus: this Claude model is not in your plan."))
    got = page.work("/do/connect/test-claude", referer=where)
    assert "Claude does not work now. opus: this Claude model is not in your plan." in got and "The test failed" in card(got, "Claude")


def test_a_full_plan_says_when_claude_works_again(page, signed_in):
    choice.save(way="claude")
    lanes._rest(f"{lanes.CLAUDE}:smart", 3000, "the limit of your Claude plan is reached, it opens again at 3pm")
    said = words(card(page.get("/connect").text, "Claude"))
    assert "Rests until " in said and "The limit of your Claude plan is reached, it opens again at 3pm." in said


def test_an_old_test_does_not_count_after_you_signed_in_or_out(page, signed_in, monkeypatch):
    choice.save(way="claude")
    state = lambda: words(card(page.get("/connect").text, "Claude"))
    lanes._remember(lanes.CLAUDE, False, f"sonnet: {claude.WHY['signed out']}.")
    assert "Not tested" in state() and lanes.claude_row()["test"] is None
    lanes._remember(lanes.CLAUDE, True, "It works.")
    assert "Works" in state()
    signed_in |= {"state": "out"}
    assert "Not signed in" in state() and not lanes.claude_row()["writes"]
    monkeypatch.setattr(claude, "status", lambda: pytest.fail("Only this page starts Claude Code."))
    for path in ("/setup", "/"):  # these pages know it too
        assert "Claude Code is not signed in" in page.get(path).text, path


def test_a_new_model_makes_the_old_test_count_no_more(page, signed_in):
    lanes._remember(lanes.CLAUDE, True, "It works.")
    page.press("/do/connect/models", smart="sonnet", fast="haiku")
    assert lanes.claude_row()["test"]  # nothing changed
    got = page.press("/do/connect/models", referer="/connect", smart="opus", fast="haiku").text
    assert "Claude uses Opus for smart work and Haiku for simple work." in got and choice.load().models == {"smart": "opus", "fast": "haiku"}
    assert lanes.claude_row()["test"] is None and '<option value="opus" selected>' in got


# Muse


def test_the_steps_for_muse_come_in_the_right_order(page, apps):
    choice.save(way="muse")
    text = section(page.get("/connect").text, "muse")
    steps = [words(x) for x in re.findall(r"<li>(.*?)</li>", text, re.S)]
    wanted = ("Get the Muse app", "Test the commands", "Allowed folders", "Run commands", "Blocked apps", "Copy the text for Muse")
    assert [next(n for n, s in enumerate(steps) if x in s) for x in wanted] == list(range(len(wanted)))
    assert f"add this folder. {HERE} Copy the folder" in steps[2] and f"Do not add the folder with your private data, {paths.home()}." in steps[2]
    assert "asks you before each action" in steps[3] and "Muse cannot click in this window" in steps[4]
    assert "No agent was here yet." in text and "The buttons in this app cannot use Muse." in text and "We did not test this with a real Muse account." in text
    assert "The Muse app is not in the Applications folder" in text
    (apps / "Muse.app").mkdir(parents=True)
    assert "The Muse app is on this Mac. It did not use a command here yet." in page.get("/connect").text


@pytest.mark.parametrize("answer, said, kind", [
    ('{"ok": true, "connected": true}', "The commands work, and an AI agent may use them.", "ok"),
    ('{"ok": true, "connected": false}', "The commands work, but you have not let an AI agent work here yet. Press Use Muse first.", "warn"),
    ('{"ok": false, "say": "The app is busy with its data now."}', "The commands do not work now. The app is busy with its data now.", "bad"),
    ('{"ok": false}', "The commands do not work now. Try again in a moment.", "bad"),
    ("[]", "The commands do not work now. Try again in a moment.", "bad"),
    ("\n  The app is not installed in this folder yet.\nMore words", "The commands do not work now. The app is not installed in this folder yet.", "bad"),
    ("", "The commands do not work now.", "bad"),
    (subprocess.TimeoutExpired("x", 1), "The commands did not answer in time.", "bad"),
    (FileNotFoundError("x"), "The file sales-sq in the app folder cannot be started.", "bad"),
])  # fmt: skip
def test_the_test_of_the_commands_in_plain_words(page, conn, monkeypatch, answer, said, kind):
    started = []

    def run(command, **more):
        started.append((command, more))
        db.note(conn, agent.SEEN, '{"who": "Muse", "command": "status", "at": "2031-01-01T10:00:00+00:00"}')  # the real command does that
        if isinstance(answer, Exception):
            raise answer
        return subprocess.CompletedProcess(command, 0, answer, "")

    monkeypatch.setattr(subprocess, "run", run)
    got = page.press("/do/connect/test-muse", referer="/connect")
    assert re.search(rf'<p class="notice {kind}" role="\w+">{re.escape(said)}', got.text), said
    (command, more), = started
    assert command == [f"{HERE}/sales-sq", "agent", "status"] and more["timeout"] <= 60 and more["env"]["BRAIN_HOME"] == str(paths.home())
    assert "No agent was here yet." in got.text  # our own test is no visit


def test_the_last_visit_is_said_and_a_damaged_note_is_none(page, conn, monkeypatch):
    monkeypatch.setattr(connect.clock, "today", lambda: "2030-01-01")
    note = lambda **new: db.note(conn, agent.SEEN, json.dumps({"who": "Muse", "command": "status", "at": SECOND} | new))
    said = lambda: words(section(page.get("/connect").text, "muse"))
    note()
    assert "Muse was here today at 10:00." in said() and "Was here" in card(page.get("/connect").text, "Muse")
    note(who="AI agent", at="2029-12-20T09:05:00+00:00")
    assert "An AI agent was here on 2029-12-20 at 09:05." in said()
    note(who="Claude")
    text = page.get("/connect").text
    assert "Claude was here today at 10:00." in words(section(text, "claude")) and "Was here" not in card(text, "Muse")
    for broken in ("{", "[]", '"x"', '{"who": "Muse"}', '{"who": "Muse", "command": "status", "at": "soon"}'):
        db.note(conn, agent.SEEN, broken)
        assert "No agent was here yet." in said(), broken


# The texts to copy


def test_the_texts_to_copy_hold_the_real_folder(page):
    look, text = Look(page.get("/connect").text), page.get("/connect").text
    assert {"claude-prompt", "claude-start", "claude-app", "muse-prompt", "muse-folder"} <= set(look.copies) <= set(look.ids)
    copied = {n: html.unescape(re.search(rf'<pre class="code" id="{n}">(.*?)</pre>', text, re.S)[1]) for n in look.copies}
    assert all(HERE in copied[n] for n in ("claude-prompt", "claude-start", "claude-app", "muse-prompt", "muse-folder"))
    assert "{{" not in "".join(copied.values())
    assert "./sales-sq agent status" in copied["claude-prompt"] and "./sales-sq agent status" in copied["muse-prompt"]
    server = json.loads(copied["claude-app"])["mcpServers"]["sales-sq"]
    assert server == {"command": f"{HERE}/sales-sq", "args": ["mcp"], "env": {"BRAIN_HOME": str(paths.home())}} and Path(server["command"]).is_file()


def test_the_config_and_the_line_for_terminal_fit_your_folders(monkeypatch, tmp_path):
    monkeypatch.setattr(paths, "ROOT", tmp_path / "Mira's apps")
    assert connect._start().startswith(f"cd '{tmp_path}/Mira'\"'\"'s apps' && BRAIN_HOME=") and connect._start().endswith("/home ~/.local/bin/claude")
    monkeypatch.setenv("BRAIN_HOME", str(Path.home() / "Perimystic-Sales-SQ-Data"))  # the usual one. Nothing is opened there
    assert connect._start().endswith("s apps' && ~/.local/bin/claude")
    monkeypatch.delenv("BRAIN_HOME")
    assert "env" not in json.loads(connect._app_config())["mcpServers"]["sales-sq"]


def test_a_missing_text_is_empty_and_no_error(page, monkeypatch, tmp_path):
    monkeypatch.setattr(connect, "TEXTS", tmp_path)
    (tmp_path / "claude-prompt.md").write_bytes(b"\xff\xfe\x00")
    assert '<pre class="code" id="muse-prompt"></pre>' in (text := page.get("/connect").text) and '<pre class="code" id="claude-prompt"></pre>' in text


# Answers that an agent wrote


def unread(text):
    found = re.search(r'<section class="card" id="unread">.*?</section>', text, re.S)
    return found and words(found[0])


def test_you_read_what_an_agent_wrote_before_any_yes(page, conn, draft):
    press = lambda mark: page.press("/do/ask/read", referer="/ask", mark=mark)
    assert unread(page.get("/ask").text) is None and "Claude wrote" not in page.get("/ask").text
    for name in ("offer", "voice"):
        approval.agent_wrote(conn, "Claude", name)
    text = page.get("/ask").text
    assert "Claude wrote these answers: Your offer, Voice. Read them here. Change what is wrong. Until then no email gets a yes." in unread(text)
    box = re.search(r'id="unread">.*?</section>', text, re.S)[0]  # the answers stand in the box itself, and nothing hides it
    marked = [words(x) for x in re.findall(r"<li>(.*?)</li>", box, re.S) if "Claude wrote this" in x]
    assert [m.partition(" Claude")[0] for m in marked] == ["Your offer", "Voice"] and "<details" not in text[text.index("<main") : text.index('id="unread"')]
    assert "wrote answers for your Brain" in approval.problem(conn, draft)

    old = re.search(r'name="mark" value="([^"]+)"', text)[1]
    onboard.change(offer="We plan short films for shops.")
    for wrong in (old, "", "x"):
        got = press(wrong)
        assert "The answers changed since you opened the page. Read them again." in got.text and unread(got.text) and approval.to_read(conn)
    got = press(re.search(r'name="mark" value="([^"]+)"', got.text)[1])
    assert got.url.path == "/ask" and "These answers do not stop your yes any more." in got.text
    assert unread(got.text) is None and approval.to_read(conn) == {} and approval.problem(conn, draft) == ""


def test_a_damaged_note_about_the_answers_says_that_you_read_all(page, conn, draft):
    db.note(conn, approval.AGENT_WROTE, "{")
    text = page.get("/ask").text
    assert "An AI agent wrote some of these answers, and the app does not know which ones. Read all of them below." in unread(text)
    assert "wrote this" not in text and '<details id="answers" open>' in text and approval.problem(conn, draft)
    page.press("/do/ask/read", mark=re.search(r'name="mark" value="([^"]+)"', text)[1])
    assert unread(page.get("/ask").text) is None and approval.problem(conn, draft) == ""


def test_your_own_answer_needs_no_reading(page, conn):
    approval.agent_wrote(conn, "Muse", "offer")
    page.press("/do/ask/questions/offer", referer="/ask/questions/offer", offer="We plan short films.", go="next")
    assert approval.to_read(conn) == {} and unread(page.get("/ask").text) is None


def test_the_first_thing_to_do_today_is_to_read_them(page, conn):
    first = lambda: words(re.search(r'<section class="card next" id="next">.*?</section>', page.get("/").text, re.S)[0])
    assert "Read the answers" not in first()
    approval.agent_wrote(conn, "Claude", "offer")
    assert "Read the answers that Claude wrote Until then no email gets a yes." in first() and 'class="button main" href="/ask">Read the answers' in page.get("/").text
    db.note(conn, "paused", "You stopped it.")
    assert "Email is stopped You stopped it." in first() and "Read the answers that Claude wrote" in page.get("/").text  # a stop comes before all
    db.note(conn, "paused", "")
    approval.agent_wrote(conn, "AI agent", "voice")
    assert "Read the answers that an AI agent wrote" in first() and "An AI agent wrote these answers:" in unread(page.get("/ask").text)


def test_reading_and_connecting_work_before_the_first_questions_are_done(conn):
    page = Page()
    assert page.get("/").url.path == "/welcome" and 'href="/connect"' in page.get("/welcome").text
    assert "Set up is not finished" not in (got := page.get("/connect")).text and got.url.path == "/connect"
    page.press("/do/connect", way="claude")
    teach.take(conn, "offer", {"offer": "We plan short films."})
    approval.agent_wrote(conn, "Claude", "offer")
    text = page.get("/ask").text
    assert "Claude wrote these answers: Your offer." in unread(text)
    page.press("/do/ask/read", mark=re.search(r'name="mark" value="([^"]+)"', text)[1])
    assert approval.to_read(conn) == {}


# The other pages


def test_question_twelve_shows_the_same_ways_and_steps(page, signed_in):
    text = page.get("/welcome/ai").text
    assert "<h1>Who should do the thinking?</h1>" in text and '<body class="alone roomy"' in text and "roomy" not in page.get("/welcome/voice").text
    cards = lambda t: re.search(r'<div class="ways">.*?</form></div>\n</div>', t, re.S)[0]
    token = lambda t: re.sub(r'name="form_token" value="[^"]+"', "", t)
    assert token(cards(text)) == token(cards(page.get("/connect").text))
    assert all(section(text, n) for n in ("keys", "claude", "muse", "agents")) and "Skip for now" not in section(text, "keys")
    got = page.press("/do/connect", referer="/welcome/ai", way="claude")
    assert got.url.path == "/welcome/ai" and "You picked Claude." in got.text and choice.load().way == "claude"
    assert "The app then makes simple texts" in text or "If you skip this:" in text


@pytest.mark.parametrize("pick, saved, said", [
    ({}, (), ""), ({}, ("groq",), "Free AI keys: Groq"), ({"way": "keys"}, (), "Free AI keys, but there is no key yet"),
    ({"way": "claude"}, ("groq",), "Claude"), ({"way": "claude", "keys_too": True}, ("groq", "gemini"), "Claude, and your free AI keys: Gemini, Groq"),
    ({"way": "muse", "keys_too": True}, (), "Muse"),
])  # fmt: skip
def test_the_summary_names_who_you_picked(page, pick, saved, said):
    if pick:
        choice.save(**pick)
    for name in saved:
        give(name)
    text = page.get("/welcome/ready").text
    row = next(x for x in re.findall(r"<li>(.*?)</li>", text, re.S) if "/welcome/ai" in x)
    assert words(row) == f"Connect your brain {said or 'Nothing yet'} Change"


def step(page):
    """(is it done, what is said) of the step Connect your brain on the page Set up."""
    row = next(x for x in re.findall(r"<li>(.*?)</li>", page.get("/setup").text, re.S) if ">Connect your brain</a>" in x)
    assert 'href="/connect"' in row
    return "mark yes" in row, words(row)


def test_set_up_shows_your_pick_and_when_the_step_is_done(page, conn, signed_in):
    assert not step(page)[0] and "Without an AI the Writer makes simple texts without your voice" in step(page)[1]
    give("nvidia")
    assert not step(page)[0] and "helps only with websites" in step(page)[1]
    choice.save(way="claude")
    assert step(page)[0]
    part = section(page.get("/setup").text, "ai")
    assert "<strong>Claude</strong>" in part and "Press Test Claude." in part and '<a class="button" href="/connect">Connect your brain</a>' in part
    assert "free AI keys may help too" not in part
    signed_in |= {"state": "missing"}
    assert not step(page)[0] and "Claude Code is not on this Mac." in step(page)[1] and "Connect your brain" in page.get("/").text
    choice.save(way="muse")
    assert not step(page)[0] and "The Muse app is not in the Applications folder" in step(page)[1]
    for who, done in (("Claude", False), ("Muse", True), ("AI agent", True)):
        db.note(conn, agent.SEEN, json.dumps({"who": who, "command": "status", "at": SECOND}))
        assert step(page)[0] == done, who


def test_other_pages_do_not_start_claude(page, monkeypatch, signed_in):
    monkeypatch.setattr(claude, "status", lambda: pytest.fail("Claude Code was started."))
    choice.save(way="claude")
    for path in ("/", "/setup", "/welcome/ready", "/ask", "/welcome/voice"):
        assert page.get(path).status_code == 200


@pytest.mark.parametrize("wrote, read, same", [
    ("claude/claude-sonnet-9", "claude/claude-sonnet-9", True), ("Claude", "claude/claude-sonnet-9", True), ("Muse", "Muse", True),
    ("groq/some-model", "groq/some-model", True), ("groq/some-model", "gemini/some-model", False), ("simple text", "claude/claude-sonnet-9", False),
    ("Muse", "Claude", False), ("", "", False),
])  # fmt: skip
def test_the_page_says_when_one_ai_wrote_and_read_a_text(page, conn, draft, wrote, read, same):
    conn.execute("UPDATE drafts SET made_by=?, audit_json=?", (wrote, json.dumps({"ai": GOOD_AUDIT | {"model": read}})))
    assert ("The same AI wrote and read this text, so read it with extra care." in page.get("/writer").text) == same


def test_all_data_on_these_pages_is_escaped(page, conn, signed_in, monkeypatch, tmp_path):
    monkeypatch.setattr(connect, "TEXTS", tmp_path)
    for name in ("claude", "muse"):
        (tmp_path / f"{name}-prompt.md").write_text(f"{BAD} {{{{folder}}}}")
    give("groq")
    signed_in |= {"plan": BAD}
    lanes._remember("groq", False, BAD)
    lanes._remember(lanes.CLAUDE, False, BAD)
    approval.agent_wrote(conn, BAD, "offer")
    for way in ("keys", "claude", "muse"):
        choice.save(way=way)
        for who in (BAD, "Claude"):
            db.note(conn, agent.SEEN, json.dumps({"who": who, "command": BAD, "at": SECOND}))
            for path in ("/connect", "/welcome/ai", "/welcome/ready", "/setup", "/ask", "/ask?q=offer", "/ask/questions/offer", "/"):
                got = page.get(path)
                assert got.status_code == 200 and BAD not in got.text, (way, path)
    assert "&lt;script&gt;" in page.get("/connect").text


@pytest.mark.parametrize("path", ["/connect", "/welcome/ai", "/ask", "/setup"])
def test_each_box_has_a_label_and_no_code_is_inside_the_page(page, conn, signed_in, path):
    approval.agent_wrote(conn, "Claude", "offer")
    give("groq", 1, 2)
    signed_in |= {"state": "missing"}
    for way in ("keys", "claude", "muse"):
        choice.save(way=way)
        text = page.get(path).text
        look = Look(text)
        assert look.bare == [] and len(look.ids) == len(set(look.ids)) and set(look.copies) <= set(look.ids)
        assert not re.search(r"<script(?! src=)|\son\w+=|\sstyle=", text) and not re.search("[\u2012-\u2015]", text)
        assert all(target == "_blank" and rel == "noopener noreferrer" for _, target, rel in look.links)


def test_the_page_gets_no_name_and_no_address_of_yours(conn, me, signed_in):
    found = json.dumps(connect.view(conn), default=str)
    assert [x for x in (me.owner_name, me.brand_name, *(a.address for a in me.accounts)) if x in found] == []


# The line for Terminal, and pages that stay open --------------------------------------------------------------------------


@pytest.mark.parametrize("at, line", [
    (None, "~/.local/bin/claude auth login"), (Path.home() / ".local/bin/claude", "~/.local/bin/claude auth login"),
    (Path("/opt/homebrew/bin/claude"), "/opt/homebrew/bin/claude auth login"), (Path("/my apps/claude"), "'/my apps/claude' auth login"),
])  # fmt: skip
def test_the_line_for_terminal_has_the_whole_path(monkeypatch, at, line):
    monkeypatch.setattr(claude, "find", lambda: at)
    assert connect._claude_line() == line


def test_the_test_of_the_commands_does_not_look_like_claude(conn, monkeypatch):
    monkeypatch.setenv("CLAUDECODE", "1")
    given = {}

    def run(words, env, **more):
        given.update(env)
        return subprocess.CompletedProcess(words, 0, '{"ok": true, "connected": true}', "")

    monkeypatch.setattr(connect.subprocess, "run", run)
    assert connect.test_commands(conn)[1] == "ok" and "CLAUDECODE" not in given and given["BRAIN_HOME"]


def form(text, action):
    """The form as it stands on the page: every box with its value."""
    part = re.search(rf'<form[^>]*action="{action}".*?</form>', text, re.S)[0]
    out = {}
    for tag, attrs, inside in re.findall(r"<(input|textarea|select)([^>]*)>(?:(.*?)</\1>)?", part, re.S):
        name = re.search(r'name="([^"]+)"', attrs)
        if not name or 'type="checkbox"' in attrs and " checked" not in attrs or name[1] == "form_token":
            continue
        value = re.search(r'value="([^"]*)"', attrs) if tag == "input" else re.search(r'value="([^"]*)" selected', inside) if tag == "select" else [0, inside]
        out[name[1]] = html.unescape(value[1] if value else "").removeprefix("\n")
    return out


def writes(**given):
    out = agent.do("answer", given, "Claude")
    assert out["ok"], out


@pytest.fixture
def claude_may(page):
    choice.save(way="claude")
    return page


def test_an_open_set_up_page_puts_no_old_answer_back(claude_may, me):
    page, old = claude_may, form(claude_may.get("/setup").text, "/do/profile")
    assert old["offer"] == me.offer and old["was"]
    writes(question="offer", boxes={"offer": "We film one short product video."})
    writes(question="rules", boxes={"rules": [*me.rules, "Never write to schools."]})
    page.press("/do/profile", referer="/setup", **old | {"voice": "Calm."})
    now = profile_now()
    assert now.voice == "Calm." and now.offer == "We film one short product video." and "Never write to schools." in now.rules


def test_when_both_changed_one_answer_you_decide(claude_may, me):
    page, old = claude_may, form(claude_may.get("/setup").text, "/do/profile")
    writes(question="offer", boxes={"offer": "We film one short product video."})
    writes(question="voice", boxes={"voice": "Loud."})
    got = page.press("/do/profile", referer="/setup", **old | {"offer": "My own offer."})
    assert "What do you offer in a first email?" in words(got.text) and "nothing was saved" in got.text and profile_now().offer != "My own offer."
    again = form(got.text, "/do/profile")
    assert again["offer"] == "My own offer." and again["voice"] == "Loud."  # your words, and the new ones where you wrote nothing
    page.press("/do/profile", referer="/setup", **again)
    assert profile_now().offer == "My own offer." and profile_now().voice == "Loud."


def profile_now():
    return onboard.profile.load()


@pytest.mark.parametrize("path, action", [("/ask/questions/offer", "/do/ask/questions/offer"), ("/welcome/offer", "/do/welcome/offer")])
def test_an_open_question_puts_no_old_answer_back_and_is_not_read(claude_may, conn, me, path, action):
    page, old = claude_may, form(claude_may.get(path).text, action)
    writes(question="offer", boxes={"offer": "We film one short product video."})
    got = page.press(action, referer=path, go="next", **old)
    assert "changed while the page was open" in got.text and "We film one short product video." in got.text
    assert profile_now().offer == "We film one short product video." and approval.to_read(conn)["names"] == ["offer"]
    page.press(action, referer=path, go="next", **form(got.text, action))  # now you saw it
    assert profile_now().offer == "We film one short product video."


def test_open_meet_options_keep_the_link_of_the_agent(claude_may, me):
    page, old = claude_may, form(claude_may.get("/meet/options").text, "/do/meet/options")
    writes(question="call", boxes={"booking_link": "https://studio.example.com/call"})
    both = page.press("/do/meet/options", referer="/meet/options", **old | {"booking_link": "https://studio.example.com/mine"})
    assert "nothing was saved" in both.text and profile_now().meet.booking_link.endswith("/call")
    page.press("/do/meet/options", referer="/meet/options", **old | {"joins": "Sam Sample"})
    assert profile_now().meet.booking_link.endswith("/call") and profile_now().meet.joins == "Sam Sample"


# The gate for answers that nobody read ------------------------------------------------------------------------------------


def test_the_words_from_before_stand_next_to_the_new_ones(claude_may, me):
    writes(question="offer", boxes={"offer": "We film one short product video."})
    text = words(claude_may.get("/ask").text)
    assert "Before:" in text and me.offer in text


def test_an_answer_that_was_not_on_the_page_is_never_read(claude_may, conn, me, monkeypatch):
    """An agent writes at the worst moment: while the page is made, and while you save your own answer."""
    writes(question="voice", boxes={"voice": "Calm."})
    real, told = teach.learned, []

    def slow(*given):
        out = real(*given)
        if not told:
            told.append(1)
            writes(question="why", boxes={"why_us": "An unseen claim."})
        return out

    monkeypatch.setattr(teach, "learned", slow)
    text = claude_may.get("/ask").text
    claude_may.press("/do/ask/read", referer="/ask", mark=re.search(r'name="mark" value="(\w+)"', text)[1])
    assert "unseen" not in text and "why" in approval.to_read(conn)["names"]


def test_every_text_about_agents_names_the_messages(page):
    html = page.get("/connect").text
    root = Path(__file__).resolve().parents[1]
    for text in (html, *((root / name).read_text(encoding="utf-8") for name in ("CONNECT-CLAUDE.md", "CONNECT-MUSE.md"))):
        assert "write short messages for Instagram and LinkedIn" in text and "say yes to an email or a message" in text
    assert "Then the Sender sends the emails with your yes by itself" in html and "change it and send it" not in html
    for name in ("claude", "muse"):
        text = (root / "connect" / f"{name}-prompt.md").read_text(encoding="utf-8")
        assert "- say yes to a message for Instagram or LinkedIn, or send one" in text
        ask = connect.ABOUT[name]["ask"]
        assert "their size and followers, emails, messages, replies" in ask and "an email or a message." in ask
