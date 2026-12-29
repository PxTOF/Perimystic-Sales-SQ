"""The Live page: it says what is true right now, it only reads, and it is quick and quiet."""

from __future__ import annotations

import fcntl
import json
import re
import smtplib
import socket
import sqlite3
import subprocess
import threading
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_app import BAD, HERE, REAL_POPEN, Page, alone, jobs_end  # noqa: F401

from brain import (
    agent,
    approval,
    auditor,
    claude,
    clock,
    connect,
    db,
    exclusions,
    gate,
    keys,
    lanes,
    live,
    memory,
    onboard,
    paths,
    profile,
    replies,
    scout,
    sender,
    web,
)
from brain import app as web_app

MONDAY = datetime(2030, 1, 7, 11, 0).astimezone()
ONE = "robin@example.com"
AGENTS = ["Scout", "Writer", "Auditor", "Sender", "Meet", "Ask your Brain"]


@pytest.fixture
def now(monkeypatch):
    at = [MONDAY]
    monkeypatch.setattr(clock, "now", lambda: at[0])
    monkeypatch.delenv("BRAIN_NO_SEND", raising=False)
    return at


@pytest.fixture
def page(me, now):
    page = Page()
    now[0] += timedelta(minutes=1)  # the app is open for a while
    return page


@pytest.fixture
def ready(conn, me):
    """The Sender could send: its tables are there, and one account passed its test."""
    sender.setup(conn)
    conn.execute("INSERT INTO test VALUES (?,1,'It works.','2030-01-01')", (ONE,))


@pytest.fixture
def works(home):
    """Another program holds the lock of the Sender, as the real one does."""
    with (paths.home() / "sender.lock").open("a") as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def view(page):
    return live.view(page.app.state.jobs, page.app.state.watch)


def card(page, name):
    return next(a for a in view(page)["agents"] if a["name"] == name)


def waits(page):
    """The first row for each page. `row` finds the others by their words."""
    return {w["to"] or w["say"]: w["n"] for w in reversed(view(page)["waits"])}


def row(page, say):
    return next((w["n"] for w in view(page)["waits"] if w["say"] == say), None)


def yes(conn, draft, send_on=""):
    conn.execute("UPDATE drafts SET send_on=? WHERE id=?", (send_on, draft))
    approval.approve(conn, draft, approval.mark(db.one(conn, "SELECT * FROM drafts WHERE id=?", draft)))


def mail(conn, draft, state="trying", day="2030-01-07", account=ONE):
    at = db.scalar(conn, "SELECT approved_at FROM drafts WHERE id=?", draft) or "x"
    conn.execute("INSERT INTO mail(draft_id,approved_at,brand,recipient,account,message_id,subject,state,day,at)"
                 " VALUES (?,?,'Clay & Moon','m@example.com',?,?,'Hi',?,?,'x')", (draft, at, account, f"<{draft}{state}@example.com>", state, day))  # fmt: skip


# The page


def test_the_page_is_whole_without_any_script(page, conn, brand, draft):
    html = page.get("/live").text
    assert '<h1>Live</h1>' in html and 'href="/live">Look again</a>' in html
    assert [a["name"] for a in view(page)["agents"]] == AGENTS and all(f">{name}</a></h2>" in html for name in AGENTS)
    for words in ("Waits for", "Your yes or no to 1 email.", "What waits", "Looked at 11:01:00.", "By itself after you add a brand with a website."):
        assert words in html, words
    part = page.get("/live/now")
    assert part.status_code == 200 and part.text.strip().startswith('<div id="live-now"') and part.text.strip() in html
    assert not re.search(r"<script(?! src=)|\son\w+=|\sstyle=", html) and part.headers["cache-control"] == "no-store"
    assert not re.search("[\u2012-\u2015]", part.text)


def test_the_first_questions_come_first_and_the_small_address_still_answers(home):
    page = Page()
    assert page.get("/live", follow_redirects=False).headers["location"] == "/welcome"
    assert page.get("/live/now").status_code == 200  # an open page from before can still ask


def test_both_are_behind_the_lock_of_the_window(me):
    app = web_app.create_app(window="the-secret")
    outside = TestClient(app, base_url=HERE, client=("127.0.0.1", 5000))
    inside = TestClient(app, base_url=HERE, client=("127.0.0.1", 5000), cookies={gate.WINDOW: "the-secret"})
    for path in ("/live", "/live/now"):
        assert outside.get(path).status_code == 401 and outside.get(path).text.strip() == gate.NOT_OURS
        assert inside.get(path).status_code == 200
    far = TestClient(app, base_url=HERE, client=("192.168.1.9", 5000), cookies={gate.WINDOW: "the-secret"})
    assert far.get("/live/now").status_code == 403


# What the refresh never does


