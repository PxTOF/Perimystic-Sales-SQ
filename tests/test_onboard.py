from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import ME
from test_app import PASSWORD, Page, jobs_end  # noqa: F401

from brain import choice, claude, clock, db, exclusions, keys, lanes, onboard, paths, profile, scout, sender, teach, writer

ANSWERS = {
    "company": {"brand_name": "Paper Boat Films", "website": "https://studio.example.com"},
    "owner": {"owner_name": "Robin Sample"},
    "sells": {"sells": "Short films for shops."},
    "client": {"target_client": "Small shops that sell handmade things."},
    "skip": {"skip_clients": "Big chains"},
    "offer": {"offer": "We plan and edit one short film.", "call_to_action": "Can we do a short call this week?"},
    "voice": {"voice": "Warm and plain."},
    "proof": {"proof": "We made 12 films for a test shop.\nWe work in small teams."},
    "rules": {"rules": "Never say that we used the product."},
    "never": {"never_brands": "Paper Moon Candles\nold.example.com", "never_people": "Kim Sample\nkim@example.com"},
    "email": {"address": "robin@example.com", "password": PASSWORD},
    "ai": {},
}


def at(name):
    """The address of one of the first questions. The ones about your brand live inside Ask your Brain."""
    return f"/welcome/{name}" if name in ("email", "ai") else f"/ask/start/{name}"


def go(page, name, go="next", **typed):
    return page.press(f"/do/welcome/{name}", referer=at(name), go=go, **typed)


def until(page, last):
    for name, typed in ANSWERS.items():
        if name == last:
            return
        assert go(page, name, **typed).url.path != at(name)


@pytest.fixture
def page():
    return Page()


@pytest.mark.parametrize("path", ["/", "/scout", "/writer", "/sender", "/auditor", "/meet", "/setup", "/brands/1", "/welcome/ready", "/welcome/voice", "/ask/start/voice", "/welcome/ai"])
def test_on_the_first_run_every_page_leads_to_the_welcome(page, path):
    got = page.get(path)
    assert got.status_code == 200 and got.url.path == "/welcome" and "Answer the first question" in got.text


def test_the_questions_cover_everything_in_the_right_order():
    assert onboard.NAMES == tuple(ANSWERS)


def test_the_whole_talk_from_the_first_to_the_last_question(page, conn):
    for n, (name, typed) in enumerate(ANSWERS.items(), 1):
        got = page.get(f"/welcome/{name}")
        html, part = got.text, f"Question {n} of 10" if n <= 10 else f"Part {n - 10} of 2"
        assert got.url.path == at(name) and part in html and html.count("<h1>") == 1
        assert ("Ask your Brain" in html and "Step 1 of 3" in html) == (n <= 10) and ("Step 2 of 3" in html) == (n > 10)
        assert all(f'name="{x}"' in html for x in typed)
        assert (">Skip for now<" in html) == bool(onboard.BY_NAME[name].skip)
        got = go(page, name, **typed)
    assert got.url.path == "/welcome/ready" and "Your Brain is set for Paper Boat Films" in page.get("/welcome").text
    me = profile.load()
    assert me.sells == "Short films for shops." and me.skip_clients == "Big chains" and me.offer != me.sells
    assert len(me.proof) == 2 and me.rules == ["Never say that we used the product."] and me.accounts[0].address == "robin@example.com"
    listed = exclusions.read()
    assert {r["brand"] for r in listed} >= {"Paper Moon Candles"} and {r["person"] for r in listed} >= {"Kim Sample"}
    assert {r["domain"] for r in listed} >= {"old.example.com"} and {r["email"] for r in listed} >= {"kim@example.com"}
    assert page.get("/").url.path == "/" and db.note(conn, onboard.NOTE) == onboard.DONE


def test_it_goes_on_where_you_stopped_after_a_restart(page):
    until(page, "offer")
    later = Page()  # a new start of the app
    got = later.get("/scout")
    assert got.url.path == "/welcome" and "Welcome back, Robin Sample" in got.text and "Go on with question 6" in got.text
    assert later.get("/welcome/ai").url.path == later.get("/ask/start/voice").url.path == "/ask/start/offer"
    assert "Short films for shops." in later.get("/ask/start/sells").text


