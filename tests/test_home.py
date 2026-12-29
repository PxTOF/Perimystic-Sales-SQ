"""Home: four true numbers, one next step, the three buttons on each text, what happens now, and Start finding clients."""

from __future__ import annotations

import html
import json
import re
import smtplib
import socket
import subprocess
import threading
from dataclasses import replace
from datetime import datetime, timedelta

import pytest
from ai import GOOD_AUDIT
from conftest import BODY
from test_app import BAD, HERE, Page, alone, jobs_end  # noqa: F401
from test_first_screen import brand as add
from test_first_screen import email, gmail, opened, words
from test_live import run_js
from test_messages import GOOD, put
from test_scout import site

from brain import (
    approval,
    auditor,
    clock,
    db,
    exclusions,
    finder,
    keys,
    lanes,
    live,
    messages,
    onboard,
    paths,
    profile,
    scout,
    search,
    sender,
    share,
    today,
    web,
    writer,
)

NOON = datetime(2030, 1, 7, 11, 0).astimezone()
HELPERS = re.compile(r"\b(?:Scout|Writer|Sender|Auditor)\b")
FACT = "The clay lamp is made by hand in small batches."


@pytest.fixture
def now(monkeypatch):
    at = [NOON]
    monkeypatch.setattr(clock, "now", lambda: at[0])
    return at


@pytest.fixture
def page(me, now, monkeypatch):
    monkeypatch.delenv("BRAIN_NO_SEND", raising=False)
    web._last.clear()
    return Page()


@pytest.fixture
def started(monkeypatch):
    """The Sender can start, but it is only a list."""
    began = []
    monkeypatch.setattr(sender, "start", lambda c: began.append(len(sender.waiting(c))) or True)
    return began


def one(conn, name="Clay & Moon", mail="mira@claymoon.example.com"):
    """A good brand with one email that waits for a yes."""
    return email(conn, add(conn, name, email=mail))


def row(conn, i):
    return db.one(conn, "SELECT * FROM drafts WHERE id=?", i)


def ig(conn, name="Wool Shop", to="woolshop", body=GOOD):
    """A good brand with a message that can get a yes."""
    b = add(conn, name)
    scout.add_fact(conn, b, FACT, "https://claymoon.example.com")
    messages.save_names(conn, b, f"@{to}", "")
    return put(conn, b, body, to=to)


def card(page, i, kind="email"):
    found = re.search(rf'<article class="card mail" id="{kind}-{i}">.*?</article>', page.get("/").text, re.S)
    return found[0] if found else ""


def buttons(text):
    """What can be pressed before anything is opened, in this order."""
    shut = re.sub(r"(<summary[^>]*>.*?</summary>).*?</details>", r"\1", text, flags=re.S)
    return [words(x) for x in re.findall(r"<(?:button|summary)\b[^>]*>(.*?)</(?:button|summary)>", shut, re.S)]


def fields(text, action):
    form = re.search(rf'<form class="act" method="post" action="{action}".*?</form>', text, re.S)[0]
    return {k: html.unescape(v) for k, v in re.findall(r'<input type="hidden" name="(\w+)" value="([^"]*)">', form) if k != "form_token"}


def press_yes(page, i):
    return page.press("/do/yes", **fields(card(page, i), "/do/yes"))


def told(got):
    return words(re.search(r'<div id="said"><p class="notice \w+" role="\w+">(.*?)</p>', got.text, re.S)[1])


def numbers(page):
    text = page.get("/").text
    return {words(a): (int(n), words(note)) for a, n, note in re.findall(r'<span class="what">(.*?)</span> <strong>(\d+)</strong> <span class="soft">(.*?)</span>', text)}


# The numbers


def test_the_four_numbers_count_what_they_say_and_lead_to_their_lists(page, conn, now):
    assert {k: v[0] for k, v in numbers(page).items()} == {"Brands found today": 0, "Messages ready": 0, "Sent": 0, "Replies": 0}
    gmail(conn)
    old, new = one(conn), one(conn, "Oak Table", "mira@oak.example.com")
    for i, at in ((old, "2029-12-31T23:59:59+00:00"), (new, clock.iso())):
        approval.approve(conn, i, approval.mark(row(conn, i)))
        conn.execute("UPDATE drafts SET status='sent', sent_at=?, sent_via='robin@example.com' WHERE id=?", (at, i))
    scout.add_brand(conn, name="New Shop")
    one(conn, "Tea Shop", "mira@tea.example.com")
    ig(conn)
    auditor.add_reply(conn, row(conn, old)["brand_id"], "Tell me more.")
    conn.execute("INSERT INTO replies(brand_id,text,created_at) VALUES (?,'Old words','2029-01-01T10:00:00+00:00')", (row(conn, old)["brand_id"],))
    assert numbers(page) == {"Brands found today": (1, "New on your list since midnight."), "Messages ready": (2, "They wait for your yes or no."),
                             "Sent": (2, "Emails in all. Today: 1."), "Replies": (2, "In all. Today: 1.")}  # fmt: skip
    text = page.get("/").text
    links = re.findall(r'<li><a href="([^"]+)"><span class="what">', text)
    assert links == ["/scout?show=today", "/writer", "/writer?show=sent", "/auditor"] and all(page.get(x).status_code == 200 for x in links)
    listed = page.get("/scout?show=today").text
    assert "New Shop" in listed and "Oak Table" not in listed and "Sent <span>2</span>" in page.get("/writer").text


def test_the_day_of_the_numbers_begins_at_midnight(page, conn, now):
    now[0] = datetime(2030, 1, 7, 23, 59, 59).astimezone()
    scout.add_brand(conn, name="Late Shop")
    auditor.add_reply(conn, add(conn, "Clay & Moon"), "Tell me more.")
    before = live.home(page.app.state.jobs, page.app.state.watch)["mark"]
    assert numbers(page)["Brands found today"][0] == 1 and "Today: 1." in numbers(page)["Replies"][1]
    now[0] += timedelta(seconds=1)
    assert numbers(page)["Brands found today"][0] == 0 and numbers(page)["Replies"] == (1, "In all. Today: 0.")
    assert live.home(page.app.state.jobs, page.app.state.watch)["mark"] != before, "an open page learns about the new day"
    scout.add_brand(conn, name="Early Shop")
    assert numbers(page)["Brands found today"][0] == 1


def test_messages_by_hand_and_only_messages_ready(page, conn):
    m = ig(conn)
    assert '<a href="/writer?show=messages"><span class="what">Messages ready' in page.get("/").text
    messages.approve(conn, m, messages.mark(db.one(conn, "SELECT * FROM messages WHERE id=?", m)))
    conn.execute("UPDATE messages SET status='sent', sent_at='2030-01-07' WHERE id=?", (m,))
    assert numbers(page)["Sent"] == (0, "Emails in all. Today: 0. You sent 1 message by hand too.") and numbers(page)["Messages ready"][0] == 0