def test_the_refresh_only_reads(page, conn, ready, brand, draft, works, monkeypatch):
    yes(conn, draft)
    mail(conn, draft)
    db.note(conn, "problem", "There is no connection.")
    db.note(conn, "agent_seen", json.dumps({"who": "Claude", "command": "status", "at": MONDAY.isoformat()}))
    conn.execute("INSERT INTO replies(brand_id,text,created_at) VALUES (?,'Hello','2030-01-07T10:00:00+00:00')", (brand,))
    message(conn, brand, "ready")
    approval.agent_wrote(conn, "Claude", "offer")
    loud = lambda what: lambda *a, **k: pytest.fail(f"The refresh wanted {what}.")
    for thing, names, what in (
        (keys, "_find _store _drop saved slots", "the Keychain"), (sender, "_password reading overview missing open_box start", "the Keychain or a mailbox"),
        (sender.Gmail, "_smtp _reader _open send", "a mailbox"), (smtplib, "SMTP_SSL", "a mailbox"), (socket, "create_connection getaddrinfo", "the internet"),
        (socket.socket, "connect", "the internet"), (web, "Reader system_resolver", "a website"), (lanes, "ask overview", "an AI"),
        (claude, "find status ask _run", "Claude"), (subprocess, "run Popen check_output", "a program"), (connect, "view", "the slow page"),
        (exclusions, "sync hit named_in", "the slow check of the list"), (memory, "learn find", "the search"),
        (db, "connect step", "a writing database"),
    ):  # fmt: skip
        for name in names.split():
            monkeypatch.setattr(thing, name, loud(what), raising=True)
    before, changes = list(conn.iterdump()), conn.execute("PRAGMA data_version").fetchone()[0]
    for _ in range(3):
        got = page.get("/live/now")
        assert got.status_code == 200 and "Clay &amp; Moon" in got.text
    assert list(conn.iterdump()) == before and conn.execute("PRAGMA data_version").fetchone()[0] == changes  # no other connection wrote


def test_the_database_itself_refuses_a_change_from_this_page(home):
    with live._reading() as conn, pytest.raises(sqlite3.OperationalError, match="readonly"):
        db.note(conn, "x", "y")


def test_a_broken_list_shows_at_once_and_is_not_read_again_and_again(page, monkeypatch):
    real, reads = exclusions.read, []
    monkeypatch.setattr(exclusions, "read", lambda: reads.append(1) or real())
    for _ in range(5):
        assert "do-not-contact" not in page.get("/live/now").text
    assert len(reads) == 1
    good = paths.exclusions().read_text()
    paths.exclusions().write_text("nonsense\n")
    for _ in range(3):
        assert "The first line of exclusions.csv must be" in page.get("/live/now").text
    assert len(reads) == 2
    html = page.get("/live").text
    assert "Until then no email gets a yes" in html and html.count('class="notice bad"') == 1  # and not a second time on top
    paths.exclusions().unlink()
    assert "list is missing" in page.get("/live/now").text
    paths.exclusions().write_text(good)
    assert "do-not-contact" not in page.get("/live/now").text


def test_changed_settings_count_at_once_and_the_same_ones_are_read_one_time(page, conn, monkeypatch):
    real, reads = profile.load, []
    monkeypatch.setattr(profile, "load", lambda: reads.append(1) or real())
    for _ in range(4):
        page.get("/live/now")
    assert len(reads) == 1
    onboard.change(offer="")
    sender.setup(conn)
    assert "Set up is not finished: what you offer." in page.get("/live/now").text


def test_settings_that_cannot_be_read_are_said(page):
    paths.settings().write_text("{")
    assert "settings.json cannot be read" in page.get("/live/now").text and page.get("/live").status_code == 200


# What waits


def test_what_waits_is_counted(page, conn, ready, brand, draft):
    assert waits(page) == {"/scout?show=new": 0, "/writer": 1, "/writer?show=approved": 0, "/auditor": 0, "/ask": 0,
                           "/writer?show=messages": 0}  # fmt: skip
    conn.execute("INSERT INTO brands(name,created_at) VALUES ('Tide','2030')")
    yes(conn, draft)
    for name in ("offer", "voice"):
        approval.agent_wrote(conn, "Claude", name)
    got = waits(page)
    assert (got["/scout?show=new"], got["/writer"], got["/writer?show=approved"], got["/ask"]) == (1, 0, 1, 2)
    db.note(conn, approval.AGENT_WROTE, "damaged")
    assert waits(page)["/ask"] == "all" and card(page, "Scout")["waits"] == "Your decision about 1 new brand."


def message(conn, brand, status, channel="instagram"):
    n = conn.execute("INSERT INTO messages(brand_id,channel,body,created_at) VALUES (?,?,'Hi','2030-01-07')", (brand, channel)).lastrowid
    if status == "approved":
        conn.execute("UPDATE messages SET status='approved', approved_mark='x', approved_at='2030-01-07' WHERE id=?", (n,))


YOU_SEND, YOU_READ = "Messages with your yes that you copy and send", "Replies to read, no answer now"