def test_a_complete_profile_in_the_middle_does_not_end_the_talk(page):
    until(page, "proof")
    assert profile.load().missing() == []
    assert page.get("/").url.path == "/welcome"


def test_going_back_keeps_what_you_typed_and_the_furthest_place(page, conn):
    until(page, "voice")
    assert go(page, "voice", "back", voice="Calm.").url.path == "/ask/start/offer"
    assert profile.load().voice == "Calm." and db.note(conn, onboard.NOTE) == "voice"
    go(page, "company", brand_name="Paper Kite Films")
    assert db.note(conn, onboard.NOTE) == "voice" and profile.load().brand_name == "Paper Kite Films"
    assert go(page, "company", "back").url.path == "/welcome"


def test_back_with_words_that_cannot_be_saved_says_so(page):
    until(page, "owner")
    got = go(page, "owner", "back", owner_name='Robin "R" Sample')
    assert got.url.path == "/ask/start/company" and "was not saved" in got.text


@pytest.mark.parametrize("name", [s.name for s in onboard.STEPS if not s.skip])
def test_an_answer_that_is_needed_cannot_be_left_out(page, conn, name):
    until(page, name)
    for how in ("next", "skip"):
        assert go(page, name, how).url.path == at(name)
    assert onboard.place(conn) == name


@pytest.mark.parametrize("name", [s.name for s in onboard.STEPS if s.skip])
def test_the_others_can_be_skipped_and_the_page_says_what_it_means(page, conn, name):
    until(page, name)
    assert onboard.BY_NAME[name].skip[:40] in page.get(f"/welcome/{name}").text
    assert go(page, name, "skip").url.path != at(name)


def test_nobody_jumps_over_a_question(page, conn):
    until(page, "sells")
    assert go(page, "voice", voice="Loud").url.path == "/welcome"
    assert profile.load().voice == "" and onboard.place(conn) == "sells"


def test_the_example_is_not_an_answer(page):
    assert "only our example" in go(page, "company", brand_name=profile.EXAMPLE["brand_name"]).text


def test_a_refused_answer_stays_in_the_box(page):
    until(page, "sells")
    got = go(page, "sells", sells="We sell " + "x" * 2100)
    assert "too long" in got.text and "x" * 2100 in got.text and profile.load().sells == ""


def test_everything_typed_is_escaped(page):
    bad = "<script>alert(1)</script>"
    until(page, "sells")
    go(page, "sells", sells=bad)
    go(page, "client", target_client=bad)
    assert bad not in page.get("/welcome/sells").text and "&lt;script&gt;" in page.get("/welcome/sells").text
    assert go(page, "company", brand_name=bad).url.path == "/ask/start/company"  # names stand in a mail header
    go(page, "company", brand_name="A & B's {owner} {{ 7*7 }}")
    html = page.get("/welcome/voice").text + page.get("/welcome/owner").text
    assert "A &amp; B&#39;s" in html and "{{ 7*7 }}" in html and "A & B" not in html
    db_conn = db.connect()
    db.note(db_conn, onboard.NOTE, onboard.DONE)
    db_conn.close()
    html = page.get("/welcome/ready").text + page.get("/setup").text
    assert bad not in html and "A & B" not in html


# The do-not-contact question


def test_one_wrong_line_saves_nothing_and_keeps_the_text(page):
    until(page, "never")
    got = go(page, "never", never_brands="Paper Moon Candles\nClay, Moon", never_people="Kim Sample")
    assert got.url.path == "/ask/start/never" and "without a comma" in got.text and "Paper Moon Candles" in got.text
    assert exclusions.read() == []


@pytest.mark.parametrize("line", ["a, b", "kim@", "@!", "gmail.com", "***"])
def test_a_line_that_would_never_match_is_refused(conn, line):
    with pytest.raises(ValueError):
        onboard.save_never(conn, line, "")


def test_the_same_name_is_saved_one_time(conn):
    assert onboard.save_never(conn, "Paper Moon\npaper-moon\n@papermoon", "Kim") == 3
    assert onboard.save_never(conn, "PAPER MOON\nhttps://instagram.com/papermoon", "Kim") == 0
    assert len(exclusions.read()) == 3


