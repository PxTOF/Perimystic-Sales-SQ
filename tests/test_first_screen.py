"""The first screen and Home, for somebody who never saw this app: plain words, one clear next step, and no page without a way on."""

from __future__ import annotations

import contextlib
import html
import re

import pytest
from conftest import BODY
from test_app import PASSWORD, Page, alone, jobs_end  # noqa: F401
from test_connect import give
from test_messages import put
from test_sender import say_yes
from test_teach import TYPED

from brain import app as web_app
from brain import approval, auditor, choice, db, exclusions, lanes, onboard, paths, profile, scout, sender, teach, today

ONE = "robin@example.com"
MINE = ("/", "/live", "/connect", "/setup", "/welcome/ready", "/welcome", "/welcome/ai", "/welcome/offer")  # the pages of this file


@pytest.fixture
def page(me, monkeypatch):
    monkeypatch.delenv("BRAIN_NO_SEND", raising=False)
    with contextlib.closing(db.connect()) as conn:
        db.note(conn, onboard.NOTE, onboard.DONE)
    return Page()


def words(text):
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", text)).split())


def body(text):
    return text[text.index("<main") : text.index("</main>")]


def opened(text):
    """What stands on the page before anybody opens a closed part."""
    text, n = body(text), 1
    while n:
        text, n = re.subn(r"<details(?! open| [^>]* open)[^>]*>(?:(?!<details).)*?</details>", " ", text, flags=re.S)
    return text


def mains(text):
    return [words(x) for x in re.findall(r'<(?:button|a)\b[^>]*class="(?:[^"]* )?main"[^>]*>(.*?)</', text)]


def card(page):
    return re.search(r'<section class="card next" id="next">.*?</section>', page.get("/").text, re.S)[0]


def step(page):
    """(what the one main button of Home says, where it leads)"""
    text = page.get("/").text
    assert len(mains(text)) == 1 == len(mains(card(page))), mains(text)
    link = re.search(r'<a class="button main" href="([^"]+)"', card(page))
    return mains(text)[0], html.unescape(link[1] if link else re.search(r'<form class="act" method="post" action="([^"]+)"', card(page))[1])


def rest(page):
    found = re.search(r'<details id="waits">.*?</details>', page.get("/").text, re.S)
    return words(found[0]) if found else ""


def brand(conn, name, status="good", email=""):
    return conn.execute("INSERT INTO brands(name,contact_email,status,created_at) VALUES (?,?,?,'2030-01-01')", (name, email, status)).lastrowid


def email(conn, b, *, yes=False):
    i = conn.execute("INSERT INTO drafts(brand_id,kind,to_email,subject,body,created_at) VALUES (?,'first',?,'Mira, the clay lamp at night',?,'2030-01-01')",
                     (b, db.scalar(conn, "SELECT contact_email FROM brands WHERE id=?", b), BODY)).lastrowid  # fmt: skip
    if yes:
        say_yes(conn, i)
    return i


def gmail(conn):
    """One account with an app password that passed its test."""
    sender.setup(conn)
    sender.save_password(ONE, PASSWORD)
    conn.execute("INSERT OR REPLACE INTO test VALUES (?,1,'It works.','2030-01-01')", (ONE,))


