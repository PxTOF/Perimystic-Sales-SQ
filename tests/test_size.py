"""The size of a brand comes only from a stated yearly revenue, and the followers only from the eyes of the owner."""

from __future__ import annotations

import json
import re
from dataclasses import replace

import pytest
from conftest import BODY, ME
from test_app import alone, jobs_end, page  # noqa: F401
from test_scout import site

from brain import agent, approval, auditor, choice, db, messages, profile, replies, scout, size, web, writer

SAID = "Our annual revenue is $2 million in 2024."
RANGE = {"size_min": 1_000_000, "size_max": 5_000_000, "size_currency": "USD"}


@pytest.fixture(autouse=True)
def fresh():
    web._last.clear()


def owner(me, **change):
    return profile.save(replace(me, **change))


def fact(conn, brand, text="The clay lamp is made by hand in small batches."):
    return scout.add_fact(conn, brand, text, "you")


def save(conn, brand, amount="2,000,000", money="USD", evidence=SAID, source=""):
    size.by_hand(conn, brand, evidence=evidence, amount=amount, money=money, source=source)


def result(conn, brand, me):
    return size.judge(size.row(conn, brand), me)["result"]


# What counts as a stated yearly revenue


@pytest.mark.parametrize("text, amount, money", [
    (SAID, 2_000_000, "usd"), ("We made 2.5 crore in turnover last year.", 25_000_000, "inr"), ("Annual turnover: EUR 3,000,000", 3_000_000, "eur"),
    ("Our yearly revenue is 4 lakh.", 400_000, "inr"), ("Clay & Moon has a turnover of Rs. 25,00,000 a year.", 2_500_000, "inr"),
    ("Our annual revenue is over 3.000.000 euros.", 3_000_000, "eur"), ("Our revenue in 2023 was \u00a31.2m.", 1_200_000, "gbp"),
    ("Clay & Moon made $900K in revenue in 2022.", 900_000, "usd"), ("Our yearly turnover is 2,5 million euros.", 2_500_000, "eur"),
])  # fmt: skip
def test_a_clear_sentence_is_read(text, amount, money):
    assert size.stated(text, "Clay & Moon") == (amount, money)


@pytest.mark.parametrize("text", [
    "We raised $2 million last year and our revenue grew.", "Our revenue goal is $5 million a year.", "Our company is valued at $9 million, with yearly revenue.",
    "Our customers earn $2 million in revenue a year.", "We have 40 people and a yearly revenue.", "We sell lamps for $20 a year.",
    "The candle market has an annual revenue of $4 billion.", "Our revenue was $2 million.", "Our monthly revenue is $2 million a year.",
    "Our annual revenue is $2 million, up from $1 million.", "We help brands reach an annual revenue of $2 million.", "We have 2 million followers a year.",
    "We want an annual revenue of $2 million.", "Our annual revenue is not $2 million.", "Is our annual revenue $2 million?", "We sold 2 million candles last year.",
    "Our annual revenue is less than $2 million.", "Our revenue is $2 million since 2015.", "Annual revenue per employee: $200,000",
])  # fmt: skip
def test_everything_else_does_not_count(text):
    assert size.stated(text, "Clay & Moon") is None


def test_two_different_sums_are_not_taken_but_the_newest_year_wins():
    found, note = size.find([("https://a.example.com", "Our annual revenue is $2 million.\nOur annual revenue is $3 million.")], "Clay")
    assert found is None and "more than one yearly revenue" in note
    found, note = size.find([("https://a.example.com", "Our revenue in 2021 was $2 million. Our revenue in 2024 was $3 million.")], "Clay")
    assert found["amount"] == 3_000_000 and note == "" and found["evidence"] == "Our revenue in 2024 was $3 million."


def test_scout_keeps_the_exact_sentence_with_its_page(conn, me, brand):
    pages = {"/": f"<title>Clay &amp; Moon</title><p>We shape clay lamps by hand.</p><p>{SAID}</p>"}
    say = scout.look(conn, brand, http=site(pages), resolver=lambda *_: ["93.184.216.34"])["say"]
    r = size.row(conn, brand)
    assert (r["evidence"], r["amount"], r["currency"], r["by_hand"]) == (SAID, 2_000_000, "usd", 0) and r["source"].startswith("https://claymoon.example.com") and r["at"]
    assert "It states a yearly revenue: 2,000,000 USD." in say
    assert SAID not in [f["text"] for f in writer._facts(conn, brand)]  # the sentence is no fact


