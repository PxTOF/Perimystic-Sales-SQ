"""The guides say what the app really does: the same questions, buttons, links and limits."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from brain import PORT, agent, app, call, claude, gate, joiner, keys, lanes, onboard, profile, sender, share, teach

ROOT = Path(__file__).resolve().parents[1]
DOCS = ["README.md", "INSTALL.md", "SETUP.md", "PRIVACY.md", "SECURITY.md", "CONNECT-CLAUDE.md", "CONNECT-MUSE.md"]
FOR_AGENTS = ["AGENTS.md", "CLAUDE.md", "connect/claude-prompt.md", "connect/muse-prompt.md"]
TEXTS = [*DOCS, *FOR_AGENTS, *(str(p.relative_to(ROOT)) for folder in ("prompts", "starter") for p in sorted((ROOT / folder).rglob("*.md")))]
read = lambda name: (ROOT / name).read_text(encoding="utf-8")
heads = lambda text: [re.sub(r"[^a-z0-9 -]", "", h.lower()).replace(" ", "-") for h in re.findall(r"^#+ (.+)$", text, re.M)]


def test_the_guide_has_each_question_word_for_word_and_in_order():
    me = profile.Profile(brand_name="Paper Boat Films", owner_name="Robin")
    rows = re.findall(r"^\| (\d+) \| \*\*(.+?)\*\* \|.*\| (Yes|No) \|$", read("SETUP.md"), re.M)
    assert rows == [(str(n), onboard.said(s.ask, me), "Yes" if s.skip else "No") for n, s in enumerate(onboard.STEPS, 1)]


def test_each_button_in_the_guides_is_in_the_app():
    pages = "".join(p.read_text(encoding="utf-8") for p in (ROOT / "src/brain/templates").glob("*.html"))
    for words in ("Skip for now", "Get a key", "Save key", "Test", "Remove key", "Write a sample email", "Change", "See the short summary", "Good fit",
                  "Let Scout read the website", "Not a fit", "Never contact", "Write a first email", "Yes, this exact text", "Later, put it aside", "No, do not send it", "Copy the message", "Start sending",
                  "Stop all email", "Open email again", "Draft an answer", "Write a short answer with AI", "What you told me", "See how it writes", "Ask the Auditor", "Delete this person's data",
                  "Connect your brain", "Use Claude", "Use Muse", "Test Claude", "Test the commands", "Copy the text for Claude", "Copy the text for the Claude app",
                  "Copy the text for Muse", "I read them, they are right", "Ask", "Save the answer", "Only for me, never show it to an AI", "Answer the next question",
                  "See and change your answers", "Start the call helper", "I told them", "Start listening", "Yes, I will say this", "I said it", "End the call", "Save the note",
                  "Finished calls", "Delete this call", "You decide this", "Settings", "Send the assistant into the call", "Get the parts", "Sign in", "I signed in", "Sign it out",
                  "Mute it", "Let it talk", "Stop talking now", "I take over", "Leave the call", "Say this for me", "Yes, say this", "Tell your Brain the answer", "Still open", "Look at the notes", "Read its first words",
                  "Its parts and its Google account", "Or use the helper next to the call, for Zoom, Teams or the phone", "Start finding clients", "Add these brands", "What else waits",
                  "Yes, send", "Edit", "Do not send", "Yes, I send it myself", "I sent it myself", "Share usage", "Switch sharing off",
                  "Suggest some with AI", "Find answers in it with AI", "Paste a text about your company", "Other ways to ask this", "Extra answers only for this call", "Try it: what would it say?",
                  "Tell your Brain what they asked", "Save this as my answer", "Not now"):  # fmt: skip
        assert words in pages and f"**{words}" in "".join(map(read, DOCS)), words


def test_the_guides_do_not_promise_what_only_an_ai_does():
    guide = read("SETUP.md")
    for n in (7, 9):
        assert re.search(rf"^\| {n} \|.*only with an AI\.", guide, re.M)
    assert "Needs a change" in guide and '"Needs a change"' in (ROOT / "src/brain/onboard.py").read_text(encoding="utf-8")
    assert "your own rules work only with an AI." in read("README.md")


def test_the_guides_do_not_say_that_the_price_check_sees_all():
    for name in ("README.md", "SETUP.md"):
        assert "can miss" in read(name) and not re.search(r"no email with a price|An email with a price gets no yes", read(name)), name


def test_the_numbers_in_the_guides_are_those_of_the_app():
    me, guide = profile.Profile(), read("SETUP.md")
    assert f"from {me.opens}:00 to {me.closes}:00" in guide and f"{me.daily_total} in all" in guide
    assert sender.days_text(me.weekdays) == "Monday to Friday" and "from Monday to Friday" in guide
    assert f"{me.followup_days[0]} days and {me.followup_days[1]} days after" in guide and f"at most {profile.Account('a').daily_limit} emails" in guide
    assert [round(s / 60) for s in sender.GAP] == [3, 7] and "3 to 7 minutes" in guide and f"127.0.0.1:{PORT}" in read("README.md")


def test_which_key_helps_with_what():
    plan, table = lanes.plan(), dict()
    for names, *does in re.findall(r"^\| ([^|]+) \| (Yes|No) \| (Yes|No) \| (Yes|No) \|$", read("SETUP.md"), re.M):
        table |= {n: tuple(x == "Yes" for x in does) for n in names.split(", ")}
    helps = lambda task, name, p: name in plan["routes"][plan["tasks"][task][0]] and (plan["tasks"][task][1] == "public" or p["client"])
    assert table == {p["label"]: tuple(helps(task, n, p) for task in ("read_site", "write_email", "live_answer")) for n, p in plan["providers"].items()}
    assert plan["tasks"]["pick_answer"] == plan["tasks"]["live_answer"]  # one column stands for both


@pytest.mark.parametrize("name", [*DOCS, *FOR_AGENTS, "install.sh", "sales-sq", "Start.command", "Install.command"])
def test_nothing_says_that_the_app_opens_in_a_browser(name):
    text = read(name)
    assert not re.search(r"""\bopen ["']?(\$\{?URL|http)""", text)
    for said in re.split(r"[.\n]", text):  # only links to other websites open there
        assert not re.search(r"\bopen.*\bbrowser", said, re.I) or re.search(r"\blinks?\b|\bnot\b", said, re.I), said