def test_a_new_name_stops_its_waiting_email(conn, draft):
    onboard.save_never(conn, "Clay & Moon", "")
    assert db.scalar(conn, "SELECT status FROM drafts WHERE id=?", draft) == "blocked"


def test_a_name_can_be_taken_off_and_the_others_stay(conn):
    onboard.save_never(conn, "Paper Moon\nOld Shop", 'Kim')
    row = next(r for r in exclusions.read() if r["brand"] == "Paper Moon")
    onboard.drop_never(row)
    assert [r["brand"] or r["person"] for r in exclusions.read()] == ["Old Shop", "Kim"]
    with pytest.raises(ValueError):
        onboard.drop_never(row)
    assert not list(paths.home().glob("*.part"))


# The email account


def test_the_password_goes_only_into_the_keychain(page, conn):
    until(page, "email")
    got = go(page, "email", address="robin@example.com", password=PASSWORD)
    assert keys._find(sender.SERVICE + "robin@example.com") == PASSWORD
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    saved = b"".join(f.read_bytes() for f in paths.home().rglob("*") if f.is_file())
    assert PASSWORD.encode() not in saved and PASSWORD not in got.text + page.get("/welcome/email").text + page.get("/welcome/ready").text


def test_a_wrong_password_is_not_shown_and_leaves_no_account(page):
    until(page, "email")
    got = go(page, "email", address="robin@example.com", password="my-normal-secret-1")
    assert got.url.path == "/welcome/email" and "robin@example.com" in got.text and "my-normal-secret-1" not in got.text
    assert "my-normal-secret-1" not in str(page.app.state.messages._kept)
    assert profile.load().accounts == [] and keys._find(sender.SERVICE + "robin@example.com") is None


def test_a_corrected_address_takes_the_place_of_the_wrong_one(home):
    onboard.save_email("robn@example.com", "")
    onboard.save_email("robin@example.com", PASSWORD)
    assert [a.address for a in profile.load().accounts] == ["robin@example.com"]
    onboard.save_email("studio@example.com", "")
    assert [a.address for a in profile.load().accounts] == ["robin@example.com", "studio@example.com"]


# The summary


def states(conn, never=""):
    me = profile.load()
    return {a["name"]: a for a in onboard.team(me, never, sender.overview(conn), lanes.overview())}


def give_key(name):
    keys.save(lanes.plan()["providers"][name], "fake-key-for-tests-0001")


def test_without_keys_three_are_ready_and_the_sender_is_not(conn, me):
    onboard.change(accounts=[])
    got = states(conn)
    assert [got[x]["tag"] for x in ("Scout", "Writer", "Auditor")] == ["Ready, without AI"] * 3
    assert got["Sender"]["tag"] == "No email account yet"


def test_nobody_is_ready_with_open_answers_or_a_broken_list(conn, me):
    assert {a["tag"] for a in states(conn, "The list cannot be read.").values()} == {"Not ready"}
    onboard.change(voice="")
    assert {a["look"] for a in states(conn).values()} == {"bad"}


def test_a_saved_key_is_not_called_tested(conn, me):
    give_key("groq")
    assert states(conn)["Writer"]["tag"] == "Ready, AI not tested"
    with lanes._state() as c:
        c.execute("INSERT OR REPLACE INTO test VALUES (?,?,?,?)", ("groq", 1, "It works.", clock.iso()))
    assert states(conn)["Writer"]["tag"] == "Ready, with AI"


def test_a_tested_key_that_rests_does_not_speak_for_the_next_one(conn, me):
    p = lanes.plan()["providers"]["groq"]
    for n in (1, 2):
        keys.save(p, f"fake-key-for-tests-000{n}")
    lanes._remember("groq", True, "It works.")
    assert states(conn)["Writer"]["tag"] == "Ready, with AI"
    lanes._rest("groq:smart", 3000, "free limit reached")
    assert states(conn)["Writer"]["tag"] == "Ready, AI not tested"


