"""Check any words: each kind of text gets the rules that fit it, and none of them ever gets a yes."""

from __future__ import annotations

from dataclasses import replace

import pytest
from conftest import BODY
from test_app import Page, alone, jobs_end  # noqa: F401

from brain import anytext, exclusions, paths, profile

SHORT = "New clay lamp, made by hand in our small workshop. Which colour do you like?"
CLOSED = "Hi Mira,\n\nThank you for your answer. I will come back to you about this.\n\nRobin Sample"
GOOD = {"email": BODY, "answer": CLOSED, "message": "Hi Mira, I like your clay lamp. Can I show you a short idea?", "caption": f"{SHORT}\n\n#clay #lamp"}


def check(text, kind, me, **more):
    return anytext.check(text, kind, me, **({"subject": "The clay lamp"} if kind == "email" else {}) | more)


@pytest.mark.parametrize("kind", anytext.KINDS)
def test_a_good_text_of_each_kind_has_nothing_against_it(me, kind):
    assert check(GOOD[kind], kind, me)["stop"] == []


@pytest.mark.parametrize("kind", ["message", "caption"])
def test_rules_for_an_email_do_not_count_against_a_message_or_a_caption(me, kind):
    found = check("Hi! A lamp.", kind, me)
    assert found["stop"] == [] and not {"Subject", "Number of words", "Your name at the end", "Your question"} & {r["label"] for r in found["rows"]}
    assert {"Subject", "Number of words", "Your name at the end"} <= {r["label"] for r in check("Hi! A lamp.", "email", me, subject="")["rows"] if not r["ok"]}


@pytest.mark.parametrize("kind", anytext.KINDS)
@pytest.mark.parametrize(("words", "why"), [
    ("It costs 500 dollars.", "price"), ("You get 20% off.", "price"), ("The first film is a gift to you.", "gift"), ("We make it for free.", "gift"), ("It will be amazing.", "too big"),
    ("This goes viral.", "too big"), ("This is a game changer.", "too big"), ("Our blue widget is here.", "blue widget"), ("Ask for a bulk deal.", "bulk deal"), ("Better than Rival Reels.", "competitor"),
    ("Look at https://evil.example.org now.", "own links"), ("We guarantee more orders.", "promises"), ("You will sell more lamps.", "promises"), ("It will double your orders.", "promises"),
    ("We work with Fern Lane.", "do-not-contact list: Fern Lane"), ("It is good \u2014 and fast.", "long dash"), ("Hi {{name}}.", "slot"), ("It is am\u200bazing.", "too big"),
])  # fmt: skip
def test_what_counts_for_every_kind(me, kind, words, why):
    me = profile.save(replace(me, banned_words=["blue widget"], price_never=["bulk deal"], competitors=["Rival Reels"]))
    exclusions.add(brand="Fern Lane")
    text = GOOD[kind].replace("Robin Sample", f"{words}\n\nRobin Sample") if kind in ("email", "answer") and "I am Robin" not in GOOD[kind] else GOOD[kind].replace("One short film", f"{words} One short film")
    text = text if words in text else f"{GOOD[kind]} {words}"
    stop = check(text, kind, me)["stop"]
    assert any(why in x for x in stop), stop


def test_an_allowed_price_sentence_counts_for_all_but_an_answer(me):
    me = replace(me, price_words=["A film starts at 10 dollars."])
    text = "Hi Mira,\n\nA film starts at 10 dollars.\n\nRobin Sample"
    assert check(text, "message", me)["stop"] == [] and any("price" in x for x in check(text, "answer", me)["stop"])


@pytest.mark.parametrize("words", ["Friday works for me.", "We can start on Monday.", "We take your offer."])
def test_an_answer_may_not_agree_a_day_or_a_deal(me, words):
    assert any("Only you decide this" in x for x in check(CLOSED.replace("I will", f"{words} I will"), "answer", me)["stop"])
    assert check(CLOSED.replace("Hi Mira", "Hi June"), "answer", me)["stop"] == []


def test_the_subject_can_stand_in_the_text(me):
    assert check(f"Subject: The clay lamp\n\n{BODY}", "email", me, subject="")["stop"] == []
    assert any("price" in x for x in check(BODY, "email", me, subject="A film for 500 dollars")["stop"])
    assert check("Hi Mira,\n\nHere it is again in short.\n\nRobin Sample", "email", me, subject="Re: The clay lamp")["stop"] == [], "a follow-up may be short"


def test_your_own_name_is_no_big_word(me):
    assert check(f"{SHORT} Epic Films", "caption", replace(me, brand_name="Epic Films"))["stop"] == [] and check(f"{SHORT} Epic!", "caption", me)["stop"]


LINK = "https://cal.example.com/robin"