def test_what_you_wrote_stays_and_what_you_deleted_does_not_come_back(conn, me, brand):
    found = {"evidence": SAID, "amount": 2_000_000, "currency": "usd", "source": "https://claymoon.example.com/"}
    assert size.scouted(conn, brand, found)
    size.remove(conn, brand)
    assert not size.scouted(conn, brand, found) and size.row(conn, brand) is None
    save(conn, brand, "7 million", evidence="Our yearly revenue is 7 million dollars.")
    assert not size.scouted(conn, brand, found) and size.row(conn, brand)["amount"] == 7_000_000 and size.row(conn, brand)["source"] == "you"


# Your range


def test_no_range_changes_nothing(conn, me, brand):
    fact(conn, brand)
    save(conn, brand)
    assert size.judge(size.row(conn, brand), me) == {"result": "", "why": ""} and size.waits(conn, brand, me) == [] and scout.standing(conn, scout._brand(conn, brand)) == []
    assert writer.write_first(conn, brand)


def test_a_settings_file_from_before_loads(home, me):
    file = next(p for p in home.rglob("*.json") if "Paper Boat" in p.read_text())
    data = {k: v for k, v in json.loads(file.read_text()).items() if not k.startswith("size_") and k != "look_first"}
    file.write_text(json.dumps(data))
    old = profile.load()
    assert old.brand_name == ME["brand_name"] and (old.size_min, old.size_max, old.size_currency, old.size_small, old.look_first) == (0, 0, "", "tell", False)


@pytest.mark.parametrize("change", [
    {"size_min": -1}, {"size_min": "many"}, {"size_min": 5}, {"size_min": 9, "size_max": 5, "size_currency": "EUR"}, {"size_small": "stop"}, {"size_currency": "<b>"},
])  # fmt: skip
def test_a_wrong_range_is_refused(change):
    with pytest.raises(ValueError):
        profile.make(ME | change)


def test_the_result_follows_your_range_at_once(conn, me, brand):
    me = owner(me, **RANGE)
    assert result(conn, brand, me) == "unknown"
    save(conn, brand)
    assert result(conn, brand, me) == "ok"
    assert result(conn, brand, owner(me, size_min=3_000_000)) == "too small"
    assert result(conn, brand, owner(me, size_min=0, size_max=1_500_000)) == "too big"
    other = size.judge(size.row(conn, brand), owner(me, size_currency="EUR"))
    assert other["result"] == "unknown" and "does not change one currency into another" in other["why"] and "2,000,000 USD" in other["why"]
    assert not {"result", "why"} & {r[1] for r in conn.execute("PRAGMA table_info(sizes)")}  # nothing to become old


def test_wait_stops_the_writer_and_the_yes_until_you_looked(conn, me, brand, draft):
    d = db.one(conn, "SELECT * FROM drafts WHERE id=?", draft)
    me = owner(me, **RANGE, size_big="wait", size_small="wait")
    fact(conn, brand)
    save(conn, brand, "9 million")
    b = scout._brand(conn, brand)
    assert any("too big for your range" in x for x in scout.standing(conn, b)) and "too big" in approval.problem(conn, draft)
    with pytest.raises(approval.Refused, match="too big"):
        approval.approve(conn, draft, approval.mark(d))
    conn.execute("DELETE FROM drafts")
    with pytest.raises(ValueError, match="Look at the size"):
        writer.write_first(conn, brand)
    size.look_done(conn, brand, size.view(conn, brand, me)["mark"])
    assert scout.standing(conn, b) == [] and writer.write_first(conn, brand)
    owner(me, size_max=6_000_000)  # another range, so your look is old
    assert scout.standing(conn, b)


def test_an_old_page_does_not_count_as_a_look(conn, me, brand):
    me = owner(me, **RANGE, size_unknown="wait")
    seen = size.view(conn, brand, me)["mark"]
    save(conn, brand, "9 million")
    with pytest.raises(ValueError, match="Look again"):
        size.look_done(conn, brand, seen)


def test_a_follow_up_is_not_stopped_by_the_size(conn, me, brand, draft):
    owner(me, **RANGE, size_unknown="wait", look_first=True)
    assert "size of this brand is not known" in approval.problem(conn, draft)
    later = writer._insert(conn, brand_id=brand, kind="followup", to_email="mira@claymoon.example.com", subject="The clay lamp again", body=BODY)
    assert not any(w in approval.problem(conn, later) for w in ("size", "Instagram"))


