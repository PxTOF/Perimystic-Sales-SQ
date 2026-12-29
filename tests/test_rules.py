from __future__ import annotations

import signal
from dataclasses import replace

import pytest
from conftest import BODY

from brain import approval, db, exclusions, plain, profile, rules, scout

SUBJECT = "Mira, the clay lamp at night"


def bad(subject, body, me, kind="first", hard=True):
    return [r["label"] for r in rules.check(subject, body, kind, me) if not r["ok"] and r["hard"] == hard]


def test_a_good_email_keeps_every_rule(me):
    found = rules.check(SUBJECT, BODY, "first", me)
    assert all(r["ok"] and r["why"] == "" for r in found)
    assert all(set(r) == {"ok", "hard", "label", "why"} for r in found)


@pytest.mark.parametrize("words", [
    "It costs $500.", "It is 500 USD.", "Only €40 a month.", "Pay £1,200.", chr(0x20B9) + "20000 for a film.", "INR 20,000 for all.", "R~s. 5000 only.",
    "R~s 5000 only.", "500 euros.", "ten thousand dollars.", "That is two la~kh ru~pees.", "We do it for 5k.", "You get 20% off.",
    "We give a discount.", "The first film is free.", "A free sample for you.", "We do it for free.", "No cost for you.", "It is on us.",
    "Our price is low.", "\uff04500 for all.", "5\u200b00 USD.", "We ask for fifteen hundred.", "It is 5\x0000 USD.", "A f\x07ree film for you.", "We film it for nothing.",
])  # fmt: skip
def test_money_and_gifts_are_found(me, words):
    # The "~" only keeps whole price words out of this file. The rule sees the full words.
    assert rules.money(words.replace("~", ""), me)


@pytest.mark.parametrize("words", [
    "We made 12 films for a shop.", "Can we do a 15 minute call this week?", "You opened in 2019.", "It went live on 3 June 2030.",
    "Feel free to say no.", "The soap is plastic-free.", "You sell from 9 to 5.", "The lamp is 30 cm high.", "It weighs two pounds of clay.",
    "We have worked for ten years.", "It is made at 1200 degrees.", "You ship to 40 countries.", "It was not for nothing.",
])  # fmt: skip
def test_no_false_alarm_for_other_numbers(me, words):
    assert not rules.money(words, me)


def test_only_the_whole_allowed_price_sentence_passes(me):
    me = replace(me, price_words=["A film costs 300 dollars."])
    assert not rules.money("Hi. A film costs 300 dollars. Thank you.", me)
    assert rules.money("Hi. A film costs 300 dollars or less. Thank you.", me)
    assert rules.money("Not true: we say a film costs 300 dollars.", me)
    assert rules.money("A film costs 300 dollars. A photo costs 50 dollars.", me)


@pytest.mark.parametrize(("change", "label"), [
    (lambda b: b.replace("by hand", "by hand \u2014 always"), "No long dash"),
    (lambda b: b.replace("by hand", "by hand \u2013 always"), "No long dash"),
    (lambda b: b.replace("lamp", "[product]", 1), "No empty slot"),
    (lambda b: b.replace("lamp", "{{product}}", 1), "No empty slot"),
    (lambda b: b.replace("\n\nRobin Sample", ""), "Your name at the end"),
    (lambda b: b + "\n\nP.S. One more thing.", "Your name at the end"),
    (lambda b: b.replace("lamp", "lamp from Example Studio", 1), "No example text"),
    (lambda b: b.replace("website", "website other.example.org/x", 1), "No strange link"),
    (lambda b: b + " " + "word " * 140, "Number of words"),
    (lambda b: "Hi Mira,\n\nRobin Sample", "Number of words"),
    (lambda b: "  ", "Text"),
])  # fmt: skip
def test_each_hard_rule(me, change, label):
    assert label in bad(SUBJECT, change(BODY), me)


def test_banned_words_count_as_whole_words(me):
    me = replace(me, banned_words=["lamp at", "clay"])
    assert "No banned word" in bad("Mira, a light", BODY, me)
    assert "No banned word" not in bad("Mira, a light", BODY.replace("clay", "clayware"), replace(me, banned_words=["clay"]))


def test_hyphen_and_own_website_are_fine(me):
    assert not bad(SUBJECT, BODY.replace("by hand", "by hand, well-made, see https://studio.example.com/"), me)


def test_subject(me):
    assert "Subject" in bad("", BODY, me)
    assert "Subject" in bad("a" * 81, BODY, me)
    assert "Subject" in bad("One\nBcc: x", BODY, me)
    assert "Subject" not in bad("a" * 80, BODY, me)
    assert "Subject" not in bad("Re: " + "a" * 80, BODY, me, "followup")


