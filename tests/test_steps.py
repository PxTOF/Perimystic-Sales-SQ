"""The first open in 3 steps after the terms, the switch for sharing, and the short Settings. The pages are real, and nothing reaches a network."""

from __future__ import annotations

import html
import re

import pytest
from test_app import Page, alone, jobs_end  # noqa: F401
from test_onboard import ANSWERS, at, go, until

from brain import app as web_app
from brain import db, onboard, profile, share


@pytest.fixture
def page():
    return Page()


def words(text):
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", text)).split())


def mains(text):
    return [words(x) for x in re.findall(r'<(?:button|a)\b[^>]*class="(?:[^"]* )?main"[^>]*>(.*?)</', text)]


def steps(page):
    """The 3 big steps of the first page as (state, name)."""
    text = page.get("/welcome").text
    found = re.findall(r'<li class="(now|done|later)"[^>]*>.*?<h2><span class="sr">Step (\d): </span>(.*?)</h2>.*?</li>', text, re.S)
    assert [n for _, n, _ in found] == ["1", "2", "3"]
    return [state for state, *_ in found], [name for *_, name in found]


def answer_all(page):
    for name, typed in ANSWERS.items():
        got = go(page, name, **typed)
    return got


def shared_rows():
    return share.collect(conn := db.connect()), share.status()["waiting"], conn.close()


# The 3 steps


def test_the_first_open_has_three_steps_and_one_button_for_the_one_that_is_now(page):
    assert steps(page) == (["now", "later", "later"], ["Tell us about your brand", "Connect Gmail and AI", "Start finding clients"])
    assert mains(page.get("/").text) == ["Answer the first question"]
    until(page, "sells")
    assert steps(page)[0] == ["now", "later", "later"] and mains(page.get("/").text) == ["Go on with question 3"]
    for name in ("sells", "client", "skip", "offer", "voice", "proof", "rules", "never"):
        go(page, name, **ANSWERS[name])
    later = Page()  # closed and opened again
    assert steps(later)[0] == ["done", "now", "later"] and mains(later.get("/").text) == ["Connect Gmail"]
    go(later, "email", "skip")
    assert steps(Page())[0] == ["done", "now", "later"] and mains(later.get("/").text) == ["Connect an AI"]


def test_the_whole_way_ends_at_the_big_button(page):
    got = page.get("/")
    for n, (name, typed) in enumerate(ANSWERS.items()):
        link = re.search(r'<a class="button main" href="([^"]+)"', page.get("/welcome").text)[1]
        assert link == at(name)
        got = page.get(link)
        assert got.url.path == at(name) and ("Step 1 of 3" if n < 10 else "Step 2 of 3") in got.text
        assert "<nav" not in got.text and len(mains(got.text)) == 1
        got = go(page, name, **typed)
    assert got.url.path == "/welcome/ready" and "Step 3 of 3" in got.text and mains(got.text) == ["Start finding clients"]
    form = re.search(r'<form[^>]*action="/do/find".*?</form>', got.text, re.S)[0]
    assert 'method="post"' in form and "Start finding clients" in form
    said = words(got.text)
    assert "The app searches the internet for companies like the ones you want." in said and "Nothing is sent without your yes." in said


def test_step_one_lives_inside_ask_your_brain_and_an_old_address_keeps_its_message(page):
    page.get("/welcome")
    got = page.get("/welcome/company?m=abc&x=1", follow_redirects=False)
    assert got.status_code == 303 and got.headers["location"] == "/ask/start/company?m=abc&x=1"
    assert page.get("/ask/start/email", follow_redirects=False).headers["location"] == "/welcome/email"
    got = go(page, "company", brand_name="")
    assert got.url.path == "/ask/start/company" and "Write the name of your company first." in got.text and "Ask your Brain" in got.text
    assert page.get("/ask/start/nope").status_code == page.get("/welcome/nope").status_code == 404
    assert onboard.BRAND == tuple(ANSWERS)[:10] and len(onboard.BRAND) == 10


def test_step_two_can_be_skipped_and_says_what_that_means(page):
    until(page, "email")
    text = page.get("/welcome/email").text
    assert "Step 2 of 3" in text and "nothing can be sent from here yet" in text and "Skip for now" in text
    assert go(page, "email", "skip").url.path == "/welcome/ai"
    text = page.get("/welcome/ai").text
    assert "Step 2 of 3" in text and "The app makes simple texts" in text.replace("the app", "The app") and go(page, "ai", "skip").url.path == "/welcome/ready"
    assert profile.load().accounts == []


# The switch for sharing. How it comes on stands in test_terms.py