def test_only_tell_me_is_a_note_and_no_stop(conn, me, brand, draft, page):  # noqa: F811
    owner(me, **RANGE)
    save(conn, brand, "9 million")
    assert approval.problem(conn, draft) == ""
    for path in (f"/brands/{brand}", "/writer", "/sender"):
        assert "This brand is too big for your range." in page.get(path).text, path
    assert "too big, 9,000,000 USD a year" in page.get("/scout").text


def test_the_sentence_may_not_be_used_unless_it_is_a_fact(conn, me, brand, draft):
    save(conn, brand)
    body = BODY.replace("It is made by hand in small batches.", "Your annual revenue is 2 million a year.")
    conn.execute("UPDATE drafts SET body=? WHERE id=?", (body.replace("Your annual revenue is 2 million", "You made $2 million"), draft))
    assert size.claimed(conn, brand, "You made $2 million a year.") and "yearly revenue" in approval.problem(conn, draft)
    assert size.claimed(conn, brand, "I read that our annual revenue is high.") == ""
    fact(conn, brand, SAID)
    assert size.claimed(conn, brand, "You made $2 million a year.") == ""


# By hand


@pytest.mark.parametrize("change, why", [
    ({"evidence": ""}, "sentence"), ({"amount": ""}, "yearly revenue as a number"), ({"amount": "many"}, "not an amount"), ({"amount": "0"}, "above zero"),
    ({"evidence": "They have 40 employees.", "money": "USD"}, "not from staff"), ({"evidence": "They have 90000 followers."}, "not from staff"),
    ({"evidence": "Their yearly revenue is 5 million.", "money": ""}, "currency"),
])  # fmt: skip
def test_a_wrong_entry_by_hand_is_refused(conn, me, brand, change, why):
    with pytest.raises(ValueError, match=why):
        save(conn, brand, **{"evidence": SAID, "amount": "2 million", "money": "USD"} | change)
    assert size.row(conn, brand) is None


@pytest.mark.parametrize("number, source, day", [("", "phone", ""), ("12k", "phone", ""), ("-4", "phone", ""), ("12", "", ""), ("12", "phone", "2999-01-01"), ("12", "phone", "soon")])
def test_followers_need_an_exact_number_a_place_and_a_day(conn, me, brand, number, source, day):
    with pytest.raises(ValueError):
        size.save_followers(conn, brand, number, source, day)
    assert size.followers(conn, brand) is None


def test_look_first_waits_for_your_look_at_instagram(conn, me, brand, draft):
    me = owner(me, look_first=True)
    fact(conn, brand)
    assert approval.problem(conn, draft) == size.LOOK_FIRST and size.LOOK_FIRST in scout.standing(conn, scout._brand(conn, brand))
    conn.execute("UPDATE brands SET instagram='claymoon' WHERE id=?", (brand,))
    with pytest.raises(ValueError, match="Look at Instagram by hand"):
        messages.write(conn, brand, "instagram")
    size.save_followers(conn, brand, "12,300", "Their profile, on my phone")
    assert approval.problem(conn, draft) == "" and size.waits(conn, brand, me) == [] and size.followers(conn, brand)["number"] == 12300
    assert result(conn, brand, owner(me, **RANGE)) == "unknown"  # followers say nothing about the size


# The pages


def test_the_form_in_set_up(page, me):  # noqa: F811
    text = page.press("/do/size-range", referer="/setup", smallest="1,000,000", biggest="2.5 crore", currency="INR", small="wait", big="tell", unknown="wait", look_first="yes").text
    now = profile.load()
    assert (now.size_min, now.size_max, now.size_currency, now.size_small, now.size_big, now.size_unknown, now.look_first) == (1_000_000, 25_000_000, "INR", "wait", "tell", "wait", True)
    assert "1,000,000 INR to 25,000,000 INR" in text and "I look at Instagram by hand before the Writer starts" in text
    text = page.press("/do/size-range", referer="/setup", smallest="9", biggest="5", currency="EUR").text
    assert "must not be higher" in text and profile.load().size_max == 25_000_000
    assert "same currency" in page.press("/do/size-range", referer="/setup", smallest="$ 9", biggest="EUR 50", currency="").text
    assert "is not checked" in page.press("/do/size-range", referer="/setup").text and profile.load().size_max == 0 and profile.load().look_first is False