def test_the_guides_show_the_mac_app_and_each_install_step():
    guide, steps = read("INSTALL.md"), re.findall(r"Step (\d+) of (\d+)", read("install.sh"))
    assert "`xcode-select --install`" in guide and "**Perimystic Sales SQ.app**" in guide
    assert "opens in its own Mac app window" in read("README.md")
    last = re.search(r"from step 1 to step (\d+)", guide)[1]
    assert steps == [(str(n), last) for n in range(1, int(last) + 1)]


@pytest.mark.parametrize("name", [*DOCS, *FOR_AGENTS])
def test_links_and_signs(name):
    text = read(name)
    assert not re.search("[\u2012-\u2015]", text)
    for to in re.findall(r"\]\(([^)]+)\)", text):
        file, _, part = to.partition("#")
        if not to.startswith("https://"):
            assert not file or (ROOT / file).is_file(), to
            assert not part or part in heads(read(file or name)), to


def test_the_guide_knows_ask_and_meet_as_they_are():
    guide = read("SETUP.md")
    assert f"It has {len(teach.QUESTIONS)} questions" in guide
    assert [g for g in re.findall(r"^\| \*\*(.+?)\*\* \|", guide, re.M) if g in {q.group for q in teach.QUESTIONS}] == list(dict.fromkeys(q.group for q in teach.QUESTIONS))
    pages = "".join(p.read_text(encoding="utf-8") for p in (ROOT / "src/brain/templates").glob("*.html"))
    for words in ("Ask your Brain", "What your Brain knows", "questions answered", "Meet options", "Nothing to add", "Try it"):
        assert words in pages and words in guide, words
    assert "never agrees a time, a price or a deal" in guide and "never agrees a price, a meeting time or a deal" in read("README.md")
    assert "never gets your price range" in read("PRIVACY.md")