def test_a_follow_up_may_be_short(me):
    assert not bad("Re: Lamp", "Hi Mira,\n\nDid you see it?\n\nRobin Sample", me, "followup")


def test_advice_never_stops(me):
    text = BODY.replace(" this week?", "? Or later? We leverage synergy.")
    assert not bad(SUBJECT, text, me)
    assert {"Easy English", "One question", "Your question"} <= set(bad(SUBJECT, text, me, hard=False))


def test_numbers_in_words_and_figures_are_the_same():
    assert rules.numbers("twelve films, 1,200 cups and one lamp") == {"12", "1200"}


def test_pasted_words_and_the_do_not_contact_list(me):
    exclusions.add(brand="Fern Lane")
    found = {r["label"]: r for r in rules.check_text("We work with Fern Lane.", me)}
    assert not found["Do-not-contact list"]["ok"] and found["Do-not-contact list"]["hard"]
    assert all(r["ok"] for r in rules.check_text("We work with clay.", me) if r["hard"])


def test_a_broken_list_is_no_good_news(me, home):
    (home / "exclusions.csv").write_text("nothing\n")
    assert not next(r for r in rules.check_text("Hello.", me) if r["label"] == "Do-not-contact list")["ok"]


def test_plain_words():
    assert plain.check("The lamp is made by hand. It is warm.")["ok"]
    assert not plain.check("We facilitate comprehensive organisational transformation methodologies.")["ok"]
    assert plain.check("", ())["ok"]


def test_the_example_profile_is_not_complete():
    assert profile.make(profile.EXAMPLE).missing()


@pytest.mark.parametrize("words", [
    "It is 4999 a month.", "The total is 5000.", "499/month", "1200 per month", "30K/month", "at 1999 a month", "We charge 8k for it.",
    "only 4k per film", "It is 20k.", "You pay 12,000 in all.", "Our quote is 7000", "package of 30000", "25,000 + G~ST", "For only 1999!",
    "for around 1500.", "2.5 la~khs", "save 20%", "half off", "The first one is free", "we do the first film free", "R~s\n5000", "R~s\n\n5000",
    "The total is 2000.", "The total\nis 5000.", "We charge 1999.", "A film for 2000.", "49/month", "It is 49 a month.", "30 per film",
    "1,20,000 for the film", "300 each.", "It's free.", "Get one free.", "one thousand a month", "The first two films\nare free.", "two la~kh.",
])  # fmt: skip
def test_prices_without_a_currency_are_found(me, words):
    assert rules.money(f"Hi Mira,\n\n{words.replace('~', '')}", me)


@pytest.mark.parametrize("words", [
    "12 films", "We made 12 films.", "a 15 minute call", "We sell 4k video.", "We film in 4K.", "It is 4k.", "A 4k video for your shop.",
    "Since 2019 a film a year.", "In 2019 a film of your lamp went round.", "In 2019 each film was short.", "Your best year was 2019.",
    "You opened in 2000.", "It is 2030 now.", "The plan for 2031.", "The best pots of 2019.", "You have 20k followers.", "Your 4999 followers like it.",
    "You sell 300 lamps a month.", "It is open 24/7.", "Doors open at 9.30.", "It is 1200 degrees hot.", "A total of 1200 lamps.",
    "Is Tuesday free?", "Keep the week free.", "Your next free day", "The soap is free of plastic.", "Two films of 30 seconds each.",
    "100% cotton.", "20% of your films show it.", "It has 300 pages for 12 pots.", "Post 3 films a week.", "from 2019 to 2024.",
])  # fmt: skip
def test_no_false_alarm_for_years_films_and_4k(me, words):
    assert not rules.money(f"Hi Mira,\n\n{words}\n\nRobin Sample", me)


def test_words_around_an_allowed_price_do_not_grow_together(me):
    me = replace(me, price_words=["A film costs 300 dollars."])
    assert not rules.money("Ready for\nA film costs 300 dollars.\n1200.", me)
    assert rules.money("Ready for\n1200.", me)


def test_the_name_of_the_company_may_look_like_a_website(me):
    for site in ("", "https://www.moonpot.example.com/in"):
        own = replace(me, brand_name="Moonpot.example.com", website=site)
        assert rules.links("I am Robin from Moonpot.example.com. moonpot.example.com's films are short.", own) == []
        for other in ("https://moonpot.example.com", "moonpot.example.com/x", "shop.moonpot.example.com", "moonpot.example.com.evil.example.org", "hi@moonpot.example.com", "other.example.org", "evil.example.org?u=moonpot.example.com"):
            assert rules.links(f"See {other} now", own), other
    assert rules.links("I am from Moonpot.example.com.", me)