# The texts


def test_an_email_stands_there_in_full_with_exactly_three_buttons(page, conn):
    i = one(conn)
    text = card(page, i)
    assert buttons(text) == ["Yes, send", "Edit", "Do not send"]
    assert "mira@claymoon.example.com" in text and "Mira, the clay lamp at night" in text and html.escape(BODY, quote=False) in html.unescape(text).replace("&", "&amp;")
    assert "nobody checked these words yet" in words(text).lower()


def test_edit_changes_the_words_in_place_and_do_not_send_is_the_no(page, conn, monkeypatch):
    monkeypatch.setattr(lanes, "ask", lambda *a, **k: (_ for _ in ()).throw(lanes.LanesOff("off")))
    i, old = one(conn), None
    old = fields(card(page, i), "/do/yes")["item"]
    assert f'action="/do/drafts/{i}/edit"' in card(page, i)
    page.press(f"/do/drafts/{i}/edit", subject="Mira, one more look", body=BODY)
    page.rest()
    assert row(conn, i)["subject"] == "Mira, one more look" and fields(card(page, i), "/do/yes")["item"] != old
    got = page.press(f"/do/drafts/{i}/edit", subject="", body="My new words")
    assert "Write a subject and a text." in told(got) and '<details class="edit" open data-kept="1">' in got.text and "My new words" in got.text and 'data-kept="1"' in got.text
    got = page.press(f"/do/drafts/{i}/move", **fields(card(page, i), f"/do/drafts/{i}/move"))
    assert row(conn, i)["status"] == "rejected" and "You said no." in told(got) and not card(page, i)
    got = page.press(f"/do/drafts/{i}/edit", subject="Hi", body="Words for a text that is gone")
    assert "These words were not saved" in got.text and "Words for a text that is gone" in got.text, "nothing that you typed is lost"


def test_at_most_three_texts_and_the_ones_that_cannot_go_come_last(page, conn):
    shut = one(conn)
    conn.execute("UPDATE brands SET contact_email=''")
    ids = [one(conn, f"Shop {n}", f"mira@shop{n}.example.com") for n in range(4)]
    text = page.get("/").text
    assert re.findall(r'id="email-(\d+)"', text) == [str(i) for i in ids[:3]] and "2 more wait in" in words(text) and f'id="email-{shut}"' not in text
    conn.execute("UPDATE drafts SET status='rejected' WHERE id IN (?,?)", ids[:2])
    assert re.findall(r'id="email-(\d+)"', page.get("/").text) == [str(i) for i in (*ids[2:], shut)] and buttons(card(page, shut)) == ["Edit", "Do not send"]


def test_a_text_that_is_stopped_has_no_yes_and_says_why(page, conn):
    i = one(conn)
    conn.execute("UPDATE drafts SET body=? WHERE id=?", (BODY.replace("One short film", "One free gift, a film"), i))
    text = card(page, i)
    assert buttons(text) == ["Edit", "Do not send"] and "/do/yes" not in text and "Not ready" in text and "from Settings" in text and '<p class="notice bad">' in text
    forged = page.press("/do/yes", item=f"{i}:{approval.mark(row(conn, i))}", others="0")
    assert row(conn, i)["status"] == "ready" and 'class="notice bad"' in forged.text


def test_what_the_check_found_and_the_size_stay_in_sight(page, conn, me):
    i = one(conn)
    found = GOOD_AUDIT | {"broken_rules": ["Never say that we used the product."], "model": "test", "unsupported": [{"text": "A photo may not show", "why": "No proof."}]}
    conn.execute("UPDATE drafts SET audit_json=? WHERE id=?", (json.dumps({"ai": found, "ok": False, "at": clock.iso()}), i))
    profile.save(replace(me, size_min=1_000_000, size_max=2_000_000, size_currency="usd"))
    seen = words(opened(f"<main>{card(page, i)}</main>"))
    for part in ("What the check says", 'Breaks your rule: "Never say that we used the product."', "No proof.", "The size of this brand is not known."):
        assert part in seen, part
    assert buttons(card(page, i))[0] == "Yes, send"
    db.note(conn, "answers_at", clock.iso(clock.epoch() + 60))
    assert "You changed your answers after the app checked this." in words(card(page, i))


def test_a_message_is_never_sent_by_the_app(page, conn, started):
    m = ig(conn)
    text = card(page, m, "message")
    assert buttons(text) == ["Yes, I send it myself", "Edit", "Do not send"] and "@woolshop" in text and "The app never sends it." in text
    page.press(f"/do/messages/{m}/yes", **fields(text, f"/do/messages/{m}/yes"))
    text = card(page, m, "message")
    assert buttons(text) == ["Copy", "I sent it myself"] and not started and f'data-copy="words-{m}"' in text and f'id="words-{m}"' in text
    page.press(f"/do/messages/{m}/sent", **fields(text, f"/do/messages/{m}/sent"))
    assert db.scalar(conn, "SELECT status FROM messages WHERE id=?", m) == "sent" and not card(page, m, "message") and not started


def test_typed_words_for_a_message_that_is_gone_are_given_back(page, conn):
    m = ig(conn)
    page.get("/")
    messages.move(conn, m, "rejected")
    got = page.press(f"/do/messages/{m}/edit", body="My long typed words that I need")
    assert "cannot be changed" in told(got) and "These words were not saved" in got.text and "My long typed words that I need" in got.text


def test_how_many_more_wait_is_counted_from_what_stands_there(page, conn):
    for n in range(5):
        m = ig(conn, f"Shop {n}", f"shop{n}")
        conn.execute("UPDATE messages SET status='approved', approved_mark=?, approved_at='2030-01-01' WHERE id=?", (messages.mark(db.one(conn, "SELECT * FROM messages WHERE id=?", m)), m))
    text = page.get("/").text
    assert text.count('class="card mail"') == 1 and '4 more wait in <a href="/writer?show=messages">Messages</a>' in text
    for n in range(3):
        one(conn, f"Lamp {n}", f"mira@lamp{n}.example.com")
    assert '5 more wait in <a href="/writer">Messages</a>' in page.get("/").text


@pytest.mark.parametrize("name", ["Sender lamps", "Little Sender shop", "Scout goods", "The Writer and Sons"])
def test_the_name_of_a_company_stays(page, name):
    assert today.plain(f"{name} is on your list.") == f"{name} is on your list."
    assert today.plain("The Writer writes. Then Scout reads it, and the Sender holds it back.") == "The app writes. Then the app reads it, and the app holds it back."


