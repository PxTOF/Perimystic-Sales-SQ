"""What you tell your Brain really reaches each agent, and what is only for you stays with you."""

from __future__ import annotations

import json
from dataclasses import asdict, replace

import pytest
from ai import GOOD_AUDIT, fake, ready
from conftest import BODY, ME

from brain import approval, auditor, db, exclusions, keys, lanes, profile, rules, scout, writer

LINK = "https://cal.example.com/robin/15min"
TAUGHT = {
    "problem": "Shops have no time for films.", "why_us": "One small team does it all. Nothing gets lost.", "price_range": "Secretrange 700 to 900",
    "price_never": ["bulk deal"], "words_use": ["handmade glow"], "competitors": ["Rival Reels"], "objections": ["No time = We do the work for you."],
    "faqs": ["Do you write the script? = Yes, in 2 drafts."], "service_area": "All of Narnia.", "languages": "Elvish and English.",
    "social_links": ["https://social.example.com/paperboat"], "contact_rules": ["Never write to schools."], "approval_rules": ["Delivery dates"],
    "meet": {"booking_link": LINK, "windows": [["09:07", "11:53"]], "timezone": "Europe/Madrid", "joins": "Kim Helper", "weekdays": [1, 3]},
}  # fmt: skip
PRIVATE = ("Secretrange", "700", "09:07", "11:53", "Europe/Madrid", "Tuesday")
OWN_RULES = ("Never say that we used the product.", "Delivery dates", "Never write to schools.", "bulk deal")
GOOD = {"subject": "Mira, the clay lamp at night", "body": BODY, "fact_ids": [1]}
WANTS = "Thank you! Can we have a call about this?"


@pytest.fixture
def me(home):
    return profile.save(profile.make(ME | TAUGHT))


@pytest.fixture
def fact(conn, brand):
    conn.execute("INSERT INTO facts(brand_id,kind,text,source,created_at) VALUES (?,'product','The clay lamp is made by hand in small batches.','x','2030-01-01')", (brand,))


def answer(conn, brand, text, http=None):
    return db.one(conn, "SELECT * FROM drafts WHERE id=?", writer.draft_reply(conn, auditor.add_reply(conn, brand, text), http=http))


def bad(text, me):
    return [r["label"] for r in rules.check_text(text, me) if r["hard"] and not r["ok"]]


def run_all(conn, brand):
    ready()
    http, seen = fake(write=GOOD, audit=GOOD_AUDIT, judge={"fit": "good", "why": "x"}, reply={"body": "Hi Mira,\n\nThank you.\n\nRobin Sample"})
    writer.write_first(conn, brand, http=http)
    scout._fit(conn, db.one(conn, "SELECT * FROM brands"), http)
    answer(conn, brand, WANTS, http)
    return dict(seen)


# Where each answer arrives


def test_each_answer_reaches_its_agents_and_the_private_ones_reach_none(conn, me, brand, fact):
    seen = run_all(conn, brand)
    both = (me.why_us, me.service_area, me.languages, *OWN_RULES)
    wanted = {
        "write": (*both, me.problem, "handmade glow", "Rival Reels"),
        "audit": (*both, me.problem),
        "judge": (me.problem, me.service_area, me.languages, "Rival Reels", "Never write to schools."),
        "reply": (*both, me.objections[0], me.faqs[0], "Discovery call, 15 minutes, by video", "Kim Helper", LINK),
    }
    assert set(seen) == set(wanted)
    for task, words in wanted.items():
        assert not [w for w in words if w not in seen[task]], task
        assert not [w for w in PRIVATE if w in seen[task]], task
        assert "{{" not in seen[task]


def test_empty_answers_read_well(conn, home, brand, fact):
    profile.save(profile.make(ME))
    for task, prompt in run_all(conn, brand).items():
        said = prompt.split("<<<DATA\n")[0]
        assert "not known" in said and not [x for x in said.split("\n") if x.endswith(": ") or x == "- "], task


