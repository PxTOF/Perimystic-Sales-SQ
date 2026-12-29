"""The owner's own words, the order of the facts, subjects, one question, names of others, no repeats, waiting texts that are looked at again, an empty
do-not-contact list, an address that came back, and the pace of messages."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timedelta

import pytest
from ai import fake, ready
from test_alone import GOOD
from test_app import Page, alone  # noqa: F401

from brain import approval, clock, db, exclusions, finder, mailcheck, messages, onboard, ownwords, profile, scout, today, writer

FACT = "The clay lamp is made by hand in small batches."
EMAIL = "Hi {name},\n\nI looked at {brand} and I like this: {detail}\n\nWe plan and edit short films for small shops, and one of them could show how your work looks.\n\nCan we do a 15 minute call this week?"


@pytest.fixture
def now(monkeypatch):
    at = [datetime(2030, 1, 7, 11, 0).astimezone()]
    monkeypatch.setattr(clock, "now", lambda: at[0])
    return at


def fact(conn, n, text=FACT, kind="note", quote=""):
    return scout._keep_fact(conn, n, text, "https://claymoon.example.com", kind, quote)


def other(conn, name="Paper Fox", text=FACT, **more):
    n = scout.add_brand(conn, name=name, website=f"https://{name.lower().replace(' ', '')}.example.com", contact_email=f"hello@{name.lower().replace(' ', '')}.example.com", **more)
    conn.execute("UPDATE brands SET status='good' WHERE id=?", (n,))
    fact(conn, n, text)
    return n


def draft(conn, n):
    return db.one(conn, "SELECT * FROM drafts WHERE id=?", n)


def yes(conn, n):
    approval.approve(conn, n, approval.mark(draft(conn, n)))


def went(conn, n, at=None):
    conn.execute("UPDATE drafts SET status='sent', sent_at=? WHERE id=?", (at or clock.iso(), n))


# Your own words ----------------------------------------------------------------------------------------------------------


def test_your_own_email_is_used_for_each_company_without_an_ai(conn, me, brand):
    ready()
    profile.save(replace(me, own_subject="A thought about {brand}", own_email=EMAIL))
    fact(conn, brand)
    http, seen = fake()
    d = draft(conn, writer.write_first(conn, brand, http=http))
    assert d["made_by"] == ownwords.MADE_BY and d["subject"] == "A thought about Clay & Moon" and d["body"].startswith("Hi Mira,") and FACT in d["body"]
    assert "write" not in [x[0] for x in seen] and d["body"].endswith(me.closing) and "{" not in d["body"]
    yes(conn, d["id"])


def test_an_empty_box_changes_nothing(conn, me, brand):
    fact(conn, brand)
    assert draft(conn, writer.write_first(conn, brand))["made_by"] == writer.SIMPLE


def test_your_own_follow_ups_and_message(conn, me, brand, now):
    profile.save(replace(me, own_followup="Hi {name},\n\nThis is still on my mind: {detail}\n\nA short film could show it well, and I would like to plan it with you and your team.\n\nCan we do a 15 minute call this week?",
                         own_message="Hi {name}, I like this about {brand}: {detail} I am {sender}. We plan and edit short films for small shops, and one could show it. Can we do a 15 minute call this week?"))
    fact(conn, brand), fact(conn, brand, "Two sisters run the shop in an old bakery by the river.", "story")
    messages.save_names(conn, brand, "@claymoon", "")
    first = writer.write_first(conn, brand)
    m = db.one(conn, "SELECT * FROM messages WHERE id=?", messages.write(conn, brand, "instagram"))
    assert m["made_by"] == ownwords.MADE_BY and m["body"].startswith("Hi Mira, I like this about Clay & Moon:")
    yes(conn, first)
    went(conn, first)
    now[0] += timedelta(days=me.followup_days[0])
    assert writer.write_followups(conn) == 1
    f = db.one(conn, "SELECT * FROM drafts WHERE kind='followup'")
    assert f["made_by"] == ownwords.MADE_BY and "still on my mind" in f["body"] and not approval.problem(conn, f["id"])


@pytest.mark.parametrize("box, text, why", [
    ("own_email", EMAIL.replace("{name}", "friend"), "write {name}"), ("own_email", EMAIL.replace("{detail}", "it"), "write {detail}"),
    ("own_email", EMAIL.replace("{brand}", "{company}"), "does not know {company}"), ("own_email", EMAIL.replace("I like this: {detail}", "hello.").replace("Can we", "{detail} Can we"), "in the first lines"),
    ("own_email", EMAIL.replace("We plan", "It costs 500 dollars. We plan"), "price"), ("own_subject", "x" * 200, "too long"), ("own_subject", "A\nB", "one line"),
    ("own_message", "Hi {name}, {detail}", "question"), ("own_email", "x" * 3000, "at most"),
])  # fmt: skip
def test_a_text_that_breaks_a_rule_is_not_saved(conn, me, box, text, why):
    assert why in ownwords.problem(box, text, me)
    page = Page()
    page.press("/do/own-words", referer="/writer", **{box: text, "messages_per_day": "10"})
    assert getattr(profile.load(), box) == ""


def test_the_boxes_are_saved_on_the_messages_page(conn, me):
    page = Page()
    assert "Use your own words" in page.get("/writer").text
    page.press("/do/own-words", referer="/writer", own_email=EMAIL.replace("\n", "\r\n"), messages_per_day="4")
    assert profile.load().own_email == EMAIL and profile.load().messages_per_day == 4
    page.press("/do/own-words", referer="/writer", own_email="", messages_per_day="4")
    assert profile.load().own_email == ""


# What a text says ----------------------------------------------------------------------------------------------------------


def test_the_best_fact_comes_first_and_a_rating_never_opens(conn, me, brand):
    for kind, text in [("title", "Lamps by hand"), ("rating", "The website shows 4.8 of 5 stars from 312 reviews."), ("about", "A small clay studio."), ("product", "Moon Lamp: A round lamp with holes."),
                       ("bestseller", "Moon Lamp is a bestseller on the website."), ("quote", 'A customer wrote on the website: "This lamp made our evenings calm."')]:  # fmt: skip
        fact(conn, brand, text, kind)
    assert [f["kind"] for f in writer._facts(conn, brand)] == ["quote", "bestseller", "product", "about", "rating"], "the name of the website is left out when there is more"
    d = draft(conn, writer.write_first(conn, brand))
    assert "I read this on the website of Clay & Moon:" in d["body"] and "calm" in d["body"] and "4.8" not in d["body"].split("\n\n")[1]


@pytest.mark.parametrize("kind, text, quote, subject", [
    ("bestseller", "Moon Lamp is a bestseller on the website.", "Moon Lamp", "Moon Lamp at Clay & Moon"), ("product", "Tide Lamp: A tall lamp with a wave.", "", "Tide Lamp at Clay & Moon"),
    ("product", "The very long name of one single lamp: Tall.", "", "A question for Clay & Moon"), ("note", FACT, "", "A question for Clay & Moon"),
])  # fmt: skip
def test_a_short_subject_with_their_own_product(conn, me, brand, kind, text, quote, subject):
    fact(conn, brand, text, kind, quote)
    assert draft(conn, writer.write_first(conn, brand))["subject"] == subject


ONE_FACT = [{"id": 1, "kind": "note", "text": "Their page asks: what is light? The clay lamp is made by hand."}]


@pytest.mark.parametrize("extra, ok", [("", True), ("How do you make them?\n\n", False), ("Can your page show more light?\n\n", False)])
def test_an_ai_asks_only_your_one_question(me, extra, ok):
    body = GOOD["body"].replace("Can we do", f"{extra}Can we do")
    assert (writer._question_wrong(body, ONE_FACT, me) == "") is ok
    assert "word for word" in writer._question_wrong(GOOD["body"].replace(me.call_to_action, "Tell me."), ONE_FACT, me)


def test_an_email_never_names_another_company_of_your_list(conn, me, brand):
    ready()
    fact(conn, brand), other(conn, contact_name="Noor Example")
    bad = GOOD | {"body": GOOD["body"].replace("One short film", "We did this for Paper Fox too. One short film")}
    http, seen = fake(write=bad)
    d = draft(conn, writer.write_first(conn, brand, http=http))
    assert "Paper Fox" not in d["body"] and d["made_by"] == writer.SIMPLE and "in no fact: Paper Fox" in seen[1][1], "the AI has to repair it"
    conn.execute("DELETE FROM drafts")
    conn.execute("UPDATE brands SET notes='Paper Fox told me about them.' WHERE id=?", (brand,))  # now the name is not made up, and it still gets no yes
    d = draft(conn, writer.write_first(conn, brand, http=http))
    assert "Paper Fox" in d["body"] and "names somebody else on your list of brands: Paper Fox" in approval.problem(conn, d["id"]) and "Paper Fox" in d["why"]
    approval.edit(conn, d["id"], d["subject"], d["body"])
    assert "somebody else" not in approval.problem(conn, d["id"]), "your own words are yours"


def test_a_plain_word_or_a_saved_fact_is_no_other_company(conn, me, brand):
    other(conn, "Lamps by hand")
    assert not approval.strangers(conn, brand, "We like lamps by hand.", me) and approval.strangers(conn, brand, "We like Lamps by hand.", me)
    fact(conn, brand, "Lamps by hand is our partner.")
    assert not approval.strangers(conn, brand, "Lamps by hand is your partner.", me)


def test_two_companies_do_not_get_the_same_detail_or_the_same_email(conn, me, brand):
    ready()
    fact(conn, brand)
    http, _ = fake(write=GOOD)
    a = draft(conn, writer.write_first(conn, brand, http=http))
    n = other(conn)
    d = draft(conn, writer.write_first(conn, n, http=fake(write=GOOD | {"body": GOOD["body"].replace("Hi Mira", "Hi Paper Fox team")})[0]))
    assert json.loads(a["fact_ids"]) and d["why"] in (writer.LIKE_ANOTHER, writer.SAME_DETAIL)
    more = other(conn, "Tide House")
    better = fact(conn, more, "Two sisters run the shop in an old bakery.", "story")
    assert [f["id"] for f in writer.ready_to_write(conn, more)[1]] == [better]


# A waiting text is looked at again --------------------------------------------------------------------------------------------


def test_a_removed_fact_stops_the_yes_and_the_next_day_the_text_is_new(conn, me, brand):
    old = fact(conn, brand)
    d = writer.write_first(conn, brand)
    assert json.loads(draft(conn, d)["fact_ids"]) == [old] and not approval.problem(conn, d)
    scout.remove_fact(conn, old)
    assert approval.problem(conn, d) == approval.FACT_GONE
    fact(conn, brand, "Two sisters run the shop in an old bakery by the river.", "story")
    assert writer.review_waiting(conn) == {"new": 1, "back": 0, "stopped": 0}
    new = draft(conn, d)
    assert new["status"] == "ready" and "sisters" in new["body"] and "batches" not in new["body"] and not approval.problem(conn, d)
    assert writer.review_waiting(conn) == {"new": 0, "back": 0, "stopped": 0}


def test_without_another_fact_the_text_is_stopped_with_its_reason(conn, me, brand):
    old = fact(conn, brand)
    d = writer.write_first(conn, brand)
    scout.remove_fact(conn, old)
    assert writer.review_waiting(conn)["stopped"] == 1 and (draft(conn, d)["status"], draft(conn, d)["why"]) == ("blocked", approval.FACT_GONE)


def test_your_own_words_and_a_text_with_your_yes_come_back_and_are_never_written_over(conn, me, brand):
    old = fact(conn, brand)
    d = writer.write_first(conn, brand)
    yes(conn, d)
    body = draft(conn, d)["body"]
    scout.remove_fact(conn, old)
    fact(conn, brand, "Two sisters run the shop in an old bakery by the river.", "story")
    assert writer.review_waiting(conn)["back"] == 1
    now_ = draft(conn, d)
    assert (now_["status"], now_["approved_mark"], now_["body"], now_["why"]) == ("ready", None, body, approval.FACT_GONE)
    conn.execute("UPDATE drafts SET made_by='you'")
    assert writer.review_waiting(conn) == {"new": 0, "back": 0, "stopped": 0} and draft(conn, d)["body"] == body


def test_a_new_rule_counts_for_waiting_texts_too(conn, me, brand):
    fact(conn, brand)
    d = writer.write_first(conn, brand)
    profile.save(replace(me, banned_words=["clay"]))
    fact(conn, brand, "Two sisters run the shop in an old bakery by the river.", "story")
    writer.review_waiting(conn)
    assert draft(conn, d)["status"] == "blocked" or "clay" not in draft(conn, d)["body"].casefold()


def test_the_round_of_each_day_looks_at_waiting_texts(conn, me, brand, monkeypatch):
    old = fact(conn, brand)
    d = writer.write_first(conn, brand)
    scout.remove_fact(conn, old)
    monkeypatch.setattr(finder.search, "ready", lambda me: False)
    monkeypatch.setattr(finder.scout, "look", lambda *a, **more: {"say": "Read."})
    finder.daily(conn, sleep=lambda s: None)
    assert draft(conn, d)["status"] == "blocked"


def test_words_that_do_not_use_the_gone_fact_stay(conn, me, brand):
    old = fact(conn, brand)
    d = writer.write_first(conn, brand)
    fact(conn, brand, "Two sisters run the shop in an old bakery by the river.", "story")
    approval.edit(conn, d, "A question", draft(conn, d)["body"].replace(FACT, "Two sisters run the shop in an old bakery by the river."))
    scout.remove_fact(conn, old)
    assert approval.problem(conn, d) != approval.FACT_GONE


# An empty do-not-contact list --------------------------------------------------------------------------------------------------


def test_an_empty_list_needs_your_word_before_the_first_yes(conn, me, brand):
    fact(conn, brand)
    d = writer.write_first(conn, brand)
    onboard.change(nothing_for=[])
    assert approval.problem(conn, d) == approval.NOBODY
    page = Page()
    assert "Say who you never write to" in page.get("/").text
    page.press("/do/never/nobody")
    assert "contact" in profile.load().nothing_for and not approval.problem(conn, d) and "Say who you never write to" not in page.get("/").text
    onboard.change(nothing_for=[])
    exclusions.add(brand="Never Fern")
    assert not approval.problem(conn, d), "a list with a name is an answer too"


def test_the_setup_question_saves_the_same_answer(conn, me):
    onboard.change(nothing_for=[])
    step = next(s for s in onboard.STEPS if s.name == "never")
    save = lambda **typed: onboard.saver(step, conn, {"never_brands": "", "never_people": ""} | typed)()
    assert "nobody" in save() and profile.load().nothing_for == ["contact"]
    onboard.change(nothing_for=[])
    save(never_brands="Never Fern")
    assert profile.load().nothing_for == []


# An address that came back ------------------------------------------------------------------------------------------------------


def test_after_a_dead_address_a_new_one_gets_its_own_first_email(conn, me, brand):
    fact(conn, brand)
    a = writer.write_first(conn, brand)
    yes(conn, a)
    went(conn, a)
    mailcheck.give_up(conn, "mira@claymoon.example.com", "Address not found")
    assert "came back" in mailcheck.known_bad(conn, "Mira@claymoon.example.com")
    page = Page()
    page.press(f"/do/brands/{brand}/contact", contact_name="Mira Sample", contact_email="mira@claymoon.example.com")
    conn.execute("UPDATE brands SET contact_email='' WHERE id=?", (brand,))
    page.press(f"/do/brands/{brand}/contact", contact_email="mira@claymoon.example.com")
    assert db.scalar(conn, "SELECT contact_email FROM brands WHERE id=?", brand) == ""
    page.press(f"/do/brands/{brand}/contact", contact_name="Mira Sample", contact_email="studio@claymoon.example.com")
    b = writer.write_first(conn, brand)
    assert draft(conn, b)["to_email"] == "studio@claymoon.example.com" and writer.write_followups(conn) == 0


# The pace of messages ------------------------------------------------------------------------------------------------------------


@pytest.fixture
def ig(conn, me, brand, now):
    fact(conn, brand), fact(conn, brand, "Two sisters run the shop in an old bakery by the river.", "story")
    messages.save_names(conn, brand, "@claymoon", "Mira Sample")
    return brand


def message(conn, n, channel="instagram"):
    i = messages.write(conn, n, channel)
    m = db.one(conn, "SELECT * FROM messages WHERE id=?", i)
    messages.approve(conn, i, messages.mark(m))
    return i


def may_copy(conn, i):
    return messages.may_copy(conn, db.one(conn, "SELECT * FROM messages WHERE id=?", i))


def test_a_message_waits_some_days_after_an_email_or_your_click(conn, ig, now):
    d = writer.write_first(conn, ig)
    i = message(conn, ig)
    assert may_copy(conn, i)
    yes(conn, d)
    assert not may_copy(conn, i), "the email with your yes goes first"
    went(conn, d)
    now[0] += timedelta(days=3)
    assert not may_copy(conn, i)
    page = Page()
    assert "Go on now" in page.get(f"/brands/{ig}").text
    page.press(f"/do/brands/{ig}/soon", channel="instagram")
    assert may_copy(conn, i) and db.scalar(conn, "SELECT status FROM messages") == "approved"
    conn.execute("DELETE FROM asks")
    now[0] += timedelta(days=2)
    assert may_copy(conn, i)


def test_an_email_waits_some_days_after_a_message(conn, ig, now):
    i = message(conn, ig)
    messages.sent(conn, i, messages.mark(db.one(conn, "SELECT * FROM messages WHERE id=?", i)))
    with pytest.raises(ValueError, match="two places at once"):
        writer.write_first(conn, ig)
    messages.go_on(conn, ig, "email")
    assert writer.write_first(conn, ig)


def test_a_day_has_a_limit_for_messages_that_you_send_by_hand(conn, ig, now):
    onboard.change(messages_per_day=1)
    i = message(conn, ig)
    conn.execute("INSERT INTO messages(brand_id,channel,to_name,body,created_at) VALUES (?,'instagram','x','A lamp',?)", (other(conn), clock.iso()))
    conn.execute("UPDATE messages SET status='approved', approved_mark='x', approved_at='2030-01-07' WHERE to_name='x'")
    conn.execute("UPDATE messages SET status='sent', sent_at=? WHERE to_name='x'", (clock.iso(),))
    m = messages.listed(conn, profile.load(), "m.id=?", i)[0]
    assert not may_copy(conn, i) and "your limit for one day" in m["rest"] and not m["stop"] and "your limit for one day" in Page().get("/writer?show=messages").text
    now[0] += timedelta(days=1)
    assert may_copy(conn, i)


def test_one_switch_stops_all_messages(conn, ig, now):
    i, page = message(conn, ig), Page()
    assert "Stop messages" in page.get("/writer?show=messages").text
    page.press("/do/messages/stop", on="yes")
    assert not may_copy(conn, i) and "Open messages again" in page.get("/writer?show=messages").text
    with pytest.raises(ValueError, match="You stopped all messages"):
        messages.write(conn, ig, "linkedin")
    page.press("/do/messages/stop", on="no")
    assert may_copy(conn, i)


def test_an_ai_reads_a_message_too_and_its_points_stand_next_to_it(conn, ig, now):
    i = messages.write(conn, ig, "instagram")
    ready()
    body = db.scalar(conn, "SELECT body FROM messages")
    said = {"unsupported": [{"text": "short films for small shops", "why": "Nobody proved it."}], "too_generic": [], "real_reason": True, "broken_rules": [], "injection_suspected": False}
    assert "short films for small shops" in body
    messages.auditor.audit_message(conn, i, http=fake(audit=said)[0])
    m = messages.listed(conn, profile.load(), "m.id=?", i)[0]
    assert m["ai"]["points"] == ['"short films for small shops" has no proof. Nobody proved it.'] and "Nobody proved it." in Page().get("/writer?show=messages").text
    messages.edit(conn, i, body + " ")
    messages.edit(conn, i, body.replace("Hi", "Hello"))
    assert not db.scalar(conn, "SELECT audit_json FROM messages"), "new words need a new look"


def test_the_new_step_on_home_has_plain_words(conn, me):
    assert today._step("a", "b", "c", "d")["look"] == "Look at them first"