def everything(conn):
    """All that can wait for you at the same time. What it gives back takes each one away, the most important first."""
    gmail(conn)
    wrote = brand(conn, "Lamp House", email="mira@lamps.example.com")
    auditor.add_reply(conn, wrote, "Tell me more.")
    ready = email(conn, brand(conn, "Clay & Moon", email="mira@claymoon.example.com"))
    sent = email(conn, brand(conn, "Oak Table", email="mira@oak.example.com"), yes=True)
    message = put(conn, brand(conn, "Wool Shop"), to="woolshop")
    copy = put(conn, brand(conn, "Tea Shop"), to="teashop")
    conn.execute("UPDATE messages SET status='approved', approved_mark='x', approved_at='2030-01-01' WHERE id=?", (copy,))
    new, short = brand(conn, "New Shop", "new"), brand(conn, "Short Shop")
    free = brand(conn, "Free Shop", email="mira@free.example.com")
    scout.add_fact(conn, free, "The clay lamp is made by hand.")
    offer, good = profile.load().offer, paths.exclusions().read_text(encoding="utf-8")
    onboard.change(offer="")
    approval.agent_wrote(conn, "Claude", "voice")
    paths.exclusions().write_text("nonsense\n")
    db.note(conn, "paused", "Google wrote to you.")
    run = conn.execute
    return [
        ("See why, and open it again", "/sender", lambda: db.note(conn, "paused", "")),
        ("See where the list is", "/setup#never", lambda: paths.exclusions().write_text(good, encoding="utf-8")),
        ("Read the answers", "/ask", lambda: db.note(conn, approval.AGENT_WROTE, "")),
        ("Answer what is missing", "/ask/questions/offer", lambda: onboard.change(offer=offer)),
        ("Answer the reply", "/auditor", lambda: run("UPDATE brands SET status='stopped' WHERE id=?", (wrote,))),
        ("Read the email", "/#texts", lambda: run("UPDATE drafts SET status='parked' WHERE id=?", (ready,))),
        ("Read the message", "/writer?show=messages", lambda: run("UPDATE messages SET status='rejected' WHERE id=?", (message,))),
        ("Start sending", "/do/sender/start", lambda: run("UPDATE drafts SET status='sent', sent_at='2030-01-01', sent_via=? WHERE id=?", (ONE, sent))),
        (today.FIND, "/do/find", lambda: run("UPDATE brands SET status='no' WHERE id=?", (free,))),
        ("Look at the new brand", "/scout?show=new", lambda: run("UPDATE brands SET status='no' WHERE id=?", (new,))),
        ("Copy the message", "/writer?show=messages", lambda: run("UPDATE messages SET status='sent' WHERE id=?", (copy,))),
        ("Open the good brands", "/scout?show=good", lambda: run("UPDATE brands SET status='no' WHERE id=?", (short,))),
        ("Connect your brain", "/connect", lambda: (choice.save(way="keys"), give("gemini"))),
        ("Answer the next question", "/ask/questions/sells", lambda: [teach.save(conn, n, x) for n, x in TYPED.items()]),
    ]  # fmt: skip


# The first screen ------------------------------------------------------------------------------------------------------


def test_the_first_screen_says_in_plain_words_what_the_app_does():
    text = Page().get("/").text
    said, lead = words(body(text)), words(re.search(r'<p class="lead">(.*?)</p>', text, re.S)[1])
    for part in ("finds companies on the internet", "reads their websites", "first emails and Instagram messages", "checks them", "sends the emails you said yes to by itself, slowly and safely", "live on calls"):
        assert part in lead, part
    assert lead.count(".") <= 2 and len(lead.split()) <= 45, "one or two short lines"
    odd = r"\b(API|keys?|rout(?:e|ing)|MCP|agents?|prompts?|models?|tokens?|servers?|terminal|commands?|Keychain|Scout|Writer|Sender|Auditor|Meet|CSV|DMs?|Brain|leads?|outreach|pipeline)\b"
    assert not re.findall(odd, said, re.I), "no word that nobody explained yet"
    assert "<nav" not in text and "Your answers stay on this Mac." in said


def test_the_first_screen_has_one_button_and_the_other_ways_are_small_links(conn):
    page = Page()
    text = page.get("/welcome").text
    assert mains(text) == ["Answer the first question"] and body(text).count('class="button') == 1 and "<button" not in body(text)
    assert re.findall(r'<a href="([^"]+)"', body(text)) == ["/ask#knows", "/connect", "/welcome/terms"] and f"Or answer all {len(teach.NAMES)} questions now" in text
    page.press("/do/welcome/company", brand_name="Paper Boat Films", go="next")
    text = page.get("/").text
    assert mains(text) == ["Go on with question 2"] and body(text).count('class="button') == 1
    assert '<a href="/">go back to your next step</a>' in page.get("/connect").text


def test_the_first_questions_name_no_helper_that_nobody_introduced():
    said = " ".join(x for s in onboard.STEPS for x in (s.ask, s.say, s.after, s.skip))
    assert not re.search(r"\b(Scout|Writer|Sender|Auditor|agents?)\b", said)