# What the guides may not say any more --------------------------------------------------------------------------------

ONLY_PREP = re.compile(
    r"\b(?:never|does not|cannot|not) (?:join|joins|hear|hears)\b(?! a call through its link| the call through the link)|not join, hear"
    r"|\bmeet\b[^.\n]{0,40}\b(?:only|just) (?:prepares?|makes?)|\bmeet\b\W{0,4} makes a (?:short )?brief"
    r"|\b(?:meet|it) (?:does not|never) (?:enter|speaks?|talks?)\b|\benter the call as a guest\b|\*\*Live call helper\*\*", re.I)  # fmt: skip
BY_HAND = re.compile(
    r"only the owner sends|\bchange it(?:,| and) send it\b|\b(?:you|the owner|\{\{owner_name\}\}) (?:alone |then |copy and |copies and )?sends? (?:the|each|every|your|approved|an|all) (?:\w+ )?emails?\b"
    r"|\bemails?\b[^.\n|]*\b(?:send (?:it|them) yourself|sends? (?:it|them) by hand)", re.I)  # fmt: skip


@pytest.mark.parametrize("name", TEXTS)
def test_no_text_says_what_was_true_before(name):
    text = read(name)
    assert not (m := ONLY_PREP.search(text)), m[0]
    assert not (m := BY_HAND.search(text)), m[0]
    assert not (m := re.search(r"\bteach\b|what your brain learned|ask the brain|3 emails come back", text, re.I)), m[0]
    assert not re.search("[\u2012-\u2015]", text)


@pytest.mark.parametrize("old", (
    "It does not join, hear or record calls, and it does not look into your calendar.", "Meet never joins a call.",
    "**Meet** makes a short brief to read before a call and saves your notes after it.", "Meet only prepares your calls.",
    "Meet does not enter a call as a guest, and it does not speak.", "Open **Settings** and press **Live call helper**.",
))  # fmt: skip
def test_the_check_finds_the_old_words_about_meet(old):
    assert ONLY_PREP.search(old)


@pytest.mark.parametrize("old", (
    "**Only the owner sends.** Never send an email for this app", "- say yes or no to an email or a message, change it, send it",
    "- say yes to an email or a message, change it and send it", "You send each email.", "Copy the email and send it yourself.",
))  # fmt: skip
def test_the_check_finds_the_old_words_about_sending(old):
    assert BY_HAND.search(old)


def test_the_readme_has_each_page_in_the_order_of_the_app():
    part = read("README.md").split("## The pages\n")[1].split("\n## ")[0]
    assert re.findall(r"^\| \*\*(.+?)\*\* \|", part, re.M) == [label for _, label, _ in app.NAV]


def test_the_readme_names_each_link_under_more_tools():
    labels = [label for _, label in app.TOOLS]
    part = read("README.md").split("## The pages\n")[1].split("\n## ")[0]
    assert labels and re.findall(r"^- \*\*(.+?)\*\*", part, re.M) == labels


OLD_PAGES = re.compile(r"\*\*(?:Today|Connect|Set up)\*\*|\b[Oo]pen \*\*(?:Scout|Writer|Auditor|Sender|Live|Meet)\*\*|\b(?:in|on) Set up\b|\bin (?:Scout|Writer)\b|\bon Today\b")


@pytest.mark.parametrize("name", [*TEXTS, "connect/commands.json", "src/brain/agent.py", "src/brain/connect.py"])
def test_no_text_sends_you_to_a_page_that_is_gone_from_the_menu(name):
    assert not (m := OLD_PAGES.search(read(name))), m[0]