def test_messages_are_counted_when_their_table_is_there(page, conn, brand):
    assert waits(page)["/writer?show=messages"] == 0
    for status, channel in (("ready", "instagram"), ("ready", "linkedin"), ("approved", "linkedin")):
        message(conn, brand, status, channel)
    assert waits(page)["/writer?show=messages"] == 2 and row(page, YOU_SEND) == 1
    conn.execute("DROP TABLE messages")  # a data file from before, that only this page has opened
    assert page.get("/live/now").status_code == 200 and waits(page)["/writer?show=messages"] == 0


def test_replies_without_an_answer_are_the_same_ones_as_for_the_agents(page, conn, me, brand):
    same = lambda: waits(page)["/auditor"] == len(list(agent._open_answers(conn, me)))
    wrote = lambda b, at: conn.execute("INSERT INTO replies(brand_id,text,created_at) VALUES (?,'Hello',?)", (b, at))
    answered = lambda b, at: conn.execute("INSERT INTO drafts(brand_id,kind,subject,body,created_at) VALUES (?,'reply','Re','Hi',?)", (b, at))
    other = conn.execute("INSERT INTO brands(name,created_at) VALUES ('Tide','2030')").lastrowid
    gone = conn.execute("INSERT INTO brands(name,status,created_at) VALUES ('Old','stopped','2030')").lastrowid
    for b in (brand, other, gone):
        wrote(b, "2030-01-01T10:00:00+01:00")
    assert waits(page)["/auditor"] == 2 and same()
    answered(brand, "2030-01-01T09:00:00+00:00")  # the same moment, in another time zone
    assert waits(page)["/auditor"] == 1 and same()
    wrote(brand, "2030-01-02T10:00:00+01:00")
    assert waits(page)["/auditor"] == 2 and same()


@pytest.mark.parametrize("words", ["This is a scam. I am angry.", "I am out of office until Monday. This is an automatic reply."])
def test_a_reply_that_gets_no_draft_does_not_ask_for_one(page, conn, me, brand, words):
    auditor.add_reply(conn, brand, words)
    assert "/do/replies/1/answer" not in page.get("/auditor").text
    assert waits(page)["/auditor"] == 0 and row(page, YOU_READ) == 1 and list(agent._open_answers(conn, me)) == []
    assert card(page, "Auditor")["waits"] == "Your look at 1 reply. The app drafts no answer there now."
    auditor.add_reply(conn, brand, "Hello again. Please tell me more.")
    assert waits(page)["/auditor"] == 1 and row(page, YOU_READ) == 0 and card(page, "Auditor")["waits"].endswith("Press Draft an answer.")
    replies.suspect(conn, db.one(conn, "SELECT * FROM replies ORDER BY id DESC"), "doubt")  # an AI saw a no there
    assert waits(page)["/auditor"] == 0 and row(page, YOU_READ) == 1 and list(agent._open_answers(conn, me)) == []


@pytest.mark.parametrize("words", ["Not interested, thanks.", "Never write to me again."])
def test_nothing_waits_after_a_no(page, conn, me, brand, words):
    auditor.add_reply(conn, brand, words)
    assert "/do/replies/1/answer" not in page.get("/auditor").text and "on your do-not-contact list now" in page.get("/live").text
    assert waits(page)["/auditor"] == 0 and row(page, YOU_READ) == 0 and list(agent._open_answers(conn, me)) == []


def test_a_message_with_your_yes_still_waits(page, conn, brand):
    message(conn, brand, "ready")
    assert card(page, "Writer")["waits"] == "Your yes or no to 1 message." and row(page, YOU_SEND) == 0
    conn.execute("UPDATE messages SET status='approved', approved_mark='x', approved_at='2030-01-07'")
    assert row(page, YOU_SEND) == 1 and not view(page)["say"].endswith("Nothing waits.")


def test_a_brand_that_waits_for_your_look_is_no_nothing(page, conn, me, brand):
    say = "Brands where the Writer waits for your look"
    assert row(page, say) is None
    profile.save(replace(me, look_first=True))
    assert row(page, say) == 1 and view(page)["say"].endswith("1 kind of work waits.")
    conn.execute("DROP TABLE followers")  # a data file from before
    assert page.get("/live/now").status_code == 200 and row(page, say) is None


def test_many_replies_are_read_only_once(page, conn, monkeypatch):
    for n in range(600):  # more than the app remembers for the pages
        b = conn.execute("INSERT INTO brands(name,created_at) VALUES (?,'2030')", (f"Shop {n}",)).lastrowid
        conn.execute("INSERT INTO replies(brand_id,text,created_at) VALUES (?,?,'2030-01-02')", (b, f"Tell me more, please. {n}"))
    assert waits(page)["/auditor"] == 600
    monkeypatch.setattr(replies, "read", lambda *_: pytest.fail("This reply was read again."))
    assert waits(page)["/auditor"] == 600


# What the agents do