def test_a_message_with_your_yes_stands_on_top_and_leaves_room(page, conn):
    first, second = ig(conn), ig(conn, "Tea Shop", "teashop", GOOD.replace("night", "dawn"))
    for m in (first, second):
        conn.execute("UPDATE messages SET status='approved', approved_mark=?, approved_at='2030-01-01' WHERE id=?", (messages.mark(db.one(conn, "SELECT * FROM messages WHERE id=?", m)), m))
    i = one(conn)
    assert re.findall(r'<article class="card mail" id="(\w+-\d+)"', page.get("/").text) == [f"message-{second}", f"email-{i}"]


# Yes, send


def test_yes_send_gives_the_yes_and_starts_the_sender(page, conn, started):
    gmail(conn)
    i = one(conn)
    assert "data-ask" not in re.search(r'<form[^>]*action="/do/yes"[^>]*>', card(page, i))[0]
    got = press_yes(page, i)
    d = row(conn, i)
    assert d["status"] == "approved" and d["approved_mark"] == approval.mark(d) and started == [1] and db.note(conn, "sending_on") == clock.today()
    assert told(got) == "You said yes to this email. Sending has started. The next one goes in a moment." and "Sending starts." in got.text


def batch(page, *ids, **more):
    """Presses the one button of the page Sending for these emails, with what the page says about the others."""
    text = page.get("/sender").text
    form = re.search(r'<form method="post" action="/do/approve".*?</form>', text, re.S)[0]
    items = [x for x in re.findall(r'name="item" value="([^"]+)"', form) if not ids or int(x.split(":")[0]) in ids]
    return form, {"item": items, **{k: re.search(rf'name="{k}" value="([^"]*)"', form)[1] for k in ("start", "others")}, **more}


def test_one_yes_to_the_ticked_emails_starts_the_sending(page, conn, started):
    gmail(conn)
    waits, *ids = [one(conn, f"Shop {n}", f"mira@shop{n}.example.com") for n in range(4)]
    approval.approve(conn, waits, approval.mark(row(conn, waits)))
    form, sent = batch(page, *ids[:2])
    assert "Yes to the ticked emails, and send" in form and "1 other email with your yes goes out too." in form and sent["others"] == "1"
    got = told(page.press("/do/approve", referer="/sender", **sent))
    assert got.startswith("You said yes to 2 emails. Sending has started.") and started == [3] and db.note(conn, "sending_on")
    assert [row(conn, i)["status"] for i in ids] == ["approved", "approved", "ready"]


def test_the_yes_for_many_waits_when_the_check_found_something_in_the_meantime(page, conn, started):
    """The same as with Yes, send on Home, because this press sends too."""
    gmail(conn)
    i, fine = one(conn), one(conn, "Oak Table", "mira@oak.example.com")
    found = {"ai": GOOD_AUDIT | {"broken_rules": ["Never say that we used the product."], "model": "test"}, "ok": False, "at": clock.iso()}
    _, sent = batch(page, i, fine)
    conn.execute("UPDATE drafts SET audit_json=? WHERE id=?", (json.dumps(found), i))
    got = told(page.press("/do/approve", referer="/sender", **sent))
    assert "You said yes to 1 email. 1 did not get a yes: The check found something since you opened the page." in got
    assert row(conn, i)["status"] == "ready" and row(conn, fine)["status"] == "approved" and started == [1]
    form, sent = batch(page, i)
    assert re.search(r'name="item" value="[^"]+">', form) and "Breaks your rule" in form  # no tick stands there before you read it
    page.press("/do/approve", referer="/sender", **sent)
    assert row(conn, i)["status"] == "approved", "you read it now and set the tick, so it is your word"


def test_the_yes_for_many_stays_when_the_sending_cannot_start(page, conn, started, monkeypatch):
    ids = [one(conn, f"Shop {n}", f"mira@shop{n}.example.com") for n in range(5)]
    _, sent = batch(page, *ids[:2])
    db.note(conn, "sending_on", "2030-01-01")
    got = told(page.press("/do/approve", referer="/sender", **sent))
    assert "They cannot go out yet, so they wait. No Gmail account is ready." in got and db.note(conn, "sending_on") == "" and not started
    gmail(conn)
    _, sent = batch(page, ids[2], others="0")  # an old page that did not know the two from before
    assert "page was old. 2 other emails with your yes wait too." in told(page.press("/do/approve", referer="/sender", **sent)) and not started
    approval.pause(conn, "Google wrote to you.")
    form, sent = batch(page, ids[3])
    assert "They cannot go out yet" in form and "Email is stopped: Google wrote to you." in told(page.press("/do/approve", referer="/sender", **sent))
    assert not started and approval.paused(conn)
    approval.resume(conn)

    def full(c):
        raise ValueError("The disk is full.")

    monkeypatch.setattr(sender, "start", full)
    _, sent = batch(page, ids[4])
    got = told(page.press("/do/approve", referer="/sender", **sent))
    assert "The disk is full." in got and db.note(conn, "sending_on") == "" and {row(conn, i)["status"] for i in ids} == {"approved"}


def test_a_single_yes_in_messages_starts_nothing(page, conn, started):
    gmail(conn)
    i = one(conn)
    got = page.press("/do/approve", referer="/writer", item=f"{i}:{approval.mark(row(conn, i))}")
    assert "Nothing leaves until you press Start sending." in told(got) and not started and row(conn, i)["status"] == "approved"


def test_what_the_check_found_after_the_page_was_made_has_to_be_read_first(page, conn, started):
    gmail(conn)
    i, fine = one(conn), one(conn, "Oak Table", "mira@oak.example.com")
    seen, good = fields(card(page, i), "/do/yes"), fields(card(page, fine), "/do/yes")
    found = {"ai": GOOD_AUDIT | {"broken_rules": ["Never say that we used the product."], "model": "test"}, "ok": False, "at": clock.iso()}
    conn.execute("UPDATE drafts SET audit_json=? WHERE id=?", (json.dumps(found), i))
    conn.execute("UPDATE drafts SET audit_json=? WHERE id=?", (json.dumps({"ai": GOOD_AUDIT | {"model": "test"}, "ok": True, "at": clock.iso()}), fine))
    got = page.press("/do/yes", **seen)
    assert "The check found something since you opened the page, so nothing was sent." in told(got) and "Breaks your rule" in got.text
    assert row(conn, i)["status"] == "ready" and not started
    page.press("/do/yes", **good)  # a check that found nothing holds nothing back
    assert row(conn, fine)["status"] == "approved" and started == [1]
    press_yes(page, i)
    assert row(conn, i)["status"] == "approved", "you read it now, so it is your word"