def test_after_the_questions_there_is_one_way_on(page, conn):
    for _ in range(2):  # without and with a company
        assert mains(page.get("/welcome/ready").text) == [today.FIND]
        brand(conn, "Clay & Moon")
    onboard.change(offer="A free audit.")
    assert mains(page.get("/welcome/ready").text) == ["Look at my answers"] and 'id="told"' in page.get("/welcome/ready").text
    onboard.change(offer="")
    assert mains(page.get("/welcome/ready").text) == ["Add what is missing"]


# Home ------------------------------------------------------------------------------------------------------------------


def test_the_next_step_is_always_the_most_important_one(page, conn):
    steps = everything(conn)
    shut = {"Start sending", today.FIND, "Answer the next question"}  # these cannot work before the first four are done
    for n, (do, to, done) in enumerate(steps):
        assert step(page) == (do, to), n
        left = rest(page)
        for later in {x[0] for x in steps[n + 1 :] if x[0] != do}:
            assert later in left or later in shut and n < 4, f"{do}: {later} is lost"
        done()
    assert step(page) == (today.FIND, "/do/find") and "searches the internet for new companies" in card(page), "more companies come last"
    assert "(1) Choose if the app may work every day" in rest(page) and 'href="/setup#daily"' in card(page)
    db.note(conn, "daily_on", "no")  # one answer is enough
    assert not rest(page) and step(page) == (today.FIND, "/do/find")


def test_a_new_user_adds_a_company_then_connects_a_brain_and_gmail(page, conn):
    assert step(page) == (today.FIND, "/do/find") and 'id="add"' in page.get("/scout").text
    left = rest(page)
    assert left.index("Connect your brain") < left.index("Connect Gmail") < left.index("Answer the next question")
    brand(conn, "Clay & Moon", "no")
    assert step(page) == ("Connect your brain", "/connect")
    choice.save(way="keys")
    give("gemini")
    assert step(page) == ("Connect Gmail", "/setup#gmail")
    gmail(conn)
    assert step(page)[0] == "Answer the next question"


def test_an_email_with_a_yes_leads_to_gmail_when_nothing_can_be_sent_yet(page, conn):
    email(conn, brand(conn, "Clay & Moon", email="mira@claymoon.example.com"), yes=True)
    assert step(page) == ("Connect Gmail", "/setup#gmail") and "1 email with your yes waits It cannot go out yet." in words(card(page))
    gmail(conn)
    assert step(page) == ("Start sending", "/do/sender/start") and "Send the 1 email with your yes, slowly?" in card(page)
    onboard.change(accounts=[{"address": ONE, "daily_limit": 0}])
    assert step(page) == ("See what is wrong", "/sender") and "Every Gmail account that works is off." in card(page)


def test_start_sending_on_home_is_the_same_button_as_on_sender(page, conn, monkeypatch):
    began = []
    monkeypatch.setattr(sender, "start", lambda c: began.append(1) or True)
    gmail(conn)
    email(conn, brand(conn, "Clay & Moon", email="mira@claymoon.example.com"), yes=True)
    page.get("/")
    assert not began, "looking at Home starts nothing"
    got = page.press("/do/sender/start", referer="/")
    assert began == [1] and got.url.path == "/" and "Sending has started." in got.text
    monkeypatch.setattr(sender, "running", lambda: True)
    assert step(page)[0] != "Start sending"


def test_an_email_that_the_sender_holds_back_is_not_called_ready(page, conn):
    gmail(conn)
    i = email(conn, brand(conn, "Clay & Moon", email="mira@claymoon.example.com"), yes=True)
    at = db.scalar(conn, "SELECT approved_at FROM drafts WHERE id=?", i)
    conn.execute("INSERT INTO held VALUES (?,?,'Clay & Moon','mira@claymoon.example.com','Why.',0,'2030-01-01')", (i, at))
    assert step(page) == ("See why", "/sender") and "The app holds back 1 email" in card(page)