def test_slow_work_shows_with_its_agent_and_its_time(page, conn, brand, now, monkeypatch):
    hold = threading.Event()
    monkeypatch.setattr(scout, "look", lambda c, b: hold.wait(5) and {"facts": 0, "say": "Read 1 page."})
    page.press(f"/do/brands/{brand}/look")
    try:
        assert card(page, "Scout")["now"] == "Scout reads the website of Clay & Moon." and not card(page, "Writer")["now"]
        now[0] += timedelta(seconds=130)
        html = page.get("/live/now").text
        assert "It began at 11:01, 2 minutes ago." in html and "much longer than normal" not in html
        now[0] += timedelta(seconds=live.LONG)
        assert "This work takes much longer than normal: Scout reads the website of Clay &amp; Moon." in page.get("/live/now").text
        assert 'id="working"' not in page.get("/live").text and 'id="working"' in page.get("/scout").text  # Live renews itself in parts
    finally:
        hold.set()
        page.rest()
    done = card(page, "Scout")
    assert not done["now"] and done["last"]["say"] == "Clay & Moon: Read 1 page." and done["last"]["at"][:16] == clock.iso()[:16]
    for _ in range(3):
        page.get("/live/now")
    assert "Read 1 page." in page.get("/scout").text  # the refresh does not eat the one-time message of the next page


def test_work_that_broke_is_said_too(page, conn, brand, monkeypatch):
    def broken(*_):
        raise RuntimeError("private words")

    monkeypatch.setattr(scout, "look", broken)
    page.press(f"/do/brands/{brand}/look", referer="/ask", follow=False)
    page.rest()
    for _ in range(2):
        assert view(page)["trouble"] == ["Scout had a problem with Clay & Moon. This did not work. See app.log in the logs folder."]
    assert "See app.log" in page.get("/scout").text and "private words" not in page.get("/live").text  # the next page says it one time, and Live keeps it


def test_ask_the_brain_and_meet_say_what_they_do(page, conn, monkeypatch):
    seen = []
    monkeypatch.setattr(memory, "answer", lambda q, found: seen.append(card(page, "Ask your Brain")["now"]) or [{"text": "Yes.", "from": []}])
    page.press("/do/answer", referer="/ask", q="my secret question")
    assert seen == ["Waits for the short answer of an AI."]
    page.press("/do/meet/note", referer="/meet", title="My secret call", text="They like films.")
    ask, met = card(page, "Ask your Brain"), card(page, "Meet")
    assert not ask["now"] and ask["last"]["say"].startswith("Wrote a short answer") and met["last"]["say"] == "Saved your notes about a call."
    assert "secret" not in page.get("/live/now").text


def test_a_failed_question_does_not_look_busy_for_ever(page, monkeypatch):
    def off(*_):
        raise lanes.LanesOff("off")

    monkeypatch.setattr(memory, "answer", off)
    page.press("/do/answer", referer="/ask", q="lamps")
    assert not card(page, "Ask your Brain")["now"] and not card(page, "Ask your Brain")["last"]


def test_follow_ups_are_the_only_work_that_opening_a_page_starts(page, conn):
    page.get("/live")
    assert "That is not done yet today" in card(page, "Writer")["starts"] and not db.note(conn, "followups_day")
    page.get("/")
    assert "That is done for today" in card(page, "Writer")["starts"]


def test_what_happened_last_shows_an_ai_agent_too(page, conn):
    for n in range(9):
        db.step(conn, "Claude", f"Step {n}.")
    db.note(conn, "agent_seen", json.dumps({"who": "Claude", "command": "status", "at": clock.iso()}))
    html = page.get("/live/now").text
    assert "Step 8." in html and "Step 3." in html and html.index("Step 3.") < html.index("Older steps") < html.index("Step 2.") and "Claude was here today at 11:01." in html


# When the next email may go


def test_why_no_email_may_go(page, conn, ready, draft, monkeypatch):
    say = lambda: card(page, "Sender")["waits"]
    assert say() == "No email with your yes waits, so nothing goes out."
    approval.agent_wrote(conn, "Claude", "offer")
    assert say().startswith("You did not read the answers of an AI agent")
    db.note(conn, "inbox:studio@example.com", "7:1")
    assert "cannot look into studio@example.com" in say()
    conn.execute("DELETE FROM note WHERE key LIKE 'inbox:%'")
    conn.execute("UPDATE test SET ok=0")
    assert say() == "No Gmail account passed its test yet. Press Test in Settings."
    conn.execute("UPDATE test SET ok=1")
    onboard.change(accounts=[{"address": ONE, "daily_limit": 0}])
    assert say().startswith("Every Gmail account that works is off.")
    onboard.change(accounts=[])
    assert say().startswith("There is no Gmail account yet.")
    onboard.change(offer="")
    assert say() == "Set up is not finished: what you offer."
    paths.exclusions().write_text("nonsense\n")
    assert say() == "The do-not-contact list cannot be read, so no email goes out."
    approval.pause(conn, "Google wrote to you.")
    assert say() == "Email is stopped: Google wrote to you."
    monkeypatch.setenv("BRAIN_NO_SEND", "1")
    assert say() == sender.SWITCHED_OFF