def test_a_no_writes_no_rows(page, conn, brand):
    answer_all(page)
    assert "Nothing is shared" in page.press("/do/share", referer="/setup", choice="no").text
    page.get("/")
    share.seen()
    share.failed("Scout", ValueError("secret"))
    assert shared_rows()[:2] == (0, 0) and not share.on() and share.asked()


def test_a_press_without_a_choice_changes_nothing(page):
    answer_all(page)
    for bad in ("", "1", "on", "YES"):
        assert "Nothing was changed" in page.press("/do/share", referer="/setup", choice=bad).text and not share.on()


@pytest.mark.parametrize(("kept", "line", "off"), [
    ("", "Nothing was shared yet.", "Good. Nothing is shared."),
    ("maybe", "Perimystic may already have some lines, but the app is not sure.", "Perimystic may already have some lines. Ask Perimystic if you want them deleted."),
    ("yes", "Last time shared: 2030-01-01 10:00.", "Perimystic keeps what was shared before. Ask Perimystic if you want it deleted."),
])  # fmt: skip
def test_settings_say_what_perimystic_has(page, monkeypatch, kept, line, off):
    answer_all(page)
    page.press("/do/share", referer="/setup", choice="yes")
    real = share.status
    monkeypatch.setattr(share, "status", lambda: real() | {"kept": kept, "last": "2030-01-01T10:00:00Z" if kept == "yes" else ""})
    assert line in words(page.get("/setup").text)
    got = words(page.press("/do/share", referer="/setup", choice="no").text)
    assert off in got and (kept == "" or "Good. Nothing is shared." not in got)


# Settings


def test_settings_is_short_and_has_the_quiet_switch(me, conn):
    db.note(conn, onboard.NOTE, onboard.DONE)
    page = Page()
    text = page.get("/setup").text
    part = re.search(r'<section class="card" id="share".*?</section>', text, re.S)[0]
    assert "<h1>Settings</h1>" in text and "<details><summary><h2>Share usage</h2>" in part and "is off" in words(part)
    assert [html.unescape(x) for x in re.findall(r"<li>(.*?)</li>", part)] == list(share.SHARED) and html.escape(share.NEVER) in part
    got = page.press("/do/share", referer="/setup", choice="yes")
    part = re.search(r'<section class="card" id="share".*?</section>', got.text, re.S)[0]
    assert got.url.path == "/setup" and share.on() and "is on" in words(part) and "Switch sharing off" in part and "Switch sharing on" not in part
    assert re.search(r"\d+ lines? waits? on this Mac\. Nothing was shared yet\.", words(part))
    since = share.status()["since"]
    page.press("/do/share", referer="/setup", choice="yes")
    assert share.status()["since"] == since
    got = page.press("/do/share", referer="/setup", choice="no")
    assert got.url.path == "/setup" and not share.on() and share.status()["waiting"] == 0


def test_settings_says_when_sharing_has_a_problem(me, conn, monkeypatch):
    db.note(conn, onboard.NOTE, onboard.DONE)
    real = share.status()
    monkeypatch.setattr(share, "status", lambda: real | {"on": True, "waiting": 1, "last": "2030-01-01T10:00:00Z", "problem": "No <internet> now."})
    text = Page().get("/setup").text
    assert "No &lt;internet&gt; now." in text and "1 line waits on this Mac. Last time shared: 2030-01-01 10:00." in words(text)


def test_settings_closes_the_long_parts_and_holds_no_list_of_tools(me, conn):
    db.note(conn, onboard.NOTE, onboard.DONE)
    page = Page()
    text = page.get("/setup").text
    assert re.findall(r'id="(\w+)" data-fold><details>', text) == ["company", "never", "sending", "daily", "backup", "size", "share"]
    assert 'id="tools"' not in text, "they stand under More tools at the side"
    assert all(page.get(to).status_code == 200 for to, _ in web_app.TOOLS)
    onboard.change(voice="")
    assert 'id="company" data-fold><details open>' in page.get("/setup").text


def test_no_new_page_uses_hard_words_or_a_long_dash(page):
    odd = r"\b(API|SMTP|token|server|sync|telemetry|tracking|analytics|endpoint|queue|upload|install id)\b"
    for path in ("/welcome", "/ask/start/company"):
        assert not re.search(odd, words(page.get(path).text), re.I)
    until(page, "email")
    seen = [page.get("/welcome/email").text]
    go(page, "email", "skip")
    seen += [go(page, "ai").text, page.get("/welcome/ready").text]
    for text in seen:
        assert not re.search(odd, words(text), re.I) and not re.search("[\u2012-\u2015]", text) and not re.search(r"<script(?! src=)|\son\w+=|\sstyle=", text)