def test_the_sending_can_be_stopped_on_home(page, conn, started):
    gmail(conn)
    i = one(conn)
    assert "/do/sender/stop" not in page.get("/").text
    got = press_yes(page, i)
    assert '/do/sender/stop"' in got.text and '<a class="button quiet" href="/writer?show=approved">' in got.text
    got = page.press("/do/sender/stop")
    assert approval.paused(conn) and "/do/sender/stop" not in page.get("/").text


def test_the_second_yes_gives_the_true_reason(page, conn):
    ids = [one(conn, f"Shop {n}", f"mira@shop{n}.example.com") for n in range(3)]
    for i in ids[:2]:
        got = told(press_yes(page, i))
        assert "No Gmail account is ready." in got and "page was old" not in got and row(conn, i)["status"] == "approved"
    gmail(conn)
    approval.pause(conn, "You pressed stop.")
    got = told(press_yes(page, ids[2]))
    assert "Email is stopped: You pressed stop." in got and "page was old" not in got and db.note(conn, "sending_on") == ""


def test_the_yes_counts_only_for_the_text_on_the_page(page, conn, started):
    gmail(conn)
    i = one(conn)
    seen = fields(card(page, i), "/do/yes")
    conn.execute("UPDATE drafts SET body=? WHERE id=?", (BODY.replace("One short film", "One small film"), i))
    assert "changed since you opened the page" in told(page.press("/do/yes", **seen))
    for item in ("", str(i), f"{i}:{'0' * 64}", f"{i}:x"):
        page.press("/do/yes", item=item, others="0")
    assert row(conn, i)["status"] == "ready" and not started


def test_other_emails_with_a_yes_are_named_before_and_the_number_must_still_be_right(page, conn, started):
    gmail(conn)
    i, *more = [one(conn, f"Shop {n}", f"mira@shop{n}.example.com") for n in range(4)]
    say_yes = lambda x: approval.approve(conn, x, approval.mark(row(conn, x)))
    for x in more[:2]:
        say_yes(x)
    text = card(page, i)
    assert 'data-ask="2 other emails with your yes go out too. Send all 3, slowly?"' in text and fields(text, "/do/yes")["others"] == "2"
    assert "2 other emails with your yes wait too. When you press Yes, send, they go out as well." in words(page.get("/").text)
    seen = fields(text, "/do/yes")
    say_yes(more[2])
    got = page.press("/do/yes", **seen)
    assert row(conn, i)["status"] == "approved" and not started and db.note(conn, "sending_on") == ""
    assert "nothing was started, because the page was old. 3 other emails with your yes wait too." in told(got)
    last = one(conn, "Shop 9", "mira@shop9.example.com")
    assert fields(card(page, last), "/do/yes")["others"] == "4"
    press_yes(page, last)
    assert started == [5]


def test_a_page_that_named_no_others_starts_nothing_when_there_are_some(page, conn, started, monkeypatch):
    i, other = one(conn), one(conn, "Oak Table", "mira@oak.example.com")
    approval.approve(conn, other, approval.mark(row(conn, other)))
    seen = fields(card(page, i), "/do/yes")  # no Gmail yet, so nothing would start and the page names no others
    assert seen["others"] == "none" and "go out as well" not in page.get("/").text
    gmail(conn)
    assert "1 other email with your yes waits too." in told(page.press("/do/yes", **seen)) and not started


def test_without_gmail_the_yes_is_saved_and_the_page_says_what_comes_next(page, conn):
    i = one(conn)
    assert "You can say yes, but the email cannot go out yet. No Gmail account is ready." in words(page.get("/").text)
    got = press_yes(page, i)
    assert row(conn, i)["status"] == "approved" and "It cannot go out yet, so it waits. No Gmail account is ready." in told(got) and 'class="notice warn"' in got.text
    assert db.note(conn, "sending_on") == "" and "Connect Gmail" in words(re.search(r'id="next">.*?</section>', got.text, re.S)[0])


def test_while_email_is_stopped_a_yes_sends_nothing(page, conn):
    gmail(conn)
    i = one(conn)
    approval.pause(conn, "You pressed stop.")
    assert "Email is stopped now. You can say yes, but the email waits until you open email again." in words(page.get("/").text)
    assert "Email is stopped: You pressed stop." in told(press_yes(page, i)) and row(conn, i)["status"] == "approved" and approval.paused(conn)


def test_outside_the_hours_the_page_says_when_it_goes(page, conn, started, now):
    gmail(conn)
    onboard.change(opens=10, closes=18, weekdays=[0, 1, 2, 3, 4])
    now[0] = datetime(2030, 1, 11, 19, 0).astimezone()
    i = one(conn)
    assert "Emails go out from 10:00 to 18:00, Monday to Friday. After your yes the email waits for that time." in words(page.get("/").text)
    assert told(press_yes(page, i)).startswith("You said yes to this email. Sending has started. The next one goes on Monday at 10:00.")


def test_a_yes_while_the_app_sends_already_starts_nothing_twice(page, conn, started, monkeypatch):
    gmail(conn)
    i = one(conn)
    monkeypatch.setattr(sender, "running", lambda: True)
    assert told(press_yes(page, i)).startswith("You said yes to this email. The app sends already.") and not started
    assert row(conn, i)["status"] == "approved"


def test_answers_of_an_agent_that_nobody_read_leave_no_yes(page, conn, started):
    gmail(conn)
    i = one(conn)
    approval.agent_wrote(conn, "Claude", "offer")
    assert buttons(card(page, i)) == ["Edit", "Do not send"]
    page.press("/do/yes", item=f"{i}:{approval.mark(row(conn, i))}", others="0")
    assert row(conn, i)["status"] == "ready" and not started


# Happening now


def lines(page):
    return live.home(page.app.state.jobs, page.app.state.watch)["lines"]