@pytest.mark.parametrize(("at", "hours", "words"), [
    ("2030-01-07T11:00", (10, 18, [0, 1, 2, 3, 4]), "The next email may go now."),
    ("2030-01-07T08:30", (10, 18, [0, 1, 2, 3, 4]), "The next email may go today at 10:00. Emails go out from 10:00 to 18:00, Monday to Friday."),
    ("2030-01-07T18:00", (10, 18, [0, 1, 2, 3, 4]), "The next email may go tomorrow at 10:00."),
    ("2030-01-11T19:00", (10, 18, [0, 1, 2, 3, 4]), "The next email may go on Monday at 10:00."),
    ("2030-01-07T18:30", (10, 18, [0]), "The next email may go on 2030-01-14 at 10:00."),
])  # fmt: skip
def test_the_next_email_in_the_sending_hours(page, conn, ready, draft, works, now, at, hours, words):
    yes(conn, draft)
    onboard.change(opens=hours[0], closes=hours[1], weekdays=hours[2])
    now[0] = datetime.fromisoformat(at).astimezone()
    assert card(page, "Sender")["waits"].startswith(words)
    assert sender.is_open(profile.load()) == words.endswith("may go now.")  # the Sender itself says the same


def test_the_next_email_after_the_gap_the_limit_and_the_day(page, conn, ready, draft, works, now):
    say = lambda: card(page, "Sender")["waits"]
    yes(conn, draft)
    db.note(conn, "next", str(clock.epoch() + 300))
    assert say() == "The next email may go today at 11:06. There are always 3 to 7 minutes between two emails."
    onboard.change(closes=11)
    assert say() == "The next email may go tomorrow at 06:00. Emails go out from 6:00 to 11:00, every day."
    onboard.change(closes=22)
    now[0] += timedelta(minutes=5)
    assert say() == "The next email may go now."
    for n in range(100, 105):  # five emails left today, and this account may send five
        mail(conn, n, "proven")
    assert say().startswith("The next email may go tomorrow at 06:00. The limit of today is reached.")
    conn.execute("DELETE FROM mail WHERE draft_id>101")
    assert say() == "The next email may go now."
    onboard.change(daily_total=2)
    assert say().startswith("The next email may go tomorrow at 06:00. The limit of today is reached.")
    conn.execute("UPDATE drafts SET send_on='2030-01-10'")
    assert say().startswith("The next email may go on Thursday at 06:00. That is the day of the next follow-up.")
    conn.execute("INSERT INTO held SELECT id,approved_at,'Clay','x','Why',0,'x' FROM drafts")
    assert say() == "The Sender holds back every email that waits. Open Sender to see why." and waits(page)["/sender"] == 1


def test_a_resting_sender_says_that_only_you_start_it(page, conn, ready, draft):
    yes(conn, draft)
    mine = card(page, "Sender")
    assert mine["now"] == "Rests." and mine["waits"] == "Nothing goes out until you press Start sending. Then: The next email may go now."
    assert not view(page)["trouble"]


def test_a_mac_where_the_sender_was_never_opened(page, conn, draft):
    assert card(page, "Sender")["waits"] == "No email with your yes waits, so nothing goes out."
    yes(conn, draft)
    assert waits(page)["/writer?show=approved"] == 1 and card(page, "Sender")["waits"] == "Open Sender to see if it is ready."


# What seems stuck


def test_a_sender_that_still_runs_after_a_stop_does_not_say_that_it_works(page, conn, ready, draft, works):
    yes(conn, draft)
    assert "The Sender works." in view(page)["say"]
    approval.pause(conn, "The email to mira@shop2.example.com came back.")
    seen = view(page)
    assert card(page, "Sender")["now"] == "Email is stopped, so nothing goes out." and "Email is stopped." in seen["say"] and "The Sender works." not in seen["say"]
    mail(conn, draft)
    assert card(page, "Sender")["now"] == "Sends the email to Clay & Moon."


def test_a_sender_whose_program_is_gone(page, conn, ready, draft, now, monkeypatch):
    yes(conn, draft)
    monkeypatch.setattr(sender, "start", lambda c: True)
    page.press("/do/sender/start", referer="/sender")
    assert not view(page)["trouble"] and card(page, "Sender")["now"] == "Starts."  # it needs a moment
    now[0] += timedelta(seconds=live.FRESH)
    assert view(page)["trouble"] == ["The Sender was started, but it does not work any more. 1 email with your yes still waits. Open Sender and press Start sending."]
    with (paths.home() / "sender.lock").open("a") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        assert not view(page)["trouble"] and card(page, "Sender")["now"] == "Works, and waits for the next moment to send."
    mail(conn, draft)
    assert [x[:55] for x in view(page)["trouble"]] == ["The Sender ended while the email to Clay & Moon was on "]
    with (paths.home() / "sender.lock").open("a") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        assert card(page, "Sender")["now"] == "Sends the email to Clay & Moon."
    page.press("/do/sender/stop", referer="/sender")
    assert view(page)["trouble"][0] == "Email is stopped. You pressed stop."