@pytest.mark.parametrize("words", [
    "Hi Mira, let us meet on Monday at 3 pm.", "Hi Mira, I will call you on Friday at 15:00. Deal!", "Hi Mira, can we talk on Friday at 10?", "Are you free at 10:30 tomorrow?",
    "We can start next week.", "Friday works for me.", "I accept your offer.", "The film is ready on 5 May.", "See you then!", "Your slot is booked.", "I will be in your shop tomorrow.",
    "Can we talk in the evening?",
])  # fmt: skip
def test_a_message_names_no_day_no_time_and_no_deal(me, words):
    assert any("You agree a time or a deal yourself" in x for x in check(words, "message", me)["stop"])


@pytest.mark.parametrize("words", [
    "Hi Mira, I saw your lamp. It came out in April. Can we do a 15 minute call this week?", "Your Sunday market looks nice. Can I show you a short idea?", "I read this about Clay & Moon: The shop opened on 5 May 2020. Can we do a short call?",
    "The lamp glows in the evening. We can show this in one film.", f"Thank you! You can ask for a time here: {LINK} I confirm the time myself.",
])  # fmt: skip
def test_a_fact_your_own_question_and_the_book_line_are_fine_in_a_message(me, words):
    me = replace(me, meet=replace(me.meet, booking_link=LINK))
    assert check(words, "message", me)["stop"] == []


@pytest.mark.parametrize("link", ["https://studio.example.com", f"{LINK}/other", "https://evil.example.org"])
def test_no_link_but_the_booking_link_stands_in_a_message(me, link):
    stop = check(f"{GOOD['message']} {link}", "message", replace(me, meet=replace(me.meet, booking_link=LINK)))["stop"]
    assert len(stop) == 1 and "No link may stand in a message" in stop[0] and "Only your booking link is fine." in stop[0]
    assert check(f"{SHORT} https://studio.example.com", "caption", me)["stop"] == []


def test_a_note_on_linkedin_is_short_and_that_is_only_advice(me):
    row = next(r for r in check("A clay lamp. " * 30, "message", me)["rows"] if r["label"] == "Length of a LinkedIn note")
    assert "300 or fewer" in row["why"] and not row["hard"] and check("A clay lamp.", "message", me)["stop"] == []


@pytest.mark.parametrize("start", ["Hi Mira, I will call you on Monday at 15:00,", "Hello, Friday is fine,", "Hi Friday works well, thank you,", "Dear Mira Sample, 5 May is good,"])
def test_a_day_in_the_line_of_the_greeting_counts_in_an_answer(me, start):
    assert any("Only you decide this" in x for x in check(f"{start}\nRobin Sample", "answer", me)["stop"])


@pytest.mark.parametrize("start", ["Hi June,", "Dear April Sample,", "Good morning June and May,"])
def test_a_person_can_be_called_like_a_month(me, start):
    assert check(CLOSED.replace("Hi Mira,", start), "answer", me)["stop"] == []


def test_a_long_message_is_only_advice(me):
    row = next(r for r in check("A clay lamp. " * 100, "message", me)["rows"] if r["label"] == "Length")
    assert not row["ok"] and not row["hard"] and check("A clay lamp. " * 100, "message", me)["stop"] == []


# On the page


@pytest.mark.parametrize("kind", anytext.KINDS)
def test_the_page_says_do_not_send_with_each_reason_or_that_you_read_it_yourself(me, kind):
    page = Page()
    html = page.press("/do/check-text", kind=kind, text=GOOD[kind], subject="The clay lamp").text
    assert "The fixed rules found nothing. Read it yourself." in html and "<strong>Do not send</strong>" not in html and f'value="{kind}" selected' in html
    html = page.press("/do/check-text", kind=kind, text=f"{GOOD[kind]} It costs 500 dollars. It is amazing.", subject="The clay lamp").text
    stop = html[html.index("<strong>Do not send</strong>") :].split("</ul>")[0]
    assert "looks like a price" in stop and "too big" in stop and "found nothing" not in html
    assert "Yes, this exact text" not in html and "Copy" not in html


@pytest.mark.parametrize("text", ["", "  \n "])
def test_an_empty_box_says_so(me, text):
    html = Page().press("/do/check-text", kind="email", text=text, subject="My subject").text
    assert "Paste a text first." in html and "Do not send" not in html and "found nothing" not in html and "My subject" in html


@pytest.mark.parametrize("broken", ["nonsense\n", "", None])
def test_a_list_that_cannot_be_read_is_a_loud_do_not_send(me, broken):
    paths.exclusions().unlink() if broken is None else paths.exclusions().write_text(broken)
    html = Page().press("/do/check-text", kind="caption", text=SHORT).text
    stop = html[html.index("<strong>Do not send</strong>") :].split("</ul>")[0]
    assert "exclusions.csv" in stop and "found nothing" not in html


def test_without_your_own_answers_nothing_is_called_fine(me):
    page = Page()
    paths.settings().write_text("{")
    html = page.press("/do/check-text", kind="caption", text=SHORT).text
    assert "<strong>Do not send</strong>" in html and "your own words were not checked" in html and "found nothing" not in html


def test_an_unknown_kind_gets_the_strictest_rules(me):
    assert check(SHORT, "poem", me)["kind"] == "email" and "Write a subject." in " ".join(check(SHORT, "poem", me, subject="")["stop"])