def test_now_in_plain_words(page, conn, monkeypatch, now):
    assert lines(page) == ["Nothing is running."] and "Nothing is running." in page.get("/").text
    gmail(conn)
    ids = [one(conn, f"Shop {n}", f"mira@shop{n}.example.com") for n in range(2)]
    for i in ids:
        approval.approve(conn, i, approval.mark(row(conn, i)))
    assert lines(page) == ["Nothing is running."]
    (paths.home() / "sender.lock").touch()
    monkeypatch.setattr(sender, "running", lambda: True)
    db.note(conn, "next", str(int(datetime(2030, 1, 7, 14, 20).timestamp())))
    assert lines(page) == ["Sending slowly. 2 emails are left. The next one goes at about 14:20."]
    db.note(conn, "next", "0")
    assert lines(page) == ["Sending slowly. 2 emails are left. The next one goes in a moment."]
    onboard.change(closes=9)
    assert lines(page) == ["Sending slowly. 2 emails are left. The next one goes tomorrow at 06:00. Emails go out from 6:00 to 9:00, every day."]
    conn.execute("INSERT INTO mail(draft_id,approved_at,brand,recipient,account,message_id,subject,state,day,at) VALUES (?,'x','Shop 0','m','a','1','s','trying','d','x')", (ids[0],))
    assert lines(page)[0] == "Sending the email to Shop 0."
    conn.execute("UPDATE mail SET state='accepted'")
    assert lines(page)[0] == "Looking for the email to Shop 0 in your Sent folder."
    db.note(conn, "problem", "There is no connection to Gmail.")
    assert live.home(page.app.state.jobs, page.app.state.watch)["trouble"] == ["Sending has a problem. There is no connection to Gmail."]


@pytest.mark.parametrize("label, says", [
    ("Scout reads the website of The Writer & Sons", "Reading the website of The Writer & Sons."), ("Writer writes to Clay & Moon", "Writing the first email to Clay & Moon."),
    ("The Auditor reads the new words", "Checking your new words."), ("Writer drafts answers", "Drafting an answer to a reply."),
])  # fmt: skip
def test_slow_work_has_plain_words(page, label, says):
    page.app.state.jobs.label, page.app.state.jobs.about = label, ("Scout", clock.epoch())
    assert lines(page) == [says] and html.escape(says) in page.get("/").text and 'id="working"' not in page.get("/").text and 'id="working"' in page.get("/scout").text
    page.app.state.jobs.label = ""


def test_every_label_in_the_app_has_plain_words():
    code = (paths.ROOT / "src/brain/app.py").read_text(encoding="utf-8")
    labels = re.findall(r'(?:_job\(request, |jobs\.start\()f?"([^"]+)"', code)
    assert len(labels) >= 8 and not [x for x in labels if HELPERS.search(live.doing(x))]


def test_the_news_line_only_reads(page, conn, monkeypatch):
    gmail(conn)
    i = one(conn)
    approval.approve(conn, i, approval.mark(row(conn, i)))
    page.get("/")
    loud = lambda what: lambda *a, **k: pytest.fail(f"The line wanted {what}.")
    for thing, names, what in ((keys, "_find _store _drop saved slots", "the Keychain"), (sender, "overview missing open_box start", "a mailbox"), (smtplib, "SMTP_SSL", "a mailbox"),
                               (socket, "create_connection getaddrinfo", "the internet"), (lanes, "ask overview", "an AI"), (subprocess, "run Popen check_output", "a program"),
                               (exclusions, "sync hit named_in", "the slow check"), (db, "connect step", "a writing database"), (share, "seen collect deliver", "sharing")):  # fmt: skip
        for name in names.split():
            monkeypatch.setattr(thing, name, loud(what), raising=True)
    before = list(conn.iterdump())
    for _ in range(3):
        got = page.get("/home/now")
        assert got.status_code == 200 and got.text.strip().startswith('<div id="home-now"')
    assert list(conn.iterdump()) == before


def test_the_mark_changes_only_when_home_is_old(page, conn):
    mark = lambda: re.search(r'data-mark="(\w+)"', page.get("/home/now").text)[1]
    first = re.search(r'data-mark="(\w+)"', page.get("/").text)[1]
    assert mark() == first == mark()
    seen = {first}
    i = one(conn)
    for change in (lambda: None, lambda: conn.execute("UPDATE drafts SET subject='New'"), lambda: conn.execute("UPDATE drafts SET audit_json='{}'"),
                   lambda: conn.execute("UPDATE drafts SET status='parked' WHERE id=?", (i,)), lambda: approval.pause(conn, "Stop."), lambda: add(conn, "New", "new")):  # fmt: skip
        change()
        assert mark() not in seen and mark() == mark()
        seen.add(mark())


def test_no_helper_has_its_name_on_home(page, conn, me):
    gmail(conn)
    texts = [page.get("/").text]
    one(conn)
    ig(conn)
    auditor.add_reply(conn, add(conn, "Lamp House"), "Tell me more.")
    add(conn, "New Shop", "new")
    profile.save(replace(me, look_first=True))
    texts.append(page.get("/").text)
    db.note(conn, "paused", "The Sender stopped by itself. The Sender ended with an error (KeyError).")
    db.note(conn, "sending_on", clock.today())
    texts.append(page.get("/").text)
    for text in texts:
        assert not HELPERS.findall(words(text[text.index("<body") :])), words(text)


def test_words_from_outside_stay_words(page, conn):
    i = one(conn, BAD)
    conn.execute("UPDATE drafts SET subject=?, body=?, why=? WHERE id=?", (BAD, BAD, BAD, i))
    page.app.state.jobs.label = f"Scout reads the website of {BAD}"
    page.app.state.jobs.about = ("Scout", clock.epoch())
    text = page.get("/").text + page.get("/home/now").text
    page.app.state.jobs.label = ""
    assert BAD not in text and text.count("&lt;script&gt;alert(1)") > 5 and not re.search(r"<script(?! src=)|\son\w+=|\sstyle=", text)


def test_the_app_counts_time_only_when_a_person_opened_the_page(page, monkeypatch):
    seen = []
    monkeypatch.setattr(share, "seen", lambda: seen.append(1))
    page.get("/")
    page.get("/home/now")
    assert seen == [1]
    page.get("/", headers={"cookie": "renewed=1"})
    assert seen == [1]


# The script

STAGE = r"""
const said = { on: false }, boxes = [];
let reloads = 0;
const location = { hash: "", reload() { reloads += 1; } };
const news_ = (mark, html, checks = "x") => ({ dataset: { mark, checks }, innerHTML: html, childNodes: [html] });
els["home-now"] = { dataset: { mark: "a", checks: "x" }, innerHTML: "quiet", replaceChildren(x) { this.innerHTML = x; } };
els.home = { dataset: {}, open: false, has: null, contains(x) { return x !== null && x === this.has; }, querySelector() { return this.open ? {} : null; } };
els["home-old"] = { hidden: true }; els["home-at"] = { textContent: "" };
delete els["live-now"];
document.querySelectorAll = () => boxes;
window.getSelection = () => "";
"""