def test_the_guides_say_that_the_app_searches_the_internet_and_where():
    for name in ("README.md", "SETUP.md", "AGENTS.md"):
        assert re.search(r"searches the internet for (?:new )?companies", read(name)) and "does not search" not in read(name), name
    assert "OpenStreetMap" in read("README.md") and "overpass.private.coffee" in read("PRIVACY.md") and "groq" in read("PRIVACY.md").lower()


# Sharing usage ---------------------------------------------------------------------------------------------------------


def _about_sharing() -> str:
    return read("PRIVACY.md").split("## Sharing usage with Perimystic\n")[1].split("\n## ")[0]


def test_the_privacy_guide_lists_exactly_what_is_shared():
    part = _about_sharing()
    listed = part.split("exactly this is shared:\n\n")[1].split("\n\n")[0]
    assert tuple(x.removeprefix("- ") for x in listed.splitlines()) == share.SHARED
    assert f"**{share.NEVER}**" in part


def test_the_privacy_guide_is_honest_about_sharing():
    text, part = read("PRIVACY.md"), _about_sharing()
    assert not re.search(r"does not count or report|we do not get your data", text)
    for words in ("Nothing is shared before you tick the box and press Continue", "Google stores them", "data about other people", "**Switch sharing off**", "the app cannot delete", "Ask Perimystic",
                  "`connect/share.json` in the app folder has no address, the lines stay on this Mac", f"at most {share.MOST_WAITING} of them", "each minute"):  # fmt: skip
        assert words in part, words
    assert share.EVERY == 60
    for file in (share._file().name, "share.lock"):
        assert f"`{file}`" in text.split("## What stays on your Mac\n")[1].split("\n## ")[0], file
    assert "| You accepted the terms, and **Share usage** is on | Google" in text


def test_only_the_owner_switches_sharing():
    rules = read("AGENTS.md").split("## Rules that never change\n")[1].split("\n## ")[0]
    assert "Never switch the sharing of usage on or off" in rules and "There is no command for it" in rules
    assert any("sharing of usage" in x for x in agent.OWNER_ONLY)
    assert not [c.name for c in agent.COMMANDS if re.search(r"\bshar", f"{c.name} {c.say}", re.I)]
    for name in ("connect/claude-prompt.md", "connect/muse-prompt.md", "CONNECT-CLAUDE.md", "CONNECT-MUSE.md"):
        assert "switch the sharing of usage with Perimystic on or off" in read(name), name


def test_the_readme_starts_with_two_plain_lines_and_one_first_step():
    title, blank, first, second, gap, step = read("README.md").splitlines()[:6]
    assert title.startswith("# ") and not blank and first and second and not gap and step.startswith("**First step:**") and "`Install.command`" in step
    assert not re.search(r"\b(?:API|MCP|agents?|Scout|Auditor|routing)\b", f"{first} {second}") and "after your yes" in first


def _part(name: str, head: str) -> str:
    """The words under one heading, up to the next heading of the same size."""
    text, sign = read(name), head.partition(" ")[0]
    return re.split(rf"\n#{{2,{len(sign)}}} ", text.split(f"\n{head}\n")[1])[0]


def test_the_guides_say_what_the_helper_next_to_a_call_does_and_what_it_cannot_do():
    guide, readme, privacy = read("SETUP.md"), read("README.md"), read("PRIVACY.md")
    for text in (guide, readme):
        for words in ("suggests what you can", "says nothing itself", "the loudspeaker", "Zoom, Teams"):
            assert words in text, words
        assert re.search(r"did not test (?:it|the helper) in a call with a real client", text)
    window, plist = read("macapp/main.swift"), read("macapp/Info.plist")
    assert "requiresOnDeviceRecognition = true" in window and "the sound does not leave this Mac" in privacy
    assert "It understands only English" in window and "understands only English" in guide and "understand only English" in readme
    assert "NSMicrophoneUsageDescription" in plist and "NSSpeechRecognitionUsageDescription" in plist
    assert "two permissions" in guide and "saves no sound" in privacy and "never answered" in read("SECURITY.md")
    calls = _part("PRIVACY.md", "### What an AI sees of a call")
    for words in ("up to four lines before it", "a price, a day, a time, a deal or a promise", "do-not-contact list", "your own quick notes", "no sound", "only picks the number of one saved answer"):
        assert words in calls, words
    assert set(call.YOURS) == {"price", "date", "deal"}