def test_a_problem_that_stays(page, conn, ready, works, now):
    db.note(conn, "problem", "There is no connection to Gmail.")
    db.step(conn, "Sender", "There is no connection to Gmail.", "stuck")
    assert view(page)["trouble"] == ["The Sender has a problem. There is no connection to Gmail."]  # said one time, not two times
    for _ in range(11):
        now[0] += timedelta(seconds=live.LOOKS)
        last = view(page)["trouble"][0]
    assert last.endswith("It has been like this since 11:01 or longer.")
    now[0] += timedelta(hours=2)  # nobody looked, so nobody knows
    assert view(page)["trouble"][0].endswith("no connection to Gmail.")
    db.note(conn, "problem", "")
    assert not [x for x in view(page)["trouble"] if x.startswith("The Sender has a problem")]


def test_a_last_step_that_did_not_work(page, conn, now):
    db.step(conn, "Scout", "The website does not open.", "stuck", "Clay & Moon")
    assert view(page)["trouble"] == ["Scout had a problem with Clay & Moon. The website does not open."]
    assert '<span class="tag bad">Look</span>' in page.get("/live/now").text
    now[0] += timedelta(days=1, minutes=1)
    assert not view(page)["trouble"] and card(page, "Scout")["last"]["state"] == "stuck"  # an old one stands only on its card
    db.step(conn, "Scout", "Again.", "stuck")
    db.step(conn, "Scout", "Read 1 page.")
    assert not view(page)["trouble"]


def test_after_open_again_the_stop_is_no_problem_any_more(page, conn):
    page.press("/do/sender/stop", referer="/sender")
    assert view(page)["trouble"] == ["Email is stopped. You pressed stop."]
    page.press("/do/sender/resume", referer="/sender")
    assert not view(page)["trouble"] and card(page, "Sender")["last"]["say"].startswith("Email is open again")


def test_words_that_only_say_what_starts_are_not_the_last_finished_work(page, conn):
    db.step(conn, "Sender", "Sent. The email was found in the Sent folder.", "found", "Clay & Moon")
    for say in ("The Sender has started at 11:00.", "Waiting. The next email goes at 11:05 or later.", "Sending the email from robin@example.com."):
        db.step(conn, "Sender", say)
    assert card(page, "Sender")["last"]["say"].startswith("Sent.")


# Safe words


def test_words_from_outside_can_never_become_code(page, conn, ready, brand, draft, works):
    conn.execute("UPDATE brands SET name=?", (BAD,))
    for who in ("Scout", "Claude", BAD):
        db.step(conn, who, BAD, "stuck", BAD)
    mail(conn, draft)
    conn.execute("UPDATE mail SET brand=?", (BAD,))
    db.note(conn, "problem", BAD)
    page.app.state.jobs.about, page.app.state.jobs.label = ("Scout", clock.epoch()), f'Scout reads "{BAD}'
    html = page.get("/live").text
    page.app.state.jobs.label = ""
    assert BAD not in html and html.count("&lt;script&gt;alert(1)") > 8
    assert re.search(r'<div id="live-now" data-at="[\d:]+" data-say="[^"<>]*">', html)


# The script of the page

JSC = Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc")
STAGE = r"""
let clock = 0, jobs = [], n = 0, out = [], asked = 0, open = 0, most = 0, answer = "a", held = null, scrolled = [];
Date.now = () => clock;
const setTimeout = (f, ms) => { jobs.push({ n: ++n, at: clock + ms, f }); return n; };
const clearTimeout = (id) => { jobs = jobs.filter((x) => x.n !== id); };
const flush = async () => { for (let i = 0; i < 30; i++) await null; };
// Lets the time go by, one timer after the other.
const pass = async (ms) => {
  const end = clock + ms;
  for (;;) {
    const next = jobs.filter((x) => x.at <= end).sort((a, b) => a.at - b.at || a.n - b.n)[0];
    if (!next) break;
    jobs = jobs.filter((x) => x !== next); clock = next.at; next.f(); await flush();
  }
  clock = end;
};
const link = (href) => ({ href, getAttribute() { return this.href; }, focus(how) { held = this; out.push(["focus", href, how.preventScroll]); } });
class Piece {
  constructor(name, html, links = []) { this.dataset = { piece: name }; this.innerHTML = html; this.className = "card"; this.links = links; this.childNodes = [this]; this.swaps = 0; }
  contains(x) { return this.links.includes(x); }
  replaceChildren(from) { this.innerHTML = from.innerHTML; this.links = from.links; this.swaps += 1; window.scrollY = 5; }
  querySelectorAll() { return this.links; }
}
const part = (at, say, pieces) => ({ dataset: { at, say }, pieces, querySelectorAll() { return pieces; } });
const pieces = [new Piece("one", "1", [link("/scout")]), new Piece("two", "2")];
const main = { focus(how) { held = main; out.push(["focus", "main", how.preventScroll]); } };
const els = { "live-now": part("11:00:00", "Quiet.", pieces), "live-at": { textContent: "", className: "" }, "live-said": { textContent: "" }, main };
const on = {};
const document = { hidden: false, addEventListener: (x, f) => { on[x] = f; }, getElementById: (x) => els[x] || null, querySelectorAll: () => [],
  get activeElement() { return held; } };
const window = { addEventListener() {}, scrollY: 70, scrollTo(x, y) { this.scrollY = y; scrolled.push(y); } };
class AbortController { constructor() { this.signal = { stops: [] }; } abort() { this.signal.stops.forEach((f) => f()); } }
let news = null;
class DOMParser { parseFromString() { return { getElementById: () => news }; } }
const fetch = (to, how) => {
  asked += 1; open += 1; most = Math.max(most, open);
  if (to !== "/live/now") out.push(["asked", to]);
  const done = (x) => { open -= 1; return x; };
  if (answer === "slow") return new Promise((_, no) => how.signal.stops.push(() => { done(); no(new Error("late")); }));
  if (answer === "down") { done(); return Promise.reject(new Error("down")); }
  return Promise.resolve(done({ ok: answer !== "locked", text: async () => "x" }));
};
"""