def test_the_reading_of_a_website_gets_no_answer_of_yours(me):
    p = lanes.plan()["providers"]["groq"]
    keys._store(p["service"], p["account"], "fake-key-for-tests-only")
    http, seen = fake(read={"facts": []})
    scout._ai_facts([scout.Sheet(url="https://claymoon.example.com", text="We shape clay lamps by hand in our small studio.")], http)
    words = [str(x) for v in asdict(me).values() for x in (v if isinstance(v, list) else [v]) if isinstance(x, str) and len(x) > 3]
    assert [t for t, _ in seen] == ["read"] and not [w for w in words if w in seen[0][1]]


@pytest.mark.parametrize(("change", "counts"), [
    ({}, False), ({"skip_clients": "Chains"}, True), ({"competitors": ["Rival Reels"]}, True), ({"contact_rules": ["No schools"]}, True),
])  # fmt: skip
def test_a_skip_counts_when_you_said_who(conn, home, brand, fact, change, counts):
    ready()
    profile.save(profile.make(ME | change))
    http, _ = fake(judge={"fit": "skip", "why": "They make films too."})
    assert ("a kind you skip" in scout._fit(conn, db.one(conn, "SELECT * FROM brands"), http)) == counts


def test_the_auditor_counts_the_same_list_of_rules(conn, me, draft):
    ready()
    http, _ = fake(audit=GOOD_AUDIT | {"broken_rules": [2, "3", 9]})
    assert auditor.audit(conn, draft, http=http)["ai"]["broken_rules"] == me.all_rules[1:3]


# The hard rules


@pytest.mark.parametrize(("words", "label"), [
    ("We beat rival\nreels.", "No competitor named"), ("Ask for our Bulk Deal.", "No money words you ruled out"),
    ("The rival is quick. Reels are short.", ""), ("A bulk dealer.", ""),
])  # fmt: skip
def test_competitors_and_money_words_stop(conn, me, draft, words, label):
    assert bad(words, me) == [label] * bool(label)
    if label:
        conn.execute("UPDATE drafts SET body=? WHERE id=?", (BODY.replace("One short film", f"{words} One short film"), draft))
        with pytest.raises(approval.Refused, match="competitor|money"):
            approval.approve(conn, draft, approval.mark(db.one(conn, "SELECT * FROM drafts")))


@pytest.mark.parametrize(("link", "good"), [
    ("https://studio.example.com", True), ("social.example.com/paperboat/", True), (LINK, True), ("https://social.example.com/other", False),
    ("https://cal.example.com/robin", False), ("https://social.example.com", False), (f"{LINK}/x", False), ("other.example.org/x", False),
])  # fmt: skip
def test_only_your_own_links_pass(me, link, good):
    assert (not rules.links(f"See {link}.", me)) == good
    assert rules.links(f"See {link}.", replace(me, website="", social_links=[], meet=profile.Meet()))


def test_a_competitor_in_an_ai_draft_is_repaired(conn, me, brand, fact):
    ready()
    http, seen = fake(write=[GOOD | {"body": BODY.replace("One short film", "Unlike Rival Reels, one short film")}, GOOD], audit=GOOD_AUDIT)
    draft = writer.write_first(conn, brand, http=http)
    assert db.scalar(conn, "SELECT body FROM drafts WHERE id=?", draft) == BODY and "name no other company" in seen[1][1]


# The first email


def test_numbers_that_you_taught_are_known_but_not_your_prices(me):
    me = replace(me, problem="They lose 41 hours.", why_us="We are 42.", service_area="43 towns", words_use=["44 lamps"])
    known = writer._known_numbers([], {"name": "Clay", "contact_name": ""}, me)
    assert {"41", "42", "43", "44", "15"} <= known and not {"700", "900"} & known


@pytest.mark.parametrize(("proof", "there"), [([], True), (["We made 12 films for a test shop."], False)])
def test_the_simple_text_says_why_you_when_there_is_no_proof(me, proof, there):
    body = writer.simple({"name": "Clay & Moon", "contact_name": "Mira"}, [{"kind": "story", "text": "Two sisters run it."}], replace(me, proof=proof))[1]
    assert ("One small team does it all." in body) == there and "Nothing gets lost" not in body and me.problem not in body


