"""What a second reader found when he tried to break the new parts of Scout and the Writer: pages that are made to hang the app, words that are no fact, a friendly
answer with a footer, a delivery time in an email, and waiting times that nobody kept."""

# ruff: noqa: F811
from __future__ import annotations

import signal
from dataclasses import replace
from datetime import timedelta

import httpx
import pytest
from conftest import BODY
from test_app import Page, alone  # noqa: F401
from test_asks import LONG, facts, freemail, look, now, row, shop, site  # noqa: F401
from test_moment import SHOPIFY, as_json, products  # noqa: F401
from test_never import state

from brain import (
    approval,
    asks,
    auditor,
    catalogue,
    clock,
    db,
    exclusions,
    finder,
    messages,
    near,
    never,
    people,
    rules,
    scout,
    web,
)

AT, SITE = "claymoon.example.com", "https://claymoon.example.com"
MANY = 200_000


# A page that is made to keep the app busy --------------------------------------------------------------------------------------


@pytest.mark.parametrize("work", [
    lambda: people.leaders([scout.Sheet(SITE, text="A" * MANY)], "Clay & Moon"), lambda: people.leaders([scout.Sheet(SITE, text="A-a" * (MANY // 3))], "Clay & Moon"),
    lambda: people.leaders([scout.Sheet(SITE, text="Anna Lee, founder " * (MANY // 18))], "Clay & Moon"), lambda: catalogue._name("1" * MANY),
    lambda: scout.read_page(SITE, f'<div class="{"review" * (MANY // 6)}">x</div>'),
], ids=["one long word", "one word with many lines", "many founders", "a name of digits", "a giant class"])  # fmt: skip
def test_a_nasty_page_cannot_freeze_the_app(work):
    def stop(*_):
        pytest.fail("This takes much too long.")

    before = signal.signal(signal.SIGVTALRM, stop)
    signal.setitimer(signal.ITIMER_VIRTUAL, 8)  # time of the processor, so a busy Mac does not count
    try:
        work()
    finally:
        signal.setitimer(signal.ITIMER_VIRTUAL, 0)
        signal.signal(signal.SIGVTALRM, before)


# What is no fact -----------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("words", [
    "Be the first to write a review", "What our customers say about us", "Loved by thousands of happy people all over", "Based on 312 stars from all of you", "Read more of what they wrote here",
    "We make every single lamp by hand here.",
])  # fmt: skip
def test_the_words_of_the_shop_around_a_review_are_no_words_of_a_customer(words):
    page = scout.read_page(SITE, f'<section class="testimonials"><h2>{words}</h2><p>The clay feels warm in the hand.</p></section>')
    assert [text for text, _ in people.quotes([page], "Clay & Moon")] == ['A customer wrote: "The clay feels warm in the hand."']


@pytest.mark.parametrize("html", [
    '<div class="testimonial"><p>Great lamps for our shop.</p><p>Rohan Testwood, Founder</p><p>Acme Foods</p></div>', "<p>Rohan Testwood, Founder, Acme Foods</p>", "<p>Rohan Testwood, Founder | Acme Foods</p>",
    "<p>Rohan Testwood</p><p>Founder, Acme Foods</p>",
])  # fmt: skip
def test_the_founder_of_another_company_is_never_filled_in(conn, shop, html):
    look(conn, shop, {AT: f"{LONG}{html}"})
    assert row(conn, shop)["contact_name"] == ""


def test_the_own_founder_next_to_the_own_name_still_counts(conn, shop):
    look(conn, shop, {AT: f"{LONG}<p>Mira Sample, Founder, Clay & Moon</p><p>Kim Testwood</p>"})
    assert row(conn, shop)["contact_name"] == "Mira Sample"


def test_an_old_headline_never_gets_the_day_of_the_one_above_it(conn, shop):
    page = "<p>We launch our new shop</p><p>2 January 2030</p><p>We won an award for the first lamp</p><p>1 March 2024</p>"
    look(conn, shop, {AT: f"{LONG}<a href='/news'>News</a>", f"{AT}/news": page})
    assert facts(conn, shop, "news") == ['News on the website: "We launch our new shop"']


def test_a_country_ending_is_nobodys_own_domain():
    assert scout._own_sites("shop.co.uk") == {"shop.co.uk"} and scout._own_sites("shop.claymoon.co.uk") == {"shop.claymoon.co.uk", "claymoon.co.uk"}
    assert not scout._same_house("claymoon.co.uk", "fernlane.co.uk") and not scout._same_house("shop.co.uk", "store.co.uk") and near._label("claymoon.co.uk") == "claymoon"


def test_a_name_inside_another_word_makes_no_address_theirs(conn, freemail):
    n = scout.add_brand(conn, name="Moon", website="https://moon.example.com")
    scout.look(conn, n, http=site({"moon.example.com": f"{LONG}<p>Website by lunamoonphoto@freemail.example.net</p>"}))
    assert row(conn, n)["contact_email"] == ""


# An answer with a footer -----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("text", [
    "What is your process?\n\n--\nTo unsubscribe from our newsletter click here", "Who are you?\n\nUnsubscribe | Our shop", "What is your process?\n\nData protection: https://claymoon.example.com/privacy",
    "Sounds great, tell me more!\n\nClick here to unsubscribe.",
])  # fmt: skip
def test_a_footer_is_no_request_to_stop(conn, brand, draft, text):
    auditor.add_reply(conn, brand, text)
    assert exclusions.read() == [] and state(conn, brand) == "good"
    assert db.scalar(conn, "SELECT status FROM drafts WHERE id=?", draft) == "blocked", "nothing more goes out by itself in any case"


@pytest.mark.parametrize("text", ["Unsubscribe", "Please unsubscribe me.", "I want to unsubscribe.", "Unsubscribe me from your list at once.", "Please delete my data.", "Under GDPR I ask you to delete my data.",
                                  "I would like to unsubscribe. https://claymoon.example.com", "Can you unsubscribe me here?", "You can unsubscribe me now."])  # fmt: skip
def test_a_real_request_to_stop_has_no_way_back(conn, brand, text):
    auditor.add_reply(conn, brand, text)
    assert len(exclusions.read()) == 1 and never.last(conn, scout._brand(conn, brand))["undo"] is False


@pytest.mark.parametrize("text", ["Thanks, I would love to see more. Please remove us from your list.", "I am out of office. Please do not contact me before."])
def test_a_mixed_answer_is_on_the_list_and_you_can_take_it_back(conn, brand, text):
    auditor.add_reply(conn, brand, text)
    now = never.last(conn, scout._brand(conn, brand))
    assert state(conn, brand) == "stopped" and now["say"] == "Their answer may be a request to stop" and now["undo"]
    never.take_back(conn, brand)
    assert exclusions.read() == [] and state(conn, brand) == "good"


# The rules -------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("words", [
    "Your video would be with you by Friday.", "You get your film in ten days.", "The film takes two days.", "It takes us one week to make a film.", "We need only 48 hours.", "Tuesday works well.",
    "Your sales will go up.", "More people will buy your lamp.", "We made films for other shops.",
])  # fmt: skip
def test_no_delivery_time_no_result_and_no_other_client(me, words):
    text = BODY.replace("A photo may not", f"{words} A photo may not")
    assert [r for r in rules.check("A question", text, "first", me) if r["hard"] and not r["ok"]]


def test_a_word_that_you_like_hides_no_day(me):
    text = BODY.replace("A photo may not", "The slot on Friday is free. A photo may not")
    bad = lambda who: [r["label"] for r in rules.check("A question", text, "first", who) if r["hard"] and not r["ok"]]
    assert bad(me) == bad(replace(me, words_use=["Friday", "slot"])) == ["No day, no time and no deal"]


def test_a_waiting_email_with_old_news_gets_no_yes(conn, me, brand, draft, monkeypatch):
    news = "News on the website: \"The clay lamp is made by hand in small batches\""
    n = scout._keep_fact(conn, brand, news, SITE, "news", "", "code", clock.today())
    conn.execute("UPDATE drafts SET fact_ids=? WHERE id=?", (f"[{n}]", draft))
    assert approval.problem(conn, draft) == ""
    conn.execute("UPDATE facts SET day=? WHERE id=?", ((clock.now() - timedelta(days=70)).date().isoformat(), n))
    assert approval.problem(conn, draft) == approval.FACT_GONE


def test_an_email_that_waited_gets_no_yes_right_after_a_message(conn, me, brand, draft):
    conn.execute("INSERT INTO messages(brand_id,channel,to_name,body,created_at) VALUES (?,'instagram','claymoon','Hi',?)", (brand, clock.iso()))
    conn.execute("UPDATE messages SET status='approved', approved_mark='x', approved_at=?", (clock.iso(),))
    conn.execute("UPDATE messages SET status='sent', sent_at=?", (clock.iso(),))
    d = db.one(conn, "SELECT * FROM drafts WHERE id=?", draft)
    with pytest.raises(approval.Refused, match="got a message on Instagram"):
        approval.approve(conn, draft, approval.mark(d))
    here = Page()
    for path in ("/", "/writer"):
        text = here.get(path).text
        assert "Go on now" in text and "Yes, send" not in text and "Yes, this exact text" not in text
    here.press(f"/do/brands/{brand}/soon", referer="/writer", channel="email")
    assert "Go on now" not in here.get("/writer").text
    approval.approve(conn, draft, approval.mark(d))
    assert messages.too_soon(conn, brand, "email") == ""


# Reading again ---------------------------------------------------------------------------------------------------------------------


def test_no_internet_costs_a_good_brand_no_month(conn, me, now, monkeypatch):
    monkeypatch.setattr(web.time, "sleep", lambda s: None)
    ids = [scout.add_brand(conn, name=f"Shop {x}", website=f"https://shop{x}.example.com") for x in "abcde"]
    old = clock.iso(clock.epoch() - 40 * 86_400)
    conn.execute("UPDATE brands SET status='good', scouted_at=?, scout_say='Read 3 pages.'", (old,))
    asked = []

    def down(request):
        asked.append(request.url.host)
        raise httpx.ConnectError("off")

    finder.daily(conn, http=httpx.MockTransport(down))
    assert len(set(asked)) == 3, "after three in a row the internet may be off"
    assert all(b["scouted_at"] == old and b["scout_say"] == "Read 3 pages." for b in db.rows(conn, "SELECT * FROM brands"))
    now[0] += timedelta(days=1, hours=1)
    assert {b["id"] for b in finder.to_read_again(conn)} == set(ids)


def test_what_was_read_stays_when_the_pages_of_the_day_end_at_the_product_list(conn, shop):
    db.note(conn, "pages_opened", f"{clock.today()} {web.PAGES_A_DAY - 1}")
    look(conn, shop, {AT: SHOPIFY, f"{AT}/products.json": as_json(products(("Moon Lamp", "2030-01-02", True)))})
    assert row(conn, shop)["scouted_at"] and facts(conn, shop, "launch") == []


def test_scout_asks_again_after_you_changed_your_mind(conn, shop):
    pages = {AT: "<title>Clay & Moon</title><p>We have closed our shop for good.</p>"}
    look(conn, shop, pages)
    asks.answer(conn, shop, asks.open_for(conn, shop)[0]["id"], False)
    scout.decide(conn, shop, "good")
    look(conn, shop, pages)
    assert asks.open_for(conn, shop) and asks.waits(conn, shop)