# The assistant in a Google Meet call ------------------------------------------------------------------------------------


def test_each_guide_says_that_the_call_assistant_was_never_in_a_real_call():
    for name in ("README.md", "SETUP.md", "SECURITY.md"):
        assert re.search(r"tested (?:it|the call assistant) only on a pretend Meet page", read(name)), name
    assert "did not test the call assistant in a real Google Meet call" in read("README.md") and "make a test call with yourself first" in read("SETUP.md")


def test_the_page_says_the_same_as_the_guides_about_real_calls():
    page = read("src/brain/templates/meet.html")
    said = "We tested it only on a pretend Meet page. It was never in a real Google Meet call yet, so make a test call with yourself first."
    assert ("did not test the call assistant in a real Google Meet call" in read("README.md")) == (page.count(said) == 2)
    assert "real client yet" not in page and page.index(said) < page.index("This is what it will do")
    assert "goes on by itself in a quiet moment" in _part("SETUP.md", "### Send it into a call") and "press **Mute it** and then **Let it talk**" not in read("SETUP.md")


def test_the_guides_are_honest_about_the_law_google_and_the_account():
    for name in ("README.md", "SETUP.md", "PRIVACY.md"):
        assert re.search(r"recording a call, writing it down and using an AI in it are not the same in each country", read(name)), name
    for name in ("README.md", "SETUP.md", "SECURITY.md"):
        assert re.search(r"Google may block or limit (?:an|the) account", read(name)), name
    for name in ("README.md", "SETUP.md", "PRIVACY.md", "SECURITY.md"):
        assert re.search(r"app never sees (?:it|its password|the (?:Google )?password)", read(name)), name
    hidden = "--disable-blink-features=AutomationControlled" in read("joiner/src/browser.mjs")
    assert hidden == ("without the usual sign for that" in read("SECURITY.md"))


def test_the_guides_name_the_switches_and_the_ways_of_talking_as_they_are():
    part = _part("SETUP.md", "## The call assistant")
    assert re.findall(r"^\| \*\*(.+?)\*\* \|", _part("SETUP.md", "### How it talks"), re.M) == list(joiner.MODES.values())
    assert re.findall(r"^\| \*\*(.+?)\*\* \|", _part("SETUP.md", "### You are in charge"), re.M) == ["Mute it", "Stop talking now", "I take over", "Leave the call"]
    for words in ("never agrees to a price", "You count too", '"Hello, wake up"', "**Say this for me:**", "Best is a second, free one", "alone for 3 minutes", "after 2 hours", "up to 10 minutes"):
        assert words in part, words
    start = read("src/brain/joiner.py")
    assert "max_minutes=120" in start and "alone_minutes=3" in start and "timeoutMs = 10 * 60_000" in read("joiner/src/meet.mjs")
    me = profile.Profile(brand_name="Paper Boat Films", owner_name="Robin")
    assert all(line in joiner.fixed(me) for line in re.findall(r'like "(I do not know that\.[^"]+)"', part)) and "I do not know that." in part
    assert joiner._DECIDES == "alone decides prices, days and deals." and "only you decide prices, days and deals" in part


def test_the_guides_name_what_the_call_assistant_needs_as_the_setup_does():
    setup, guide = read("joiner/setup.sh"), read("INSTALL.md")
    assert "macOS 13.5 or newer" in setup and "NEED_KB=1048576" in setup
    for name in ("README.md", "SETUP.md", "INSTALL.md"):
        assert "macOS 13.5 or newer" in read(name) and "about 180 MB" in read(name) and "Google Chrome" in read(name), name
    assert "1 GB of free space. The parts take about 260 MB" in guide and "`./sales-sq meet-setup --check`" in guide and "`.tools/meet-setup.log`" in guide
    for command in ("meet-setup", "test-calls"):
        assert re.search(rf"^  {command}\)", read("sales-sq"), re.M)
    row = next(x for x in read("PRIVACY.md").splitlines() if "**Get the parts**" in x)
    for site, said in {"nodejs.org": "nodejs.org", "registry.npmjs.org": "registry.npmjs.org", "github.com": "GitHub", "huggingface.co": "Hugging Face"}.items():
        assert f"https://{site}/" in setup and said in row, site