def test_the_script_never_loses_your_words():
    out = run_js("""
      news = news_("a", "Reading"); await pass(3000); out.push(els["home-now"].innerHTML, reloads);
      const box = { type: "text", value: "my words", defaultValue: "" }; boxes.push(box);
      news = news_("b", "Done"); await pass(12000); out.push(els["home-now"].innerHTML, reloads, els["home-old"].hidden);
      box.value = ""; els.home.open = true; await pass(6000); out.push(reloads);
      els.home.open = false; els.home.dataset.kept = "1"; await pass(6000); out.push(reloads);
      delete els.home.dataset.kept; await pass(3000); out.push(reloads, document.cookie);
    """, stage=STAGE)  # fmt: skip
    out = [x for x in out if not isinstance(x, list)]
    assert out[:2] == ["Reading", 0] and out[2:5] == ["Done", 0, False] and out[5:7] == [0, 0] and out[7] == 1 and out[8].startswith("renewed=1;")


def test_the_script_lets_you_read_the_answer_first_and_says_when_it_is_old():
    out = run_js("""
      els.said = {}; news = news_("b", "Done"); await pass(9000); out.push(reloads, els["home-old"].hidden); await pass(4000); out.push(reloads);
      answer = "down"; reloads = 0; await pass(9000); out.push(els["home-at"].textContent);
    """, stage=STAGE)  # fmt: skip
    assert [x for x in out if not isinstance(x, list)][:3] == [0, True, 1]


def test_the_script_keeps_the_place_of_the_keyboard():
    out = run_js("""
      held = els.home.has = { tagName: "BUTTON" }; news = news_("b", "Done"); await pass(15000); out.push(reloads, els["home-old"].hidden);
      held = null; await pass(3000); out.push(reloads);
    """, stage=STAGE)  # fmt: skip
    assert [x for x in out if not isinstance(x, list)] == [0, False, 1]


def test_the_script_says_at_once_that_a_check_found_something():
    out = run_js("""
      els.said = {}; news = news_("b", "Done", "y"); await pass(3000); out.push(reloads, els["home-old"].hidden);
    """, stage=STAGE)  # fmt: skip
    assert [x for x in out if not isinstance(x, list)] == [0, False]


PRESS = """
  const asks = []; let ok = false; delete els.home;
  window.confirm = (x) => { asks.push(x); return ok; }; window.alert = (x) => { asks.push(x); };
  const one = { name: "one" }, two = { name: "two" }, folds = { open: false };
  const form = (action, article) => ({ dataset: {}, method: "post", closest: () => article, getAttribute: () => action, querySelectorAll: () => [] });
  const save = form("/do/drafts/1/edit", one), box = { type: "", value: "old", defaultValue: "old", form: save, kept: false, focused: 0, focus() { this.focused += 1; },
    closest(x) { return x === "article" ? one : x === "details" ? folds : this.kept ? folds : null; } };
  document.querySelectorAll = (x) => x.startsWith("article.mail") ? [box] : [];
  const press = (f) => { let stopped = false; submits.forEach((s) => s({ target: f, get defaultPrevented() { return stopped; }, preventDefault() { stopped = true; } })); return stopped; };
"""
SUBMITS = """
const submits = []; document.addEventListener = (x, f) => { if (x === "submit") submits.push(f); };
"""


def test_a_yes_never_counts_while_changed_words_are_not_saved():
    out = run_js(PRESS + """
      const yes = form("/do/yes", one), dm = form("/do/messages/1/yes", one), old = form("/do/approve", one), other = form("/do/yes", two), no = form("/do/drafts/1/move", one);
      out.push(press(yes), asks.length);
      box.value = "MY NEW SENTENCE";
      ok = true; out.push(press(yes), press(dm), press(old), folds.open, box.focused, asks[0].includes("did not save them"), press(save));
      ok = false; out.push(press(other), press(no)); ok = true; out.push(press(other), press(no));
      box.value = "old"; box.kept = true; out.push(press(yes), press(save));
    """, stage=SUBMITS)  # fmt: skip
    assert out == [False, 0, True, True, True, True, 3, True, False, True, True, False, False, True, False]


# Start finding clients


def feed(conn, n, status="new", **more):
    out = [scout.add_brand(conn, name=f"Shop {x}", website=f"https://shop{x}.example.com", **{k: v.format(x) for k, v in more.items()}) for x in range(n)]
    conn.execute("UPDATE brands SET status=?", (status,))
    return out


PLACES = lambda host: ["93.184.215.14"]


@pytest.fixture
def only_mine(monkeypatch):
    """No search on the internet, so only the companies on the list count. The search has its own tests in test_search.py."""
    monkeypatch.setattr(search, "ready", lambda me: False)


def test_it_reads_new_brands_and_writes_to_good_ones(page, conn, now, monkeypatch, only_mine):
    monkeypatch.setattr(web.time, "sleep", lambda s: None)
    new = scout.add_brand(conn, name="Tide", website="https://tide.example.com")
    good = add(conn, "Clay & Moon", email="mira@claymoon.example.com")
    scout.add_fact(conn, good, FACT, "https://claymoon.example.com")
    told_ = []
    said = finder.run(conn, lambda *x: told_.append(x), http=site(), resolver=PLACES)
    assert told_ == [("Reading the website of Tide", "Scout"), ("Writing the first email to Clay & Moon", "Writer")]
    assert said == ("The app read 1 website and wrote 1 first email. Next: say if the new brand fits and read 1 email and say yes or no."
                    " No AI was ready, so the app made simple texts.")  # fmt: skip
    b = db.one(conn, "SELECT * FROM brands WHERE id=?", new)
    assert b["status"] == "new" and b["scouted_at"] and db.scalar(conn, "SELECT count(*) FROM facts WHERE brand_id=?", new), "it never decides who fits"
    assert [tuple(r) for r in db.rows(conn, "SELECT brand_id, status FROM drafts")] == [(good, "ready")] and not sender.waiting(conn), "no yes, and nothing is sent"
    assert finder.left(conn, profile.load()) == {"read": 0, "write": 0, "search": False} and finder.run(conn, http=site(), resolver=PLACES).startswith("There was nothing left to do.")


def test_one_brand_that_fails_does_not_stop_the_others(page, conn, monkeypatch, only_mine):
    ids = feed(conn, 4)
    exclusions.add(brand="Shop 2")  # put on the list after the page was made
    real = scout.look

    def look(c, b, **more):
        if b == ids[0]:
            raise ValueError("The website did not answer.")
        if b == ids[1]:
            raise RuntimeError("private words")
        return real(c, b, **more)

    monkeypatch.setattr(scout, "look", look)
    broke = []
    monkeypatch.setattr(share, "failed", lambda who, exc: broke.append((who, type(exc).__name__)))
    said = finder.run(conn, http=site(), resolver=PLACES)
    assert said.startswith("The app read 1 website. Next: say") and "Shop 0 did not work: The website did not answer. 2 more did not work." in said and "private words" not in said
    assert broke == [("Scout", "RuntimeError")] and len(said) <= finder.MOST_WORDS
    assert [(r["brand"], r["state"]) for r in db.rows(conn, "SELECT brand, state FROM steps ORDER BY id")] == [("Shop 0", "stuck"), ("Shop 2", "stuck"), ("Shop 3", "done")]
    assert not db.scalar(conn, "SELECT scouted_at FROM brands WHERE id=?", ids[2]), "somebody on the list is not even read"