@pytest.mark.parametrize(("change", "there", "gone"), [
    ({}, ["Hi Mira", ME["offer"], "One small team does it all.", ME["call_to_action"]], ["Nothing gets lost", TAUGHT["problem"]]),
    ({"why_us": "", "call_to_action": ""}, ["We made 12 films"], ["  "]), ({"offer": "", "sells": "Short films"}, ["What we do: Short films."], []),
])  # fmt: skip
def test_the_try_line(conn, me, change, there, gone):
    got = writer.try_line(replace(me, **change))
    assert all(x in got["text"] for x in there) and not any(x in got["text"] for x in gone) and got["checks"] == []


def test_the_try_line_shows_a_broken_rule_and_needs_an_offer(me):
    assert writer.try_line(profile.Profile()) == {"text": "", "checks": []}
    assert [r["label"] for r in writer.try_line(replace(me, offer="We film for 500 dollars."))["checks"]] == ["No price"]


# Answers


@pytest.mark.parametrize("words", [
    f"You can ask for a time here: {LINK}", "I like a call of 15 minutes, by video. Which times suit you? I confirm the time myself.", "Yes, in 2 drafts.",
])  # fmt: skip
def test_a_good_ai_answer_about_a_call_is_kept(conn, me, brand, words):
    ready()
    http, _ = fake(reply={"body": f"Hi Mira,\n\nThank you. {words}\n\nRobin Sample"})
    d = answer(conn, brand, WANTS, http)
    assert d["made_by"].startswith("gemini/") and words in d["body"] and d["why"].startswith("They seem to want a call.")


@pytest.mark.parametrize("words", [
    "Yes, 15:00 is good.", "Let us talk at 15.", "15 works for me.", "That time works for me.", "See you then.", "The 15th is fine.", "In the afternoon then.",
    "At three on the phone.", "Friday is fine.", "It is 700.", "That sum is fine.", "We do a bulk deal.", "See https://studio.example.com",
    "See https://social.example.com/paperboat", "See https://cal.example.com/robin", f"See {LINK}/friday", f"See {LINK.upper()}",
])  # fmt: skip
def test_an_ai_answer_agrees_no_time_no_price_and_no_other_link(conn, me, brand, words):
    ready()
    http, _ = fake(reply={"body": f"Hi Mira,\n\nThank you. {words}\n\nRobin Sample"})
    d = answer(conn, brand, "Friday at 15:00 for 700?", http)
    assert d["made_by"] == "simple text" and words not in d["body"]


def test_your_last_lines_may_hold_your_website(conn, me, brand):
    profile.save(replace(me, sign_off="Robin\nhttps://studio.example.com"))
    d = answer(conn, brand, WANTS)
    assert LINK in d["body"] and d["why"].startswith("They seem")


@pytest.mark.parametrize(("meet", "there"), [
    ({"booking_link": LINK}, ["a call of 15 minutes, by video", f"ask for a time here: {LINK}"]), ({"mode": "phone"}, ["by phone", "Which times suit you?"]),
    ({"types": ["sales"], "mode": "person"}, ["a meeting of 30 minutes, in person", "I confirm the time myself."]),
])  # fmt: skip
def test_without_an_ai_the_answer_says_what_call_you_like(conn, me, brand, meet, there):
    profile.save(replace(me, meet=profile.make({"meet": TAUGHT["meet"] | {"booking_link": ""} | meet}).meet))
    d = answer(conn, brand, WANTS)
    assert all(x in d["body"] for x in there) and not [x for x in PRIVATE if x in d["body"]]
    assert "Tuesday and Thursday, 09:07 to 11:53, Europe/Madrid" in d["why"] and "Only you pick" in d["why"]
    with pytest.raises(approval.Refused):
        approval.approve(conn, d["id"], approval.mark(d))