def test_a_key_that_may_not_see_your_answers_does_not_help_the_writer(conn, me):
    give_key("nvidia")
    got = states(conn)
    assert got["Scout"]["tag"] == "Ready, AI not tested" and got["Writer"]["tag"] == "Ready, without AI"


def test_claude_makes_the_team_ready(conn, me, monkeypatch):
    choice.save(way="claude")
    give_key("groq")  # the free keys stay out until you tick that they may help
    got = states(conn)
    assert [got[x]["tag"] for x in ("Scout", "Writer", "Auditor")] == ["Ready, without AI"] * 3
    assert all("Claude cannot do it now. The page Connect your brain says why." in got[x]["say"] for x in ("Scout", "Writer", "Auditor"))
    monkeypatch.setattr(claude, "find", lambda: Path("/somewhere/claude"))
    got = states(conn)
    assert {got[x]["tag"] for x in ("Scout", "Writer", "Auditor")} == {"Ready, AI not tested"} and got["Writer"]["say"].endswith("Claude is not tested yet.")
    lanes._remember(lanes.CLAUDE, True, "It works.")
    assert states(conn)["Writer"]["tag"] == "Ready, with AI"
    lanes._rest(f"{lanes.CLAUDE}:smart", 3000, "the limit of your Claude plan is reached")
    assert states(conn)["Writer"]["tag"] == "Ready, without AI"
    choice.save(keys_too=True)
    got = states(conn)["Writer"]
    assert got["tag"] == "Ready, AI not tested" and got["say"].endswith("Your AI key is saved but not tested yet.")


def test_muse_is_not_asked_by_the_buttons_and_the_page_says_so(conn, me):
    choice.save(way="muse")
    give_key("groq")
    got = states(conn)
    assert {got[x]["tag"] for x in ("Scout", "Writer", "Auditor")} == {"Ready, without AI"}
    assert "The buttons here cannot use Muse, so ask Muse itself for this work." in got["Writer"]["say"]
    choice.save(keys_too=True)
    assert states(conn)["Writer"]["tag"] == "Ready, AI not tested"


def test_without_a_pick_that_can_be_read_no_ai_counts(conn, me, monkeypatch):
    monkeypatch.setattr(claude, "find", lambda: Path("/somewhere/claude"))
    give_key("groq")
    choice.file().write_text("{")
    got = states(conn)
    assert {got[x]["tag"] for x in ("Scout", "Writer", "Auditor")} == {"Ready, without AI"}
    assert "Pick again who does the thinking, on the page Connect your brain." in got["Writer"]["say"]


def test_the_sender_is_ready_only_after_a_test(conn, me, monkeypatch):
    monkeypatch.setattr(sender, "switched_off", lambda: False)
    sender.save_password("robin@example.com", PASSWORD)
    got = states(conn)["Sender"]
    assert got["tag"] == "Not ready" and got["test"] == ["robin@example.com"]
    monkeypatch.setattr(sender, "missing", lambda conn: "")
    assert states(conn)["Sender"]["tag"] == "Ready"
    db.note(conn, "paused", "Gmail sent a warning.")
    assert states(conn)["Sender"]["tag"] == "Stopped"


def test_the_sample_is_shown_saved_nowhere_and_sent_nowhere(page, me, conn, monkeypatch):
    monkeypatch.setattr(sender, "open_box", lambda *a: pytest.fail("no mail"))
    html = page.work("/do/sample", referer="/welcome/ready")
    assert "Your sample email is ready" in html and "Written by" in html and "Robin Sample" in html
    assert db.scalar(conn, "SELECT count(*) FROM drafts") == 0 and db.scalar(conn, "SELECT count(*) FROM brands") == 0
    onboard.change(voice="Very calm.")
    assert "Written by" not in page.get("/welcome/ready").text  # an old sample does not show the new voice


def test_the_sample_is_escaped_and_a_failure_is_said(page, me, monkeypatch):
    bad = {"subject": "<b>x</b>", "body": "<img src=x>", "made_by": "<i>m</i>", "checks": [{"ok": False, "hard": True, "label": "<u>", "why": "<s>"}]}
    monkeypatch.setattr(writer, "sample", lambda me, http=None: bad)
    assert not re.search(r"<b>x|<img src=x|<i>m|<u>|<s>", page.work("/do/sample", referer="/welcome/ready"))

    def broken(me, http=None):
        raise RuntimeError("secret detail")

    monkeypatch.setattr(writer, "sample", broken)
    html = page.work("/do/sample", referer="/welcome/ready")
    assert "This did not work" in html and "secret detail" not in html