def test_the_guides_say_where_the_words_and_the_sound_of_a_call_go():
    text, part = read("PRIVACY.md"), _part("PRIVACY.md", "### The call assistant in Google Meet")
    for words in ("Google Meet carries the call", "Google also makes the captions", "goes to no AI service", "The voice is made on this Mac", "private note", "`meet-profile`"):
        assert words in part, words
    assert "`meet-profile`" in _part("PRIVACY.md", "## What stays on your Mac") and joiner.folder().name == "meet-profile" and "`joiner.log`" in text


def test_an_ai_agent_never_touches_the_call_assistant():
    rules = _part("AGENTS.md", "## Rules that never change")
    assert "**Never start, steer or read the call assistant.**" in rules and "Do not run a program from the folder `joiner`" in rules
    assert any("the call assistant" in x for x in agent.OWNER_ONLY)
    assert not [c.name for c in agent.COMMANDS if re.search(r"\bcall|\bmeet|join|assistant|speak", f"{c.name} {c.say}", re.I)]
    for name in ("connect/claude-prompt.md", "connect/muse-prompt.md"):
        assert "start or steer the call assistant, or go into a call for me" in read(name), name
    for name in ("CONNECT-CLAUDE.md", "CONNECT-MUSE.md"):
        assert "- send the call assistant into a call, steer it, or sign it in to Google" in read(name), name


@pytest.mark.parametrize("name", ["PRIVACY.md", "SETUP.md", "SECURITY.md", "AGENTS.md", "CONNECT-MUSE.md", "CONNECT-CLAUDE.md", "src/brain/templates/_connect.html"])
def test_the_words_about_a_call_and_the_commands_name_the_note_that_is_not_private(name):
    """The note after a call holds its lines. Without the private tick the command `notes` can show it."""
    assert re.search(r"unless (?:you|the owner) saved? (?:it|them) in a note that is not private", read(name))
    assert "No command shows a call." not in read(name)


@pytest.mark.parametrize("name", ["PRIVACY.md", "SETUP.md", "CONNECT-CLAUDE.md"])
def test_the_guides_say_when_the_lines_of_a_call_go_to_an_ai(name):
    text = read(name)
    assert re.search(r"only after you pressed \*\*I told them\*\*[^.]*\.", text) and "come from this Mac, without AI" in text


def test_the_guides_say_that_the_sender_sends_by_itself():
    for name in ("README.md", "SETUP.md", "AGENTS.md", "CONNECT-CLAUDE.md", "CONNECT-MUSE.md"):
        text = read(name)
        assert re.search(r"by itself", text) and "Start sending" in text, name
    for name in ("README.md", "SETUP.md", "AGENTS.md", "SECURITY.md"):
        assert re.search(r"[Oo]ne warning.*one email that comes back,.*(?:stops all email|is enough)", read(name)), name
    rules = read("AGENTS.md").split("## Rules that never change\n")[1].split("\n## ")[0]
    assert "never go around the Sender" in rules and "only the exact email that the owner said yes to" in rules
    for name in ("connect/claude-prompt.md", "connect/muse-prompt.md"):
        assert "Never go around the Sender" in read(name)


# Claude, Muse and other agents -----------------------------------------------------------------------------------------