def run_js(tries, stage=""):
    """The real script of the pages, run by the engine of Safari with a small stand-in for the page."""
    if not JSC.exists():
        pytest.skip("Only on a Mac.")
    script = Path(web_app.__file__).with_name("static").joinpath("brain.js").read_text(encoding="utf-8")
    code = f"{STAGE}\n{stage}\n{script}\n(async () => {{ {tries} }})().then(() => print(JSON.stringify(out)), (e) => print('WRONG ' + e + e.stack));"
    done = REAL_POPEN([str(JSC), "-e", code], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    said, wrong = done.communicate(timeout=20)
    assert done.returncode == 0 and said.startswith("["), said + wrong
    return json.loads(said)


def test_the_script_changes_only_what_is_new_and_keeps_your_place():
    out = run_js("""
      held = pieces[0].links[0];
      news = part("11:00:02", "Quiet.", [new Piece("one", "1", [link("/scout")]), new Piece("two", "2")]);
      await pass(2000);
      out.push(pieces.map((p) => p.swaps), asked, scrolled.length, els["live-at"].textContent);
      news = part("11:00:04", "Quiet.", [new Piece("one", "1b", [link("/writer"), link("/scout")]), new Piece("two", "2")]);
      await pass(2000);
      out.push(pieces.map((p) => p.swaps), pieces[0].innerHTML, window.scrollY);
      news = part("11:00:06", "Quiet.", [new Piece("one", "1c", []), new Piece("two", "2")]);
      await pass(2000);
      out.push(pieces.map((p) => p.swaps), window.scrollY);
    """)
    assert out == [[0, 0], 1, 0, "Up to date. This page renews itself. Looked at 11:00:02.", ["focus", "/scout", True], [1, 0], "1b", 70, ["focus", "main", True], [2, 0], 70]


def test_the_script_rests_while_the_window_is_hidden_and_never_asks_two_times_at_once():
    out = run_js("""
      news = part("11:00:02", "Quiet.", []);
      await pass(10000); out.push(asked);
      document.hidden = true; on.visibilitychange(); await pass(60000); out.push(asked);
      document.hidden = false; on.visibilitychange(); await flush(); out.push(asked);
      await pass(4000); out.push(asked);
      answer = "slow"; await pass(2000); out.push(open);
      for (let i = 0; i < 4; i++) { document.hidden = !document.hidden; on.visibilitychange(); await pass(500); }
      out.push(most, asked, jobs.length);
      answer = "a"; await pass(8000); await pass(4000); out.push(open, most, jobs.length);
    """)
    assert out == [5, 5, 6, 8, 1, 1, 9, 1, 0, 1, 1]


@pytest.mark.parametrize("wrong", ["down", "locked"])
def test_the_script_waits_longer_after_a_failure_and_says_so(wrong):
    out = run_js(f"""
      news = part("11:00:02", "Quiet.", []);
      await pass(2000); answer = "{wrong}"; asked = 0;
      await pass(2000); out.push(asked, els["live-at"].textContent, els["live-at"].className);
      const at = []; for (let i = 0; i < 100; i++) {{ const was = asked; await pass(1000); if (asked > was) at.push(clock / 1000); }}
      out.push(at, els["live-said"].textContent);
      answer = "a"; await pass(30000); out.push(els["live-at"].className, els["live-said"].textContent);
      asked = 0; await pass(10000); out.push(asked);
    """)
    assert out[0] == 1 and out[1].startswith("Not up to date. The last news came at 11:00:02.") and out[2] == "notice warn"
    assert out[3] == [8, 16, 32, 62, 92] and out[4] == "This page is not up to date."
    assert out[5:] == ["soft", "Quiet.", 5]


def test_a_screen_reader_hears_a_change_and_not_each_look():
    out = run_js("""
      news = part("x", "Quiet.", []);
      await pass(20000); out.push(els["live-said"].textContent);
      news = part("x", "Scout works.", []); await pass(2000); out.push(els["live-said"].textContent);
      news = part("x", "Scout is done.", []); await pass(4000); out.push(els["live-said"].textContent);
      await pass(12000); out.push(els["live-said"].textContent);
    """)
    assert out == ["", "Scout works.", "Scout works.", "Scout is done."]


def test_the_short_line_for_a_screen_reader_does_not_change_with_the_time(page, conn, now):
    first = view(page)["say"]
    now[0] += timedelta(seconds=40)
    assert view(page)["say"] == first == "No slow work runs. The Sender rests. Nothing waits."
    conn.execute("INSERT INTO brands(name,created_at) VALUES ('Tide','2030')")
    assert view(page)["say"] == "No slow work runs. The Sender rests. 1 kind of work waits."


# Older steps, and what did not work


def test_older_steps_are_one_press_away(page, conn):
    for n in range(80):
        db.step(conn, "Scout", f"Step number {n}.")
    seen = view(page)
    assert [s["say"] for s in seen["steps"]] == [f"Step number {n}." for n in range(79, 73, -1)] and len(seen["older"]) == live.OLDER - live.LAST
    html = page.get("/live").text
    assert "<summary>Older steps</summary>" in html and "Step number 20." in html and "Step number 19." not in html
    # The closed part itself is no piece, so it stays open when the page renews itself.
    assert re.search(r'<details><summary>Older steps</summary><div data-piece="older">', page.get("/live/now").text)


def test_the_list_of_steps_keeps_3000(conn):
    conn.executemany("INSERT INTO steps(who,state,say,brand,at) VALUES ('Scout','done',?,'','2030-01-01T10:00:00')", [(str(n),) for n in range(3100)])
    db.step(conn, "Scout", "The last one.")
    assert db.scalar(conn, "SELECT count(*) FROM steps") == 3000


def test_a_problem_stays_until_the_same_work_goes_well_or_you_hide_it(page, conn, brand, now):
    assert "What did not work" not in page.get("/live").text and "did not work" not in page.get("/").text
    db.step(conn, "Scout", "The website did not answer.", "stuck", "Clay & Moon")
    db.step(conn, "Scout", "Read another website.", brand="Tin Kettle")  # work for somebody else ends nothing
    db.step(conn, "App", "The backup did not work.", "stuck")
    found = live.problems(conn)
    assert [(p["who"], p["brand_id"], p["again"]) for p in found] == [("App", 0, ""), ("Scout", brand, "look")]
    html = page.get("/live").text
    assert f'action="/do/brands/{brand}/look"' in html and f'href="/brands/{brand}"' in html and '2 things did not work. <a href="/live#problems">' in page.get("/").text
    page.press(f"/do/problems/{found[0]['id']}/hide", referer="/live")
    assert [p["who"] for p in live.problems(conn)] == ["Scout"] and db.scalar(conn, "SELECT count(*) FROM steps WHERE who='App'") == 1
    db.step(conn, "Scout", "Read 2 pages.", brand="Clay & Moon")
    assert live.problems(conn) == []
    db.step(conn, "App", "The backup did not work again.", "stuck")  # a new problem is no hidden one
    assert len(live.problems(conn)) == 1
    now[0] += timedelta(days=31)
    assert live.problems(conn) == []
    assert "This line is gone." in page.press("/do/problems/999/hide", referer="/live").text


def test_a_problem_of_two_companies_with_one_name_leads_to_none_of_them(conn, brand):
    conn.execute("INSERT INTO brands(name,created_at) VALUES ('Clay & Moon','x')")
    db.step(conn, "Writer", "It did not work.", "stuck", "Clay & Moon")
    assert [(p["brand_id"], p["again"]) for p in live.problems(conn)] == [(0, "")]


@pytest.mark.parametrize("error", [ValueError("The website did not answer."), RuntimeError("odd")])
def test_a_press_that_failed_is_listed_with_its_company(page, conn, brand, monkeypatch, error):
    def broken(*a, **k):
        raise error

    monkeypatch.setattr(scout, "look", broken)
    page.press(f"/do/brands/{brand}/look")
    page.rest()
    jobs_done = [t.join(5) for t in threading.enumerate() if t.name == "job"]
    assert not any(jobs_done) and [(p["brand"], p["brand_id"]) for p in live.problems(conn)] == [("Clay & Moon", brand)]


def test_live_hears_each_part_of_the_work(conn, me, brand):
    from test_scout import SITE, site

    heard = []
    conn.execute("UPDATE brands SET website=? WHERE id=?", (SITE, brand))
    was = db.tell.set(lambda label, who: heard.append((who, label)))
    scout.look(conn, brand, http=site())
    assert heard == [("Scout", "Looking for facts about Clay & Moon"), ("Scout", "Looking if Clay & Moon fits")]
    from brain import writer

    writer.write_first(conn, brand)
    db.tell.reset(was)
    assert heard[-1] == ("Auditor", "Checking the email to Clay & Moon")