@pytest.mark.parametrize("words", [
    "It would run you 500.", "You would pay 80 for it.", "Only 99!", "5 gr~and", "two gr~and for all.", "Our day rate is 900.", "1500 all in",
    "5000 pe~sos", "500 kro~na", "KES~ 5000", "Sixty per film", "We will not charge you.", "You do not have to pay.", "We do the first one gratis.",
    "The first video is my gift.", "A film is free for you.", "It won't cost a thing", "We film free for the first month.", "Buy one get one.",
    "1000 monthly", "40 po~und a film", "five hundred for the film", "We ask 900.", "I would do it for 90.", "The bill is 700.", "at half the normal rate",
])  # fmt: skip
def test_more_ways_to_write_a_price_or_a_gift(me, words):
    assert rules.money(f"Hi Mira,\n\n{words.replace('~', '')}", me)


@pytest.mark.parametrize("words", [
    "You ship 1200 per month.", "Your team makes 1200 a month.", "You made just 500.", "Your page has 12k.", "Your work is free of dust.", "Is Tuesday free for you?",
    "Are you free for the first week of May?", "It will not cost you much time.", "Your buyers love our gift boxes.", "We put 500 all in one box.",
    "Your film runs for just 29 seconds.", "One piano, two grand halls.", "You use one pound of clay for a cup.",
])  # fmt: skip
def test_no_false_alarm_for_what_the_brand_makes(me, words):
    assert not rules.money(f"Hi Mira,\n\n{words}\n\nRobin Sample", me)


def test_a_count_does_not_hide_a_price(me):
    for words in ("You ship 1200 per month. Only 499 a month.", "You make 1200 euros a month.", "Pay 1200 per month."):
        assert rules.money(words, me)


@pytest.mark.parametrize("bit", ["one ", "one-", "1,1,", "hundred ", "a", "a.", "x+", "@", " "])
def test_a_nasty_text_cannot_freeze_the_app(me, bit):
    text = (bit * rules.MOST_LETTERS)[: rules.MOST_LETTERS - 100]
    signal.signal(signal.SIGVTALRM, lambda *_: pytest.fail("This takes much too long."))
    signal.setitimer(signal.ITIMER_VIRTUAL, 12)  # time of the processor, so a busy Mac does not count
    try:
        assert rules.check_text(text, me)
        found = rules.check_text(text * 10, me)
        assert [(r["ok"], r["hard"]) for r in found] == [(False, True)] and "too long" in found[0]["why"]
        assert "Text" in bad(SUBJECT, text * 10, me)
    finally:
        signal.setitimer(signal.ITIMER_VIRTUAL, 0)


def test_a_very_long_number_is_no_error(me):
    assert rules.numbers("9" * 5000) and rules.check_text("9" * 5000, me)


@pytest.mark.parametrize("words", ["Our \u0440ri\u0441e is low.", "You get a fr\u0435e video.", "It has a dis\u0441\u043eunt."])
def test_look_alike_letters_hide_no_price(me, words):
    assert rules.money(words, me)


# What nobody may promise or invent -----------------------------------------------------------------------------------------

LAMP = "It is made by hand in small batches."
FACTS = ("Clay & Moon", "June Sample", "The clay lamp is made by hand in small batches.", "The shop is open every Sunday from 9 to 12.", "Their balm is a healing balm for dry skin.",
         'A customer wrote about Moon Lamp: "It has an amazing glow at night."')  # fmt: skip


def with_line(line):
    return BODY.replace(LAMP, f"{LAMP} {line}")