def test_size_and_followers_on_the_page_of_a_brand(page, conn, me, brand):  # noqa: F811
    owner(me, **RANGE, size_big="wait")
    here = f"/brands/{brand}"
    text = page.press(f"/do/brands/{brand}/size", referer=here, evidence=SAID, amount="9 million", currency="USD", source="their yearly report").text
    assert SAID in text and "9,000,000 USD, from their yearly report" in text and "too big" in text and "I looked. Go on with this brand" in text
    assert "The app never opens Instagram" in text
    mark = size.view(conn, brand, profile.load())["mark"]
    assert "You looked at this size." in page.press(f"/do/brands/{brand}/size/looked", referer=here, mark=mark).text
    assert SAID not in page.press(f"/do/brands/{brand}/size/remove", referer=here).text
    text = page.press(f"/do/brands/{brand}/followers", referer=here, number="12,300", where="My phone", day="2020-02-03").text
    assert "<strong>12,300</strong> followers, seen on 2020-02-03" in text and "12,300 followers" in page.get("/scout").text
    page.press(f"/do/brands/{brand}/followers/remove", referer=here)
    assert size.followers(conn, brand) is None


# The rest


def test_forget_person_keeps_the_size_but_not_a_sentence_with_the_name(conn, me, brand):
    save(conn, brand)
    size.save_followers(conn, brand, "10", "phone")
    scout.forget_person(conn, brand)
    assert size.row(conn, brand) and size.followers(conn, brand)
    conn.execute("UPDATE brands SET contact_name='Mira Sample' WHERE id=?", (brand,))
    save(conn, brand, evidence="Mira Sample says: our annual revenue is $2 million.")
    scout.forget_person(conn, brand)
    assert not conn.execute("SELECT 1 FROM sizes").fetchone() and size.followers(conn, brand)