def test_when_nothing_works_it_says_so(page, conn, only_mine):
    feed(conn, 1)
    with pytest.raises(ValueError, match=r"^The app could not finish anything\. .*Shop 0 did not work: "):
        finder.run(conn, http=site({}), resolver=PLACES)
    assert finder.left(conn, profile.load())["read"] == 0, "a website that does not open is not tried again and again"


def test_twenty_brands_in_one_press_and_no_company_counts_twice(page, conn, monkeypatch, only_mine):
    seen, wrote = [], []
    monkeypatch.setattr(scout, "look", lambda c, b, **k: seen.append(b) or scout.add_fact(c, b, FACT) and scout._remember(c, b, "Read.") or {"say": "Read."})
    monkeypatch.setattr(writer, "write_first", lambda c, b, **k: wrote.append(b) or email(c, b))
    ids = feed(conn, 22, "good", contact_email="mira@shop{}.example.com")
    said = finder.run(conn)
    assert seen == ids[:20] == wrote and "press Start finding clients again (2 left)" in said
    finder.run(conn)
    assert seen == ids == wrote


def test_it_needs_your_answers_and_a_list_that_can_be_read(page, conn, only_mine):
    good = add(conn, "Clay & Moon", email="mira@claymoon.example.com")
    scout.add_fact(conn, good, FACT)
    page.get("/")  # the setup is done, and then an answer goes missing
    onboard.change(offer="")
    assert finder.left(conn, profile.load())["write"] == 0
    assert "Tell the app about your company" in page.get("/").text, "Home says what is missing"
    onboard.change(offer="We film.")
    paths.exclusions().write_text("nonsense\n")
    with pytest.raises(ValueError, match="exclusions.csv"):
        finder.run(conn)
    page.press("/do/find")
    assert not db.scalar(conn, "SELECT count(*) FROM drafts") and not page.app.state.jobs.label


def test_the_button_asks_for_the_one_answer_that_a_search_needs(page, conn):
    page.get("/")  # the setup is done, and then the answer goes missing
    onboard.change(target_client="")
    got = page.press("/do/find", referer="/scout", follow=False)
    assert re.fullmatch(r"/scout\?m=[\w-]+", got.headers["location"])
    text = page.get(got.headers["location"]).text
    assert "The app does not know yet who you want as a client." in text and 'href="/ask/questions/buyers"' in text and page.get("/ask/questions/buyers").status_code == 200


def test_the_button_works_in_the_background_and_home_shows_it(page, conn, monkeypatch, only_mine):
    feed(conn, 2)
    go, at = threading.Event(), threading.Event()
    monkeypatch.setattr(scout, "look", lambda c, b, **k: at.set() or go.wait(5) and scout._remember(c, b, "x") or {"say": "Read 1 page."})
    got = page.press("/do/find", referer="/welcome/ready")
    try:
        assert got.url.path == "/" and at.wait(5) and lines(page) == ["Reading the website of Shop 0."]
        assert today.FIND not in words(re.search(r'id="next">.*?</section>', page.get("/").text, re.S)[0]), "it runs already"
        assert "The app is still busy: Reading the website of Shop 0." in page.press("/do/find").text
        assert live.view(page.app.state.jobs, page.app.state.watch)["work"]["who"] == "Scout"
    finally:
        go.set()
        page.rest()
    assert "The app read 2 websites. Next: say which of the 2 new brands fit." in page.get("/").text
    assert db.scalar(conn, "SELECT count(*) FROM steps") == 2


def test_each_page_says_that_the_app_itself_searches_the_internet(page):
    for path in ("/", "/scout", "/welcome/ready"):
        said = words(page.get(path).text)
        assert re.search(r"search(?:es)? the internet", said) and "does not search" not in said, path


# Many names at once


def test_paste_names_and_websites(page, conn):
    exclusions.add(brand="Old Friend", domain="friend.example.com")
    text = page.get("/scout").text
    assert text.index('action="/do/brands"') < text.index('action="/do/brand"') < text.index('action="/do/import"') and "Add one brand" not in words(opened(text)).replace("Add one brand with all details", "")
    got = page.press("/do/brands", referer="/scout", text=(
        "Clay & Moon, https://claymoon.example.com\n\nwool-shop.example.com\r\nTea House\nfriend.example.com\nOld  Friend\nTea House\nhttps://instagram.com/x\nmira@lamps.example.com\na.example.com b.example.com\n<b>"
    ))  # fmt: skip
    assert [tuple(r) for r in db.rows(conn, "SELECT name, website, status FROM brands ORDER BY id")] == [
        ("Clay & Moon", "https://claymoon.example.com", "new"), ("Wool Shop", "https://wool-shop.example.com", "new"), ("Tea House", "", "new")]  # fmt: skip
    assert told(got).startswith("3 brands are new on your list. This name comes from the website: Wool Shop. 7 lines were not added.")
    why = [words(x) for x in re.findall(r"<li><strong>(.*?</li>)", got.text, re.S)]
    assert len(why) == 7 and why[0] == "friend.example.com This is on your do-not-contact list (Old Friend)." and "already on your list as Tea House" in why[2]
    box = html.unescape(re.search(r'<textarea name="text" rows="5"[^>]*>(.*?)</textarea>', got.text, re.S)[1])
    assert box.split("\n") == ["friend.example.com", "Old Friend", "Tea House", "https://instagram.com/x", "mira@lamps.example.com", "a.example.com b.example.com", "<b>"]
    assert today.FIND in page.get("/scout").text


def test_too_many_lines_or_a_broken_list_add_nothing_and_keep_your_words(page, conn):
    got = page.press("/do/brands", referer="/scout", text="\n".join(f"Shop {n}" for n in range(51)))
    assert "These are 51 lines. Paste at most 50 at once. Nothing was added." in told(got) and "Shop 50</textarea>" in got.text
    assert "Paste at least one name or website." in told(page.press("/do/brands", referer="/scout", text=" \n "))
    paths.exclusions().write_text("nonsense\n")
    page.press("/do/brands", referer="/scout", text="Shop")
    assert not db.scalar(conn, "SELECT count(*) FROM brands")
    assert page.web.post("/do/brands", data={"text": "Shop"}, headers={"origin": HERE}).status_code == 403


# The last seven days