def test_an_answer_changes_later_from_the_summary(page, me):
    html = page.get("/welcome/ready").text
    assert all(f'href="{at(n)}"' in html for n in onboard.NAMES)
    assert "Save" in page.get("/welcome/sells").text
    assert go(page, "sells", sells="Photos.").url.path == "/welcome/ready" and profile.load().sells == "Photos."
    assert go(page, "sells", "back", sells="Never mind").url.path == "/welcome/ready" and profile.load().sells == "Photos."
    go(page, "proof", proof="")
    assert profile.load().proof == []


def test_an_older_complete_install_is_not_asked_again(page, me):
    assert page.get("/").url.path == "/"
    onboard.change(voice="")
    got = page.get("/scout")
    assert got.url.path == "/scout" and "The setup is not finished" in got.text and "Almost there" in page.get("/welcome/ready").text


def test_a_broken_settings_file_is_shown_and_not_written_over(page, home):
    paths.settings().write_text("{")
    assert "cannot be read" in page.get("/").text
    assert "cannot be read" in go(page, "company", brand_name="New Name").text
    assert paths.settings().read_text() == "{"


# What the answers really do


def test_a_person_with_dots_in_the_name_is_saved_as_a_person(page, conn, me):
    onboard.save_never(conn, "", "A.K.Sample\nR.K.Example\nkim.example.com\nhttps://www.lee.example.com/about")
    rows = exclusions.read()
    assert [r["person"] for r in rows] == ["A.K.Sample", "R.K.Example", "kim.example.com", ""]
    assert [r["domain"] for r in rows][2:] == ["kim.example.com", "lee.example.com"]  # a website in this box still counts as one
    for name in ("A.K. Sample", "R. K. Example"):
        assert exclusions.hit({"name": "Tea One", "contact_name": name, "contact_email": "tea@teaone.example.com"})
        with pytest.raises(ValueError, match="do-not-contact"):
            scout.add_brand(conn, name="Tea One", website="https://teaone.example.com", contact_name=name, contact_email="tea@teaone.example.com")


@pytest.mark.parametrize("site", ["my shop", "shop", "me@example.com", "ftp://shop.example.com", "javascript:alert(1)"])
def test_a_website_that_is_none_is_refused(page, me, site):
    got = go(page, "company", brand_name="Paper Kite Films", website=site)
    assert got.url.path == "/ask/start/company" and "https://shop.example.com" in got.text and site in got.text
    assert "https://shop.example.com" in page.press("/do/profile", referer="/setup", **{**OLD_FORM, "website": site}).text
    assert profile.load().website == ME["website"]
    for good in ("", "shop.example.com", "https://www.shop.example.com/in"):
        go(page, "company", brand_name="Paper Kite Films", website=good)
        assert profile.load().website == good


OLD_FORM = {k: ME[k] for k in ("brand_name", "owner_name", "offer", "target_client", "voice", "call_to_action")}


def test_skip_with_an_empty_box_takes_the_old_answer_away(page):
    until(page, "proof")
    go(page, "proof", proof="We won a prize.")
    go(page, "proof", "skip", proof="We won a prize.")
    assert profile.load().proof == ["We won a prize."]
    assert go(page, "proof", "skip", proof=" ").url.path == "/ask/start/rules" and profile.load().proof == []


REFUSED = [
    ({"offer": "A free audit of your website."}, "free audit"),
    ({"offer": "We film one short clip, from $5 each."}, "price"),
    ({"call_to_action": "Do you want a free call?"}, "free call"),
    ({"offer": "We plan and edit one short film for you. " * 24}, "Use 130 or fewer"),
]