@pytest.mark.parametrize("label, line", [
    ("No big words", "Your lamp is amazing."), ("No big words", "This can go viral."), ("No big words", "It is a must-have."),
    ("No promise", "We guarantee that you like it."), ("No promise", "Our film will make you more sales."), ("No promise", "One film can double your sales."),
    ("No promise", "You get better results."), ("No promise", "Films bring more customers."), ("No promise", "Our film will boost your shop."),
    ("No health claim", "Clay cures pain."), ("No health claim", "It helps with stress relief."), ("No health claim", "It treats acne."),
    ("No made-up visit or praise", "I just bought your lamp."), ("No made-up visit or praise", "We tried one of your cups."), ("No made-up visit or praise", "I love your work."),
    ("No made-up visit or praise", "I am a big fan."), ("No made-up visit or praise", "I went through your Instagram feed."), ("No made-up visit or praise", "Your latest reel is nice."),
    ("No borrowed proof", "We helped shops like yours."), ("No borrowed proof", "Our clients like it."), ("No borrowed proof", "We worked with similar brands."),
    ("No code word", "Just reply YES."), ("No code word", 'Comment "FILM" and we talk.'), ("No code word", "Answer with INFO."),
    ("No day, no time and no deal", "We can meet on Tuesday."), ("No day, no time and no deal", "Can we talk at 15:00?"), ("No day, no time and no deal", "We will film it next week."),
    ("No day, no time and no deal", "The film is ready in 5 days."), ("No day, no time and no deal", "You get it within two weeks."), ("No day, no time and no deal", "Delivery within 10 days."),
    ("No day, no time and no deal", "I can film on Sunday."), ("No day, no time and no deal", "It is a deal."),
])  # fmt: skip
@pytest.mark.parametrize("kind", ["first", "followup"])
def test_no_promise_and_nothing_invented(me, label, line, kind):
    got = [r for r in rules.check(SUBJECT, with_line(line), kind, me, FACTS) if r["hard"] and not r["ok"]]
    assert label in {r["label"] for r in got} and all(r["why"] for r in got)
    assert not [r for r in rules.check("Re: x", line, "reply", me) if r["label"] == label], "an answer to a person has its own rules"


@pytest.mark.parametrize("line", [
    "You are open every Sunday from 9 to 12.", "You call it a healing balm for dry skin.", 'Somebody wrote: "It has an amazing glow at night."', "It can make you a small film.",
    "We can make you one short film.", "Hi June, this is about the lamp.", "I saw the clay lamp on your website.", "If this is not for you, just tell me. Then I will not write again.",
    "You can answer this email in one short line.", "The lamps came out in April.", "Each lamp dries for 12 days.",
])  # fmt: skip
def test_true_words_from_a_saved_fact_may_stay(me, line):
    assert not [r for r in rules.check(SUBJECT, with_line(line), "first", me, FACTS) if r["hard"] and not r["ok"]], line


def test_your_own_saved_sentences_may_stay(me):
    mine = replace(me, proof=["We helped 12 shops, and their sales went up."], why_us="We guarantee one round of changes.", offer="We film in 3 days.", brand_name="Amazing Films",
                   price_words=["The first call is free."], call_to_action="Can we meet on Tuesday at 10:00?", sign_off="Best,\nRobin of Amazing Films")  # fmt: skip
    text = "Hi Mira,\n\nThe clay lamp is made by hand in small batches.\n\nWe film in 3 days. We guarantee one round of changes. We helped 12 shops, and their sales went up.\n\nCan we meet on Tuesday at 10:00?\n\nBest,\nRobin of Amazing Films"
    assert not [r for r in rules.check(SUBJECT, text, "first", mine) if r["hard"] and not r["ok"]]
    assert "No borrowed proof" in {r["label"] for r in rules.check(SUBJECT, text, "first", me) if not r["ok"]}, "for somebody else they are invented"


def test_the_yes_is_refused_too_also_for_your_own_words(conn, me, draft):
    approval.edit(conn, draft, SUBJECT, with_line("We can meet on Tuesday."))
    assert "You agree a time or a deal yourself" in approval.problem(conn, draft)
    approval.edit(conn, draft, SUBJECT, with_line("You are open every Sunday."))
    assert "Sunday" in approval.problem(conn, draft) or approval.problem(conn, draft) == ""
    approval.edit(conn, draft, SUBJECT, with_line("I love your work."))
    assert "what you did not tell" in approval.problem(conn, draft)
    approval.edit(conn, draft, SUBJECT, BODY)
    assert approval.problem(conn, draft) == ""


def test_a_fact_that_you_took_away_no_longer_covers_a_word(conn, me, draft):
    b = db.scalar(conn, "SELECT brand_id FROM drafts")
    n = scout.add_fact(conn, b, "Their balm is a healing balm.", "https://claymoon.example.com")
    approval.edit(conn, draft, SUBJECT, with_line("You make a healing balm."))
    assert approval.problem(conn, draft) == ""
    scout.remove_fact(conn, n)
    assert "health" in approval.problem(conn, draft)


def test_a_long_subject_is_only_advice(me):
    long = "The clay lamp of Clay and Moon at night"
    assert "Short subject" in bad(long, BODY, me, hard=False) and "Short subject" not in bad(long, BODY, me)
    assert "Short subject" not in bad(SUBJECT, BODY, me, hard=False)