@pytest.mark.parametrize("free", [1, 2])
def test_an_email_that_is_held_until_a_new_yes_hides_no_email_that_can_go(page, conn, free):
    gmail(conn)
    ids = [email(conn, brand(conn, f"Shop {n}", email=f"mira@shop{n}.example.com"), yes=True) for n in range(free + 1)]
    at = db.scalar(conn, "SELECT approved_at FROM drafts WHERE id=?", ids[0])
    conn.execute("INSERT INTO held VALUES (?,?,'Shop 0','mira@shop0.example.com','This person wrote to you before.',1,'2030-01-01')", (ids[0], at))
    mail, say = sender.overview(conn), f"{free} email{'s' if free > 1 else ''} with your yes"
    assert (mail["waiting"], mail["ready"], mail["counts"]["held"]) == (free, free, 1)
    assert step(page) == ("Start sending", "/do/sender/start") and say in words(card(page)) and f"Send the {say}, slowly?" in card(page)
    assert "The app holds back 1 email" in rest(page)


def test_a_brand_with_a_no_or_a_message_is_not_named_again(page, conn):
    b = brand(conn, "Clay & Moon", email="mira@claymoon.example.com")
    scout.add_fact(conn, b, "The clay lamp is made by hand.")
    assert step(page) == (today.FIND, "/do/find") and "writes the first email to 1 good brand" in card(page) and 'id="can"' in page.get("/writer").text
    i = email(conn, b)
    conn.execute("UPDATE drafts SET status='rejected' WHERE id=?", (i,))
    assert step(page)[0] == "Connect your brain"
    put(conn, brand(conn, "Wool Shop"))
    for status in ("approved", "sent"):
        conn.execute("UPDATE messages SET status=?, approved_mark='x', approved_at='2030-01-01'", (status,))
    assert step(page)[0] == "Connect your brain"


def test_settings_that_cannot_be_read_are_the_first_thing(page):
    paths.settings().write_text("{")
    assert step(page) == ("Open Settings", "/setup") and "Repair your settings" in card(page) and "Answer what is missing" not in page.get("/").text


def test_each_helper_says_what_it_does_on_live(page):
    text = page.get("/live").text
    assert sorted(re.findall(r'<h2><a href="[^"]+">(.*?)</a>', text)) == sorted(today.DOES) and all(len(x.split()) < 20 for x in today.DOES.values())
    assert [to for to in re.findall(r'<h2><a href="([^"]+)"', text) if page.get(to).status_code != 200] == []
    assert all(does in html.unescape(page.get("/live").text) for does in today.DOES.values())


# The side, and the top of each page --------------------------------------------------------------------------------------


def test_the_side_has_four_names_and_small_settings(page):
    assert web_app.NAV == (("/", "Home", ""), ("/scout", "Brands", ""), ("/writer", "Messages", "ready"), ("/ask", "Ask Brain", "")) and list(today.HINTS) == [x[0] for x in web_app.NAV]
    side = re.search(r"<nav.*?</header>", page.get("/").text, re.S)[0]
    for to, label, _ in web_app.NAV:
        assert f'>{label}<span class="sr">: </span><span class="hint">{today.HINTS[to]}</span>' in side and len(today.HINTS[to]) <= 26
    tools = ["/meet", "/sender", "/auditor", "/live", "/connect"]
    assert re.findall(r'href="([^"]+)"', side) == ["/", "/scout", "/writer", "/ask", "/setup", *tools] and side.index("</nav>") < side.index(">Settings<") < side.index(">More tools<")
    more = re.search(r'<details class="more-tools"><summary>More tools</summary>(.*?)</details>', side, re.S)[1]
    assert re.findall(r'<a href="([^"]+)">(.*?)</a>', more) == list(web_app.TOOLS) and [x[0] for x in web_app.TOOLS] == tools, "one press opens them in place, and they are closed before"
    css = page.get("/look/brain.css").text
    assert re.search(r"@media \(max-width: 760px\) \{[^@]*\.hint \{ position: absolute; width: 1px;", css), "hidden on a small window, but still read out loud"


def test_each_page_marks_one_place_on_the_side_and_a_tool_keeps_more_tools_open(page, conn):
    b = brand(conn, "Clay & Moon")
    for place, paths_ in {"/": ("/",), "/scout": ("/scout", "/scout?show=new", f"/brands/{b}", f"/brands/{b}/page"), "/writer": ("/writer", "/writer?show=messages"),
                          "/ask": ("/ask", "/ask?q=lamp", "/ask/questions/offer"), "/setup": ("/setup",), "/live": ("/live",), "/sender": ("/sender",), "/auditor": ("/auditor",), "/meet": ("/meet", "/meet/options"), "/connect": ("/connect",)}.items():  # fmt: skip
        for path in paths_:
            got = page.get(path)
            assert got.status_code == 200 and re.findall(r'href="([^"]+)" aria-current="page"', got.text) == [place], path
            assert ('<details class="more-tools" open>' in got.text) is (place in [x[0] for x in web_app.TOOLS]), path