@pytest.mark.parametrize("typed, why", REFUSED)
def test_an_offer_that_can_never_get_a_yes_is_said_at_once_and_on_the_summary(page, conn, typed, why):
    until(page, "offer")
    got = go(page, "offer", **ANSWERS["offer"] | typed)
    assert got.url.path == "/ask/start/voice" and why in got.text and "cannot get a yes" in got.text and "Press Back" in got.text
    onboard.change(voice="Calm.")
    db.note(conn, onboard.NOTE, onboard.DONE)
    writer_now = states(conn)["Writer"]
    assert writer_now["tag"] == "Needs a change" and writer_now["look"] == "bad" and why in writer_now["say"]
    html = page.get("/welcome/ready").text
    assert "Your Brain is set" not in html and why in html
    assert "<details open><summary>What the checks say" in page.work("/do/sample", referer="/welcome/ready")
    go(page, "offer", **ANSWERS["offer"])
    assert states(conn)["Writer"]["tag"] == "Ready, without AI" and "Your Brain is set" in page.get("/welcome/ready").text


def test_a_name_from_the_list_in_your_own_words_is_said_on_the_summary(page, conn, me):
    onboard.change(proof=["We made 12 films for Oak Table Shop."])
    onboard.save_never(conn, "Oak Table Shop\nClay & Moon", "")
    assert "Oak Table Shop" in states(conn)["Writer"]["say"] and states(conn)["Writer"]["tag"] == "Needs a change"
    onboard.change(proof=[])
    assert states(conn)["Writer"]["tag"] == "Ready, without AI"  # the invented brand of the sample is no reason


def test_a_company_that_is_called_like_a_website_can_write(conn, me):
    onboard.change(brand_name="Moonpot.example", website="")
    assert states(conn)["Writer"]["tag"] == "Ready, without AI"


def test_with_a_key_that_works_a_hard_offer_is_a_warning(conn, me):
    onboard.change(offer="A free audit of your website.")
    give_key("groq")
    got = states(conn)["Writer"]
    assert got["look"] == "warn" and "free audit" in got["say"]


def test_the_offer_question_says_what_counts_as_a_price():
    assert "free" in onboard.BY_NAME["offer"].say and "price" in onboard.BY_NAME["offer"].say


def test_the_app_says_that_voice_and_rules_need_an_ai(page, conn, me):
    shop = {"name": "Clay & Moon", "contact_name": "Mira Sample"}
    facts = [{"kind": "product", "text": "The clay lamp is made by hand in small batches."}]
    onboard.change(voice="Loud.", rules=["Do not ask a question."])
    other = profile.load()
    assert writer.simple(shop, facts, me) == writer.simple(shop, facts, other)  # so the pages must not promise more
    for name in ("voice", "rules"):
        step = onboard.BY_NAME[name]
        assert "only with an AI." in step.say and "an AI, " in step.after
        assert "only with an AI." in page.get(f"/welcome/{name}").text
    got = states(conn)
    assert "voice" in got["Writer"]["say"] and "your own rules" in got["Auditor"]["say"]
    html = page.work("/do/sample", referer="/welcome/ready")
    assert "Written by simple text" in html and "your voice is not in it" in html and "Change your voice" not in html
    page.app.state.sample["text"] |= {"made_by": "gemini/some-model"}
    html = page.get("/welcome/ready").text
    assert "Change your voice" in html and "your voice is not in it" not in html


def test_the_welcome_does_not_promise_your_rules_or_voice(page):
    html = page.get("/welcome").text
    assert "against your rules" not in html and "in your voice" not in html and "checks them" in html


def test_words_of_the_questions_are_plain():
    words = " ".join([x for s in onboard.STEPS for x in (s.ask, s.say, s.after, s.skip, *(b.label + b.hint + b.must for b in s.boxes))])
    assert not re.search("[\u2012-\u2015]", words) and ME["brand_name"] not in words


# Awkward answers of a newcomer


NASTY = ["\x00", "\u2028x\u2028", "'\" <x>", "{{ 7*7 }} {% raw %}", "{brand}{owner}", "=1+1", ".", "@", "https://[::1", "x" * 2000, "\n\n\n", "9" * 1999, "\u200b"]