def test_an_older_data_file_gets_the_tables(conn):
    new = {"messages", "linkedin", "sizes", "size_looks", "followers"}
    for name in new:
        conn.execute(f"DROP TABLE {name}")
    db.first_run()
    assert new <= {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def test_an_agent_sees_the_size_but_cannot_set_it(conn, me, brand):
    choice.save(way="claude", keys_too=False)
    owner(me, **RANGE, size_big="wait", look_first=True)
    save(conn, brand, "9 million")
    out = agent.do("brand", {"id": brand}, "Claude")
    assert out["size"]["result"] == "too big" and out["size"]["revenue"]["amount"] == 9_000_000 and out["followers"] == {}
    asks = agent.do("status", {}, "Claude")["needs_owner"]
    assert any("Look at Instagram by hand for 1 brand" in x for x in asks) and any("Look at the size of 1 brand" in x for x in asks)
    size.save_followers(conn, brand, "12", "phone")
    assert agent.do("brand", {"id": brand}, "Claude")["followers"]["number"] == 12
    assert not [c.name for c in agent.COMMANDS if any(w in c.name for w in ("size", "follower", "range"))]


def test_saving_your_company_keeps_the_range(page, me):  # noqa: F811
    owner(me, **RANGE, size_big="wait", look_first=True)
    was = re.search(r'name="was" value="([^"]*)"', page.get("/setup").text)[1]
    page.press("/do/profile", referer="/setup", was=was, **{k: ME[k] for k in ("brand_name", "owner_name", "target_client", "call_to_action")}, offer="We film small things.",
               words_min="20", words_max="130")  # fmt: skip
    now = profile.load()
    assert now.offer == "We film small things." and (now.size_min, now.size_max, now.size_currency, now.size_big, now.look_first) == (1_000_000, 5_000_000, "USD", "wait", True)


def test_words_of_a_stranger_never_become_code_and_no_agent_sees_the_name(page, conn, me, brand):  # noqa: F811
    bad, here = "<script>alert(1)</script>", f"/brands/{brand}"
    owner(me, **RANGE)
    page.press(f"/do/brands/{brand}/size", referer=here, evidence=f"Mira Sample says {bad}: our annual revenue is $2 million.", amount="2 million", currency="USD", source=bad)
    page.press(f"/do/brands/{brand}/followers", referer=here, number="5", where=bad)
    for path in (here, "/scout"):
        assert bad not in page.get(path).text
    assert "&lt;script&gt;" in page.get(here).text
    choice.save(way="claude", keys_too=False)
    assert "Sample" not in str({k: v for k, v in agent.do("brand", {"id": brand}, "Claude").items() if k in ("size", "followers", "messages")})


# What the second look found


@pytest.mark.parametrize("text", [
    "We give 1% of our annual revenue, about $20,000, to charity.", "Shop our annual sales, now from $19.", "Our annual revenue fell $300,000 last year.",
    "Our annual revenue grew $2 million last year.", "We lost $2 million of our yearly revenue in 2023.", "We refunded $5,000 of our annual revenue last year.",
    "Annual sales: now $19", "Our annual revenue is CHF 1'20'000.", "Our annual revenue is CHF 12'0 million.",
])  # fmt: skip
def test_a_part_a_change_or_a_price_is_no_yearly_revenue(text):
    assert size.stated(text, "Clay & Moon") is None and size.find([("https://a.example.com", text)], "Clay & Moon") == (None, "")


@pytest.mark.parametrize("text, amount, money", [
    ("Our annual revenue is CHF 1'200'000.", 1_200_000, "chf"), ("Our annual revenue is CHF 1\u2019200\u2019000.50.", 1_200_000, "chf"),
    ("Our annual revenue is EUR 1 200 000,50.", 1_200_000, "eur"), ("The shop has an annual revenue of $2 million.", 2_000_000, "usd"),
    ("We made $3 million in revenue last year.", 3_000_000, "usd"),
])  # fmt: skip
def test_other_ways_to_write_a_sum_are_read_whole(text, amount, money):
    assert size.stated(text, "Clay & Moon") == (amount, money)


@pytest.mark.parametrize("evidence, amount, money, why", [
    ("Our annual revenue is EUR 3 million.", "EUR 3 million", "USD", "The amount says EUR and the box says USD"),
    ("Our annual revenue is 3 million euros.", "3,000,000", "USD", "The sentence says EUR and you wrote USD"),
    ("Our annual revenue is 3 million euros.", "$3 million", "", "The sentence says EUR and you wrote USD"),
    ("Our annual revenue is US$3 million.", "3 million", "AUD", "The sentence says USD and you wrote AUD"),
    ("Our annual revenue is EUR 2.5 million.", "2.5", "EUR", "not a whole number"),
])  # fmt: skip
def test_two_currencies_or_half_a_number_are_refused(conn, me, brand, page, evidence, amount, money, why):  # noqa: F811
    text = page.press(f"/do/brands/{brand}/size", referer=f"/brands/{brand}", evidence=evidence, amount=amount, currency=money).text
    assert why in text and size.row(conn, brand) is None


@pytest.mark.parametrize("evidence, amount, money, saved", [
    ("Our annual revenue is $3 million.", "$3 million", "AUD", "aud"), ("Our annual revenue is 3 million dollars.", "3 million", "cad", "cad"),
    ("Our annual revenue is Rs 3 crore.", "3 crore", "PKR", "pkr"), ("Our annual revenue is 3 crore.", "3 crore", "AED", "aed"),
    ("Our annual revenue is \u00a53 million.", "3 million", "JPY", "jpy"), ("Our annual revenue is CHF 1'200'000.", "1'200'000", "", "chf"),
    ("Our annual revenue is EUR 3 million ($3.2 million).", "3 million", "EUR", "eur"),
])  # fmt: skip
def test_a_sign_of_many_countries_can_still_be_corrected(conn, me, brand, evidence, amount, money, saved):
    save(conn, brand, amount, money, evidence)
    assert size.row(conn, brand)["currency"] == saved


def test_the_range_takes_no_half_number(page, me):  # noqa: F811
    assert "not a whole number" in page.press("/do/size-range", referer="/setup", smallest="2.5", currency="EUR").text and profile.load().size_min == 0


def test_a_dollar_sign_alone_is_read_as_usd_and_the_page_says_so(conn, me, brand):
    me = owner(me, **RANGE)
    found = {"amount": 2_000_000, "currency": "usd", "source": "https://claymoon.example.com/"}
    why = lambda: size.judge(size.row(conn, brand), me)["why"]
    size.scouted(conn, brand, found | {"evidence": SAID})
    assert "The sentence says only $. The app reads it as USD." in why()
    assert "says only $" in size.judge(size.row(conn, brand), owner(me, size_currency="AUD"))["why"]
    for clear in ("Our annual revenue is US$2 million.", "Our annual revenue is 2 million US dollars.", "Our annual revenue is USD 2 million."):
        size.scouted(conn, brand, found | {"evidence": clear})
        assert "reads it" not in why(), clear
    save(conn, brand)
    assert "reads it" not in why()  # you wrote the currency yourself


# A person in the boxes


def test_forget_person_looks_into_every_box(conn, me, brand):
    conn.execute("UPDATE brands SET contact_name=''")
    messages.save_names(conn, brand, "", "Mira Sample")
    for text in ("Mira Sample opened the workshop with her sister.", "The lamps are blue."):
        fact(conn, brand, text)
    save(conn, brand, evidence="Mira Sample says our yearly revenue is 2 million dollars.")
    size.save_followers(conn, brand, "10", "LinkedIn of Mira Sample")
    scout.forget_person(conn, brand)
    assert [f["text"] for f in db.rows(conn, "SELECT text FROM facts")] == ["The lamps are blue."] and not conn.execute("SELECT 1 FROM sizes").fetchone()
    assert (size.followers(conn, brand)["number"], size.followers(conn, brand)["source"]) == (10, "you")


@pytest.mark.parametrize("source", ["Mira Sample told me on the phone", "a mail from mira@claymoon.example.com"])
def test_forget_person_reads_the_place_of_the_size_and_leaves_no_note(conn, me, brand, source):
    save(conn, brand, source=source)
    size.save_followers(conn, brand, "10", source)
    reply = auditor.add_reply(conn, brand, "Hello there, thank you.")
    replies.suspect(conn, db.one(conn, "SELECT * FROM replies WHERE id=?", reply), "doubt")
    scout.forget_person(conn, brand)
    assert not conn.execute("SELECT 1 FROM sizes").fetchone() and size.followers(conn, brand)["source"] == "you"
    assert [r["key"] for r in db.rows(conn, "SELECT key FROM note WHERE key LIKE 'reply%' OR key LIKE 'wrote%'")] == [f"wrote_back:{brand}"]


def test_a_company_page_on_linkedin_is_no_person(conn, me, brand):
    messages.save_names(conn, brand, "", "Clay & Moon")
    fact(conn, brand, "Clay & Moon makes lamps.")
    save(conn, brand, source="the website of Clay & Moon")
    scout.forget_person(conn, brand)
    assert db.rows(conn, "SELECT 1 FROM facts") and size.row(conn, brand)


def test_no_agent_sees_the_linkedin_name_in_the_boxes(conn, me, brand):
    conn.execute("UPDATE brands SET contact_name=''")
    messages.save_names(conn, brand, "", "Mira Sample")
    save(conn, brand, evidence="Mira Sample says our yearly revenue is 2 million dollars.")
    size.save_followers(conn, brand, "10", "LinkedIn of Mira Sample")
    choice.save(way="claude", keys_too=False)
    out = agent.do("brand", {"id": brand}, "Claude")
    assert "Sample" not in str(out) and out["followers"]["number"] == 10


def test_a_brand_that_wrote_back_waits_for_no_look(conn, me, brand):
    now = owner(me, **RANGE, size_unknown="wait", look_first=True)
    assert scout.held_back(conn, now)["all"] == 1
    auditor.add_reply(conn, brand, "Please delete my data.")
    scout.forget_person(conn, brand)
    assert scout.held_back(conn, now)["all"] == 0


def test_today_and_writer_say_that_the_writer_waits_for_your_look(page, conn, me, brand):  # noqa: F811
    look, big, waits = "Look at Instagram by hand for 1 brand", "Look at the size of 1 brand", "The Writer waits for your look at 1 brand."
    assert not [x for x in (look, big) if x in page.get("/").text] and "Pick a brand below" in page.get("/writer").text
    now = owner(me, **RANGE, size_unknown="wait", look_first=True)
    today, writer_page = page.get("/").text, page.get("/writer").text
    assert look in today and big in today and "Nothing waits for you." not in today
    assert waits in writer_page and "Pick a brand below" not in writer_page and "Brands without a first email" not in writer_page
    told = agent._for_owner_too(conn, now)
    assert len(told) == 2 and told[0].startswith(look) and told[1].startswith(big)
    size.save_followers(conn, brand, "10", "phone")
    size.look_done(conn, brand, size.view(conn, brand, now)["mark"])
    assert scout.held_back(conn, now) == {"instagram": 0, "size": 0, "all": 0} and "Pick a brand below" in page.get("/writer").text
    assert waits not in page.get("/writer").text and look not in page.get("/").text