@pytest.mark.parametrize(("text", "call"), [
    (WANTS, True), ("Let's talk.", True), ("Call me.", True), ("Yes, a short call is fine", True), ("I would like a\nmeeting.", True), ("Happy to chat!", True),
    ("No thanks, no call.", False), ("Please don\u2019t call me.", False), ("Not interested in a call.", False), ("Can we have a call? Stop.", False),
    ("Unsubscribe me and call me.", False), ("Please remove us, or we call you.", False), ("What does it cost?", False), ("I would like to talk to my partner.", False),
    ("Thanks, send me more.\n\nOn Monday Robin wrote:\nCan we do a 15 minute call this week?", False), ("Send more.\n> Can we have a call?", False),
])  # fmt: skip
def test_only_a_clear_wish_for_a_call_counts(conn, me, brand, text, call):
    reply = auditor.add_reply(conn, brand, text)
    if db.scalar(conn, "SELECT status FROM brands") == "stopped":  # a clear no puts them on the do-not-contact list, so there is no answer to draft
        with pytest.raises(writer.NoDraft):
            writer.draft_reply(conn, reply)
        assert not call
        return
    d = db.one(conn, "SELECT * FROM drafts WHERE id=?", writer.draft_reply(conn, reply))
    assert ("a call of 15 minutes" in d["body"]) == call == ("want a call" in d["why"]) and "come back to you" in d["body"]


def test_the_plain_answer_stays_when_the_words_on_a_call_break_a_rule(conn, me, brand):
    profile.save(replace(me, banned_words=["minutes"]))
    d = answer(conn, brand, WANTS)
    assert "minutes" not in d["body"] and "come back to you" in d["body"] and "want a call" in d["why"]


def test_two_notes_on_one_answer_are_both_kept(conn, me, brand):
    ready()
    http, _ = fake(reply={"body": "x", "injection_suspected": True})
    why = answer(conn, brand, WANTS, http)["why"]
    assert "orders for an AI" in why and "want a call" in why


# After a call


def test_the_thank_you_after_a_call(conn, me, brand, draft):
    conn.execute("UPDATE drafts SET to_email='old@claymoon.example.com'")
    conn.execute("UPDATE drafts SET status='approved', approved_mark='x', approved_at='x'")
    conn.execute("UPDATE drafts SET status='sent', sent_at='2030-01-01T10:00:00+00:00'")
    d = db.one(conn, "SELECT * FROM drafts WHERE id=?", writer.after_call(conn, brand))
    assert (d["kind"], d["status"], d["made_by"], d["to_email"]) == ("reply", "ready", writer.SIMPLE, "old@claymoon.example.com")
    assert d["subject"] == "Re: Mira, the clay lamp at night" and "yourself" in d["why"] and "next step" in d["body"]
    assert not writer._answer_wrong(d["subject"], d["body"], "Hi Mira,", me) and not rules.numbers(d["body"])
    with pytest.raises(approval.Refused):
        approval.approve(conn, d["id"], approval.mark(d))


def test_no_thank_you_when(conn, me, brand):
    with pytest.raises(ValueError, match="gone"):
        writer.after_call(conn, 999)
    exclusions.add(domain="claymoon.example.com")
    with pytest.raises(ValueError, match="do-not-contact"):
        writer.after_call(conn, brand)
    profile.save(profile.Profile())
    with pytest.raises(ValueError, match="Set up is not finished"):
        writer.after_call(conn, brand)
    conn.execute("UPDATE brands SET status='stopped'")
    profile.save(me)
    with pytest.raises(ValueError, match="stopped"):
        writer.after_call(conn, brand)
    assert not db.scalar(conn, "SELECT count(*) FROM drafts")


def test_older_settings_still_work(conn, home, brand, fact):
    file = home / "settings.json"
    file.write_text(json.dumps(ME))
    assert profile.load().all_rules == ME["rules"]
    writer.write_first(conn, brand)
    assert "a call of 15 minutes" in answer(conn, brand, WANTS)["body"]