def test_strange_words_never_break_a_page_or_the_list(page):
    for name, typed in ANSWERS.items():
        for strange in NASTY:
            for how in ("next", "back", "skip"):
                assert go(page, name, how, **dict.fromkeys(typed, strange)).status_code == 200, (name, how, strange[:20])
            exclusions.read()
        go(page, name, **typed)
    assert page.get("/welcome/ready").status_code == page.get("/setup").status_code == 200


def test_a_wrong_line_after_a_good_one_saves_nothing(conn):
    for line in ("https://m.facebook.com/claymoon", "in.linkedin.com/in/mira", "https://www.instagram.com/p/Cxyz123/", "@gmail.com"):
        with pytest.raises(ValueError):
            onboard.save_never(conn, f"Paper Moon\n{line}", "")
        assert exclusions.read() == [], line


def test_an_address_copied_with_its_name_is_taken(conn):
    onboard.save_never(conn, "", "Mira Sample <mira@claymoon.example.com>\nmailto:kim@example.com")
    assert [r["email"] for r in exclusions.read()] == ["mira@claymoon.example.com", "kim@example.com"]
    with pytest.raises(ValueError, match="email address"):
        onboard.save_never(conn, "", "Mira mira@claymoon.example.com")


def test_an_at_sign_before_a_website_stops_the_website_too(conn):
    onboard.save_never(conn, "@claymoon.example.com\n@paper_moon\n@a-very-long-company-name-of-us.example.com", "")
    assert exclusions.hit({"name": "Other name"}, "mira@claymoon.example.com")
    assert exclusions.hit({"name": "Other name"}, "mira@a-very-long-company-name-of-us.example.com")
    assert exclusions.hit({"name": "Other name", "instagram": "claymoon.example.com"}) and exclusions.hit({"name": "Other", "instagram": "@paper_moon"})


def test_back_with_an_emptied_box_takes_the_old_answer_away(page):
    until(page, "proof")
    go(page, "proof", proof="We won a prize.")
    assert go(page, "proof", "back", proof="").url.path == "/ask/start/voice" and profile.load().proof == []
    go(page, "client", "back", target_client="")
    assert profile.load().target_client  # an answer that is needed stays


def test_a_key_that_reads_only_websites_does_not_end_the_step(page, me):
    done = lambda: re.search(r'<span class="mark (\w*)">.</span><div class="grow"><a href="/connect">Connect your brain</a>', page.get("/setup").text)[1] == "yes"
    give_key("nvidia")
    assert not done() and "helps only with websites" in page.get("/setup").text
    give_key("groq")
    assert done() and "helps only with websites" not in page.get("/setup").text


def test_no_question_asks_for_a_key_where_claude_would_do_as_well():
    said = [x for s in onboard.STEPS for x in (s.ask, s.say, s.after, s.skip)] + [x for q in teach.QUESTIONS for x in (q.ask, q.say, q.why, q.after)]
    assert not re.search(r"\bkeys?\b", " ".join(said))


def test_the_talk_promises_nothing_that_an_ai_may_break():
    words = " ".join(x for s in onboard.STEPS for x in (s.say, s.after, s.skip))
    for promise in ("Nothing else will be said", "no invented facts", "They are safe", "No email goes to them", "the emails say nothing", "the emails get better"):
        assert promise not in words


CHANGE_OFTEN = """
import sys
from brain import onboard, profile
box, *words = sys.argv[1:]
for i in range(40):
    if i and getattr(profile.load(), box) != word:
        sys.exit("Another program wrote an old answer over mine.")
    word = words[i % 2]
    onboard.change(**{box: word})
"""


def test_the_app_and_the_agents_change_answers_side_by_side(me):
    """Without the lock of _Alone one program writes the old answers of the others back."""
    work = (("offer", "One.", "Two."), ("voice", "Calm.", "Warm."), ("problem", "No time.", "No plan."))
    env = os.environ | {"PYTHONPATH": str(Path(onboard.__file__).resolve().parents[1])}
    running = [subprocess.Popen([sys.executable, "-c", CHANGE_OFTEN, *words], env=env, stderr=subprocess.PIPE, text=True) for words in work]
    assert [one.communicate(timeout=60)[1] for one in running] == ["", "", ""]
    now = profile.load()
    assert (now.offer, now.voice, now.problem) == ("Two.", "Warm.", "No plan.")