def test_the_names_on_top_are_the_new_ones(page):
    for path, name in (("/", "Home"), ("/scout", "Brands"), ("/writer", "Messages"), ("/writer?show=messages", "Messages"), ("/ask", "Ask your Brain")):
        text = page.get(path).text
        assert f"<title>{name} \u00b7 Perimystic Sales SQ</title>" in text and f"<h1>{name}</h1>" in text, path


@pytest.mark.parametrize("path", ["/", "/live", "/connect", "/setup", "/welcome/ready"])
def test_a_plain_line_stands_under_the_name_of_each_page(page, path):
    assert re.search(r'<h1>[^<]+</h1>\s*<p class="lead">[A-Z][^<]{20,230}</p>', page.get(path).text)


def test_connect_shows_the_choice_and_closes_the_rest(page):
    text = page.get("/connect").text
    top = opened(text)
    assert all(x in words(top) for x in ("Not sure?", "Use free AI keys", "Use Claude", "Use Muse", "Get a key"))
    for hard in ("Who is asked first", "Which model", "Terminal", "claude_desktop_config", "second key", "Groq", "Run commands"):
        assert hard not in words(top) and hard in words(body(text)), hard
    give("groq")
    top = opened(page.get("/connect").text)
    assert "Groq" in top and "Key 1" in top, "a key that you saved is not hidden"


def test_set_up_closes_what_you_rarely_need_and_opens_it_after_a_mistake(page):
    text = page.get("/setup").text
    assert re.findall(r'id="(\w+)" data-fold><details>', text) == ["company", "never", "sending", "daily", "backup", "size", "share"] and '<details class="wide"><summary>More for your emails' in text
    assert all(f'name="{x}"' in text for x in ("sign_off", "words_min", "words_max", "banned_words", "price_words", "opens", "daily_total", "smallest", "look_first"))
    now = onboard.company(profile.load())
    assert '<details class="wide" open>' in page.press("/do/profile", referer="/setup", **now | {"words_min": "x"}).text
    assert 'id="size" data-fold><details open>' in page.press("/do/size-range", referer="/setup", smallest="x", small="tell").text


# All pages, in each state ------------------------------------------------------------------------------------------------


def new(conn):
    profile.save(profile.Profile())
    db.note(conn, onboard.NOTE, "")


def half(conn):
    new(conn)
    onboard.change(brand_name="Paper Boat Films")
    db.note(conn, onboard.NOTE, "owner")


def stopped(conn):
    everything(conn)
    paths.exclusions().write_text(",".join(exclusions.HEADER) + "\n")


STATES = {"new": new, "half set up": half, "no brands": lambda conn: None, "much waits": lambda conn: [x[2]() for x in everything(conn)[:4]], "stopped": stopped,
          "Claude": lambda conn: choice.save(way="claude"), "Muse": lambda conn: choice.save(way="muse"), "a key": lambda conn: (give("groq", 1, 2), lanes._remember("groq", True, "It works."))}  # fmt: skip


@pytest.mark.parametrize("state", STATES)
def test_one_main_button_no_long_dash_and_a_way_on_in_every_state(page, conn, state):
    STATES[state](conn)
    others = ("/scout", "/scout?show=good", "/writer", "/writer?show=sent", "/writer?show=messages", "/sender", "/auditor", "/meet", "/meet/options", "/ask", "/ask?q=lamp")
    for path in (*MINE, *others):
        got = page.get(path)
        assert got.status_code == 200 and not re.search("[\u2010-\u2015\u2212]", html.unescape(got.text)), path
        if path in MINE:
            assert len(mains(got.text)) <= 1, (path, mains(got.text))
        for empty in re.findall(r'<div class="empty">.*?</div>', got.text, re.S):
            assert re.search(r"<a |<button|press |below", empty), (path, empty)
    assert len(mains(page.get("/").text)) == 1