def test_the_week_stands_next_to_the_week_before(page, conn, me, brand, draft):
    from datetime import timedelta

    day = lambda n: (clock.now() - timedelta(days=n)).isoformat(timespec="seconds")
    conn.execute("DELETE FROM drafts")
    assert "Your last 7 days" not in page.get("/").text or today.week(conn)["any"]
    for n, at in enumerate([0, 6, 7, 13, 14]):
        b = conn.execute("INSERT INTO brands(name,scouted_at,created_at) VALUES (?,?,'x')", (f"Shop {n}", day(at))).lastrowid
        conn.execute("INSERT INTO replies(brand_id,text,created_at) VALUES (?,'Hi',?)", (b, day(at)))
    lines = {x["label"]: (x["n"], x["before"]) for x in today.week(conn)["lines"]}
    assert lines["Websites read"] == lines["Replies"] == (2, 2) and lines["Emails sent"] == (0, 0)
    html = page.get("/").text
    assert "<summary>Your last 7 days</summary>" in html and "2 in the 7 days before" in html


def test_what_got_replies_names_a_share_only_when_there_is_enough(conn, me):
    for n in range(30):
        b = conn.execute("INSERT INTO brands(name,created_at) VALUES (?,'x')", (f"Shop {n}",)).lastrowid
        made = "simple text" if n < 25 else "groq/x"
        d = conn.execute("INSERT INTO drafts(brand_id,kind,subject,body,made_by,created_at) VALUES (?,'first','s','b',?,'x')", (b, made)).lastrowid
        conn.execute("UPDATE drafts SET status='approved', approved_mark='m', approved_at='2030-01-01T09:00:00' WHERE id=?", (d,))
        conn.execute("UPDATE drafts SET status='sent', sent_at='2030-01-02T09:00:00' WHERE id=?", (d,))
        if n in (0, 1, 2, 3, 4, 26):  # number 4 wrote before the email, so that is no answer to it
            conn.execute("INSERT INTO replies(brand_id,text,created_at) VALUES (?,'Hi',?)", (b, "2030-01-01T08:00:00" if n == 4 else "2030-01-03T08:00:00"))
    assert today.week(conn)["worked"] == [
        {"way": "Emails by simple text", "sent": 25, "back": 4, "share": "16 of 100"}, {"way": "Emails by groq/x", "sent": 5, "back": 1, "share": ""},
    ]  # fmt: skip


# The card about Perimystic ---------------------------------------------------------------------------------------------

CARD = '<aside id="perimystic-card"'
ELSEWHERE = ("/scout", "/writer", "/ask", "/setup", "/connect", "/sender", "/auditor", "/live", "/meet", "/meet/options", "/welcome", "/welcome/terms")


def about(page):
    found = re.search(rf"{CARD}.*?</aside>", page.get("/").text, re.S)
    return found[0] if found else ""


def test_home_has_a_small_card_with_a_safe_link_to_perimystic(page):
    text = about(page)
    assert text.startswith(f'{CARD} aria-label="About Perimystic">') and "<h2>Made by Perimystic</h2>" in text
    assert re.findall(r"<a ([^>]*)>", text) == ['class="button" href="https://perimystic.vercel.app" target="_blank" rel="noopener noreferrer"']
    assert buttons(text) == ["Close"] and 'aria-label="Close this card for today"' in text
    assert not re.search("[\u2010-\u2015\u2212$€£₹%0-9]", re.sub(r"<[^>]+>", " ", text)), "no long dash, no price and no number"
    assert not re.search("autofocus|<dialog|aria-modal", text), "nothing that holds you"


def test_the_card_is_on_no_other_page(page, conn):
    assert about(page)
    for path in ELSEWHERE:
        got = page.get(path)
        assert got.status_code == 200 and "perimystic-card" not in got.text and "perimystic.vercel.app" not in got.text, path
    conn.execute("DELETE FROM accepted")
    got = page.get("/")
    assert got.url.path == "/welcome/terms" and "perimystic-card" not in got.text, "not before you accepted the terms"


def test_close_puts_the_card_away_until_the_next_day(page, conn, now):
    got = page.press("/do/card/close")
    assert got.url.path == "/" and got.status_code == 200 and CARD not in got.text
    assert db.note(conn, "perimystic_card") == "2030-01-07"
    page.get("/scout")
    assert not about(page)
    assert CARD not in Page().get("/").text, "the app was started again on the same day"
    now[0] = NOON.replace(hour=23, minute=59)
    assert not about(page)
    now[0] = NOON.replace(hour=0, minute=1) + timedelta(days=1)
    assert about(page)
    page.press("/do/card/close")
    assert not about(page)


def test_the_script_closes_the_card_with_a_short_answer(page):
    got = page.press("/do/card/close", headers={"accept": "application/json"}, follow=False)
    assert got.status_code == 200 and got.json() == {"ok": True} and not about(page)


def test_only_a_page_of_the_app_closes_the_card(page):
    assert page.press("/do/card/close", token="wrong").status_code == 403 and page.press("/do/card/close", headers={"origin": "https://example.com"}).status_code == 403
    assert about(page)


CARD_STAGE = """
      let send = null, gone = 0, stopped = 0;
      const box = { action: "/do/card/close", addEventListener: (x, f) => { if (x === "submit") send = f; } };
      const inside = {};
      els["perimystic-card"] = { querySelector: () => box, contains: (x) => x === inside, remove() { gone += 1; } };
      class FormData { constructor(form) { this.form = form; } }
      class URLSearchParams { constructor(data) { this.of = data.form; } }
"""


def test_the_script_takes_the_card_away_at_once_and_keeps_the_page():
    assert run_js("""
      send({ target: box, preventDefault() { stopped += 1; } });
      out.push(gone, stopped, held === null);
      await flush();
      held = inside;
      send({ target: box, preventDefault() { stopped += 1; } });
      answer = "down";
      send({ target: box, preventDefault() { stopped += 1; } });
      await flush();
      out.push(gone, stopped);
    """, CARD_STAGE) == [["asked", "/do/card/close"], 1, 1, True, ["focus", "main", True], ["asked", "/do/card/close"], ["asked", "/do/card/close"], 3, 3]


def test_the_card_leaves_the_page_free():
    css = (paths.ROOT / "src" / "brain" / "static" / "brain.css").read_text(encoding="utf-8")
    assert re.search(r"#perimystic-card \{[^}]*position: fixed;[^}]*width: 330px;", css) and ".home:has(> #perimystic-card) { padding-bottom: 180px; }" in css
    assert re.search(r"@media \(max-width: 760px\), \(max-height: 560px\) \{ #perimystic-card \{ position: static;", css), "in a small window it covers nothing"