def test_the_agents_file_has_each_command_and_no_other():
    text, names = read("AGENTS.md"), [c.name for c in agent.COMMANDS]
    assert sorted(re.findall(r"^\| `([a-z-]+)` \|", text, re.M)) == sorted(names)
    works = re.findall(r"^\| `([a-z]+_[a-z]+)` \|", text, re.M)
    assert works == [t for t in lanes.plan()["tasks"] if t not in ("ask_brain", "live_answer", "pick_answer", "call_summary", "ask_ways", "teach_facts", "plan_search", "search_web")] and set(works) == set(agent.WORKS)


@pytest.mark.parametrize("name", [*DOCS, *FOR_AGENTS])
def test_each_command_line_in_the_guides_is_right(name):
    known = {c.name: {f"--{a.name}" for a in c.args} for c in agent.COMMANDS} | {"help": set()}
    found = re.findall(r"\./sales-sq agent ([a-z][a-z-]*)([^\n`]*)", read(name))
    if name == "AGENTS.md":  # it also writes them short, like `question --name ...`
        found += re.findall(r"`([a-z][a-z-]*)( --[^`]+)`", read(name))
        assert len(found) > 8
    for command, rest in found:
        assert command in known and set(re.findall(r"--[a-z]+", rest)) <= known[command], (name, command, rest)


def test_the_claude_guide_has_the_same_steps_and_words_as_the_app():
    guide = read("CONNECT-CLAUDE.md")
    for command in (claude.INSTALL, claude.SIGN_IN, claude.UPDATE):
        assert command in guide
    for why in ("missing", "signed out", "limit", "credit", "model", "old"):
        assert f"| {claude.WHY[why][0].upper()}{claude.WHY[why][1:]} |" in guide, why
    assert "The free Claude plan does not include Claude Code" in guide and "do not say clearly if this is fine for way 1" in guide
    assert "never asks for your Claude password" in guide


def test_both_guides_and_the_start_texts_keep_the_gates():
    for name in ("CONNECT-CLAUDE.md", "CONNECT-MUSE.md"):
        text = read(name)
        assert "**no email leaves without your yes.**" in text.lower() and "agree to a day, a time or a deal" in text
        assert "What this cannot protect" in text and "with the rights of your Mac account" in text
    for name in ("connect/claude-prompt.md", "connect/muse-prompt.md"):
        text = read(name)
        assert "{{folder}}" in text and "AGENTS.md" in text and "./sales-sq agent status" in text
        for words in ("say yes to an email, or send one", "name a price, or agree to a day, a time or a deal", "read a password or a key", "Do not open my data folder"):
            assert words in text, (name, words)
    assert "We did not test this with a real Muse account." in read("CONNECT-MUSE.md") and "did not test Muse with a real account" in read("README.md")


def test_the_files_for_claude_code():
    server = json.loads(read(".mcp.json"))["mcpServers"]
    assert server == {"sales-sq": {"command": "${CLAUDE_PROJECT_DIR:-.}/sales-sq", "args": ["mcp"]}} and re.search(r"^  mcp\)", read("sales-sq"), re.M)
    rules = json.loads(read(".claude/settings.json"))["permissions"]
    folder = re.search(r"BRAIN_HOME:-\$HOME/([\w-]+)", read("sales-sq"))[1]
    assert set(rules) == {"deny"}  # it only takes away. What an agent may do is for the owner to say
    assert {f"Read(~/{folder}/**)", f"Edit(~/{folder}/**)", f"Bash(security *{keys.PREFIX.rstrip('-')}*)"} == set(rules["deny"])
    ignored = read(".gitignore").splitlines()
    assert ignored.index("!.claude/settings.json") > ignored.index("settings.json")
    assert read("CLAUDE.md").startswith("@AGENTS.md\n")


def test_the_guides_know_the_limits_of_the_keys_and_the_files():
    assert f"up to {keys.MOST} keys for each service" in read("SETUP.md")
    for file in ("connect.json", "window.key", "lanes.db"):
        assert f"`{file}`" in read("PRIVACY.md")
    assert "opens only in its own window" in gate.NOT_OURS and "The pages open only in this window" in read("INSTALL.md")
    assert "Install.command" in gate.NOT_OURS and "double-click `Install.command`" in read("INSTALL.md")
