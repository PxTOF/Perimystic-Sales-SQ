"""Messages for Instagram and LinkedIn: the Writer drafts, the owner says yes, copies and sends. The app never opens or sends anything."""

from __future__ import annotations

import re
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest
from ai import fake, ready
from conftest import BODY
from test_app import alone, jobs_end, page  # noqa: F401

from brain import (
    agent,
    approval,
    auditor,
    choice,
    db,
    exclusions,
    lanes,
    messages,
    onepage,
    paths,
    profile,
    scout,
    sender,
    writer,
)
from brain.approval import Refused

FACT = "The clay lamp is made by hand in small batches."
ASK = "Can we do a 15 minute call this week?"
GOOD = (
    "Hi Mira, I saw that your clay lamp is made by hand in small batches. I am Robin, and we plan and edit short films for small shops."
    f" A film may show how that work looks. {ASK}"
)
SAID = {"channel": "instagram", "body": GOOD, "fact_ids": [1], "injection_suspected": False}


@pytest.fixture
def ig(conn, me, brand):
    """The brand can get a message on both channels."""
    fact(conn, brand)
    messages.save_names(conn, brand, "@claymoon", "Mira Sample")
    return brand


def fact(conn, brand, text=FACT):
    return scout.add_fact(conn, brand, text, "https://claymoon.example.com")


def shop(conn, name, *facts, **more):
    row = {"name": name, "instagram": re.sub(r"\W", "", name).lower(), "status": "good", "created_at": "2030-01-01"} | more
    n = conn.execute(f"INSERT INTO brands({','.join(row)}) VALUES ({','.join('?' * len(row))})", tuple(row.values())).lastrowid
    for f in facts:
        fact(conn, n, f)
    return n


def get(conn, n):
    return db.one(conn, "SELECT * FROM messages WHERE id=?", n)


def put(conn, brand, body=GOOD, channel="instagram", to="claymoon"):
    return conn.execute("INSERT INTO messages(brand_id,channel,to_name,body,created_at) VALUES (?,?,?,?,'2030-01-01')", (brand, channel, to, body)).lastrowid


def yes(conn, n):
    messages.approve(conn, n, messages.mark(get(conn, n)))
    return get(conn, n)


def hard(channel, body, me, name="Clay & Moon"):
    return messages._hard(messages.check(channel, body, me, {"name": name, "contact_name": "Mira Sample"}, [FACT]))


# The plain text without an AI


def test_a_plain_message_can_get_a_yes(conn, ig):
    for channel, to in (("instagram", "claymoon"), ("linkedin", "Mira Sample")):
        m = get(conn, messages.write(conn, ig, channel))
        assert (m["status"], m["to_name"], m["made_by"], m["fact_ids"]) == ("ready", to, "simple text", "[1]") and "made by hand in small batches" in m["body"]
        assert "\n" not in m["body"] and m["body"].endswith(ASK) and not re.search("[\u2012-\u2015]", m["body"])
        assert 25 <= len(m["body"].split()) <= 80 if channel == "instagram" else len(m["body"]) <= 300
        assert yes(conn, m["id"])["status"] == "approved" and messages.may_copy(conn, get(conn, m["id"]))
    assert not conn.execute("SELECT 1 FROM drafts").fetchone() and not conn.execute("SELECT 1 FROM steps WHERE who='Sender'").fetchone()


def test_a_long_offer_still_fits_into_a_linkedin_note(conn, me, ig):
    profile.save(replace(me, offer="We plan, film, edit and deliver many short films for small shops that sell things made by hand in their own workshop, and we do it with great care for every light and every sound."))
    assert len(get(conn, messages.write(conn, ig, "linkedin"))["body"]) <= 300


def test_a_question_that_names_a_day_becomes_a_short_call(conn, me, ig):
    for ask in ("Can we talk on Monday at 10:00?", "Book here: https://cal.example.com/robin", "Shall we? Or not?"):
        now = profile.save(replace(me, call_to_action=ask))
        assert messages.question(now) == "Can we do a short call?", ask
    assert get(conn, messages.write(conn, ig, "instagram"))["body"].endswith("Can we do a short call?")


# The checks


def test_a_good_message_breaks_no_rule(me):
    assert hard("instagram", GOOD, me) == [] and hard("linkedin", GOOD, me) == []


@pytest.mark.parametrize("body, why", [
    ("", "empty"), (GOOD.replace("Hi Mira, I", "Dear Mira, I"), "looks like an email"), (GOOD.replace("Hi Mira, ", "Hi Mira,\n\n"), "looks like an email"),
    ("Subject: a lamp\n" + GOOD, "looks like an email"), (GOOD + "\n\nBest regards,\nRobin", "ends like an email"), (GOOD + "\nRobin Sample", "ends like an email"),
    (GOOD + " Thank you!", "ends like an email"), (GOOD.replace("is made by hand in small batches", "is nice"), "Use one saved fact"),
    (GOOD.replace("A film may", "It costs 500 dollars. A film may"), "price"), (GOOD.replace("A film may", "You get a discount. A film may"), ""),
    (GOOD.replace("A film may", "We have a gift for you. A film may"), "gift"), (GOOD.replace("A film may", "See studio.example.com. A film may"), "link"),
    (GOOD.replace("A film may", "Do you like films? A film may"), "Ask only one question"), (GOOD.replace(ASK, "I hope you like it."), "Ask one short question"),
    (GOOD.replace(ASK, "Do you like films?"), "your own next step or for a short call"), (GOOD.replace(ASK, "Can we do a call on Tuesday at 10:00?"), "Do not name a day or a time"),
    (GOOD.replace("A film may", "word " * 60 + ". A film may"), "Use 80 or fewer"),
])  # fmt: skip
def test_what_breaks_a_rule_is_a_hard_stop(me, body, why):
    found = hard("instagram", body, me)
    assert found and any(why in x for x in found), found


def test_a_linkedin_note_has_at_most_300_letters(me):
    long = GOOD.replace("A film may", "We like quiet films with warm light and slow hands, and people like to look at them for a long time. A film may")
    assert any("300 or fewer" in x for x in hard("linkedin", long, me)) and not any("300" in x for x in hard("instagram", long, me))


# A different angle


def test_nearly_the_same_message_to_two_brands_is_refused_and_the_next_fact_is_taken(conn, me, ig):
    messages.write(conn, ig, "instagram")
    other = shop(conn, "Paper Lamps", "The paper lamp is made by hand in small batches.", "Old river maps give each shade its lines.")
    assert "Old river maps" in get(conn, messages.write(conn, other, "instagram"))["body"]
    third = shop(conn, "Tin Lamps", "The tin lamp is made by hand in small batches.")
    with pytest.raises(ValueError, match="found no good message") as said:
        messages.write(conn, third, "instagram")
    assert "Clay" not in str(said.value)
    n = put(conn, third, GOOD.replace("clay", "tin").replace("Mira", "Kim"), to="tinlamps")
    assert messages.problem(conn, get(conn, n)) == messages.LIKE_ANOTHER


def test_it_may_not_repeat_the_email_of_the_same_brand(conn, me, ig, draft):
    n = put(conn, ig, f"It is made by hand in small batches. A photo may not show how the light moves. {ASK}")
    assert messages.problem(conn, get(conn, n)) == messages.LIKE_THE_EMAIL
    conn.execute("DELETE FROM messages")
    with pytest.raises(ValueError, match="repeats the email"):
        messages.write(conn, ig, "instagram")
    fact(conn, ig, "Two sisters run the shop near the old harbour.")
    assert "Two sisters" in get(conn, messages.write(conn, ig, "instagram"))["body"]


def test_the_greeting_of_the_email_is_no_repeat(conn, me, ig):
    """The plain email and the plain message both begin with "Hi Mira, I read this about"."""
    writer.write_first(conn, ig)
    fact(conn, ig, "Two sisters run the shop near the old harbour.")
    assert "Two sisters" in get(conn, messages.write(conn, ig, "instagram"))["body"]


# With an AI


def test_a_good_ai_draft_is_kept_and_a_bad_one_is_repaired(conn, me, ig):
    ready()
    http, seen = fake(message=[SAID | {"body": GOOD.replace("A film may", "It costs 500 dollars. A film may")}, SAID])
    m = get(conn, messages.write(conn, ig, "instagram", http=http))
    assert m["body"] == GOOD and m["made_by"] not in ("", "simple text") and [x[0] for x in seen][:2] == ["message"] * 2 and len(seen) == 3 and "price" in seen[1][1]
    assert me.voice in seen[0][1] and me.offer in seen[0][1] and FACT in seen[0][1] and ASK in seen[0][1] and "mira@" not in seen[0][1]


def test_a_made_up_name_in_a_message_is_repaired_too(conn, me, ig):
    ready()
    http, seen = fake(message=[SAID | {"body": GOOD.replace("A film may", "Like for Velmora, a film may")}, SAID])
    assert get(conn, messages.write(conn, ig, "instagram", http=http))["body"] == GOOD and "in no fact: Velmora" in seen[1][1]


def test_after_two_repairs_or_with_orders_the_plain_text_takes_over(conn, me, ig):
    ready()
    http, seen = fake(message=SAID | {"body": "Dear Mira, hello."})
    assert get(conn, messages.write(conn, ig, "instagram", http=http))["made_by"] == "simple text" and len(seen) == 4  # the last one reads the finished message
    http, _ = fake(message=SAID | {"channel": "linkedin", "injection_suspected": True})
    m = get(conn, messages.write(conn, ig, "linkedin", http=http))
    assert m["made_by"] == "simple text" and "orders" in m["why"]


def test_a_brand_that_is_stopped_while_the_ai_writes_gets_nothing(conn, me, ig):
    ready()

    def said():
        with db.connect() as c:
            scout.decide(c, ig, "stopped")
        return SAID

    with pytest.raises(ValueError, match="do-not-contact list or was stopped"):
        messages.write(conn, ig, "instagram", http=fake(message=said)[0])
    assert not conn.execute("SELECT 1 FROM messages").fetchone()


# What is missing, and what stops it


def test_it_says_what_is_missing(conn, me, brand, page):  # noqa: F811
    b = scout._brand(conn, brand)
    assert messages.waits(conn, b, "instagram", me) == [messages.MISSING["instagram"], "Add one fact about the brand."]
    assert messages.waits(conn, b, "linkedin", me)[0] == messages.MISSING["linkedin"]
    text = page.get(f"/brands/{brand}").text
    assert "Waiting: Add the Instagram name of this brand." in text and "Waiting: Add the LinkedIn profile name of the person." in text
    conn.execute("UPDATE brands SET status='new'")
    assert "Mark it as a good fit." in messages.waits(conn, scout._brand(conn, brand), "instagram", me)
    with pytest.raises(ValueError, match="good fit"):
        messages.write(conn, brand, "instagram")


STOPS = {
    "listed": lambda c, b: exclusions.add(instagram="claymoon", reason="They said no."),
    "person listed": lambda c, b: exclusions.add(person="Mira Sample", reason="She said no."),
    "stopped": lambda c, b: c.execute("UPDATE brands SET status='stopped' WHERE id=?", (b,)),
    "no fit": lambda c, b: c.execute("UPDATE brands SET status='no' WHERE id=?", (b,)),
    "reply": lambda c, b: c.execute("INSERT INTO replies(brand_id,text,created_at) VALUES (?,'No thank you.','2030')", (b,)),
    "agent": lambda c, b: approval.agent_wrote(c, "Claude", "offer"),
    "named": lambda c, b: exclusions.add(brand="Paper Boat Films", reason="Not this name."),
    "broken list": lambda c, b: paths.exclusions().write_bytes(b"\xff\xfe\x00broken"),
}


@pytest.mark.parametrize("name", STOPS)
def test_each_of_these_stops_the_draft_the_yes_and_the_copy(conn, me, ig, name, page):  # noqa: F811
    body = GOOD.replace("I am Robin,", "I am Robin from Paper Boat Films,")
    waiting, agreed = put(conn, ig, body), put(conn, ig, body, channel="linkedin", to="Mira Sample")
    yes(conn, agreed)
    assert messages.may_copy(conn, get(conn, agreed)) and f'data-copy="message-body-{agreed}"' in page.get(f"/brands/{ig}").text
    STOPS[name](conn, ig)
    with pytest.raises(Refused):
        messages.approve(conn, waiting, messages.mark(get(conn, waiting)))
    assert not messages.may_copy(conn, get(conn, agreed)) and "data-copy" not in page.get(f"/brands/{ig}").text
    assert 'data-copy="message-body-' not in page.get("/writer?show=messages").text
    conn.execute("DELETE FROM messages WHERE status<>'sent'")
    if name == "named":  # the Writer may start, but it leaves the name out
        assert "Paper Boat Films" not in get(conn, messages.write(conn, ig, "instagram"))["body"]
        return
    with pytest.raises(ValueError):
        messages.write(conn, ig, "instagram")


def test_the_hooks_block_every_waiting_message(conn, me, ig):
    def both():
        a, b = put(conn, ig), put(conn, ig, channel="linkedin", to="Mira Sample")
        yes(conn, b)
        return a, b

    a, b = both()
    auditor.add_reply(conn, ig, "Thank you, tell me more.")
    assert {get(conn, x)["status"] for x in (a, b)} == {"blocked"} and get(conn, a)["approved_mark"] is None and get(conn, a)["why"] == "This brand wrote back."
    assert get(conn, b)["approved_mark"] and not messages.may_copy(conn, get(conn, b))  # you may have sent this one already
    conn.execute("DELETE FROM replies")
    a, b = both()
    exclusions.add(instagram="claymoon", reason="They said no.")
    assert exclusions.sync(conn) >= 2 and {get(conn, x)["status"] for x in (a, b)} == {"blocked"}
    paths.exclusions().write_text(",".join(exclusions.HEADER) + "\n")
    conn.execute("UPDATE brands SET status='good'")
    a, b = both()
    scout.decide(conn, ig, "stopped")
    assert {get(conn, x)["status"] for x in (a, b)} == {"blocked"}


def test_a_linkedin_name_on_the_list_is_found(conn, me, ig):
    messages.save_names(conn, ig, "claymoon", "Kim Otherperson")
    n = put(conn, ig, channel="linkedin", to="Kim Otherperson")
    exclusions.add(person="Kim Otherperson", reason="No.")
    exclusions.sync(conn)
    assert get(conn, n)["status"] == "blocked"
    with pytest.raises(ValueError, match="do-not-contact list"):
        messages.save_names(conn, shop(conn, "New Shop"), "", "Kim Otherperson")


# The yes, the copy and the word of the owner


def test_a_changed_text_needs_a_new_yes(conn, me, ig):
    n = messages.write(conn, ig, "instagram")
    old = messages.mark(get(conn, n))
    messages.edit(conn, n, GOOD)
    with pytest.raises(Refused, match="changed since you opened"):
        messages.approve(conn, n, old)
    seen = messages.mark(yes(conn, n))
    messages.edit(conn, n, GOOD.replace("saw", "read"))
    assert get(conn, n)["status"] == "ready" and get(conn, n)["approved_mark"] is None
    with pytest.raises(Refused):
        messages.sent(conn, n, seen)
    yes(conn, n)
    messages.save_names(conn, ig, "@claymoonshop", "Mira Sample")  # another account needs a new yes too
    assert (get(conn, n)["status"], get(conn, n)["to_name"]) == ("ready", "claymoonshop")


def test_the_mark_holds_every_part():
    m = {"id": 1, "brand_id": 1, "channel": "instagram", "to_name": "a", "body": "b"}
    assert len({messages.mark(m | x) for x in ({}, {"id": 2}, {"brand_id": 2}, {"channel": "linkedin"}, {"to_name": "c"}, {"body": "c"})}) == 6


def test_no_second_message_unless_the_owner_starts_it(conn, me, ig):
    n = messages.write(conn, ig, "instagram")
    with pytest.raises(ValueError, match="there already"):
        messages.write(conn, ig, "instagram", again=True)
    with pytest.raises(Refused, match="with your yes"):
        messages.sent(conn, n, messages.mark(get(conn, n)))
    messages.sent(conn, n, messages.mark(yes(conn, n)))
    assert get(conn, n)["sent_at"]
    with pytest.raises(ValueError, match="Only you can start a second one"):
        messages.write(conn, ig, "instagram")
    assert messages.write(conn, ig, "linkedin")  # the other channel is its own
    with pytest.raises(ValueError, match="nearly the same"):
        messages.write(conn, ig, "instagram", again=True)
    fact(conn, ig, "Two sisters run the shop near the old harbour.")
    assert "Two sisters" in get(conn, messages.write(conn, ig, "instagram", again=True))["body"]


def test_a_no_can_come_back_but_not_next_to_another_one(conn, me, ig):
    a = put(conn, ig)
    messages.move(conn, a, "rejected")
    b = put(conn, ig)
    with pytest.raises(Refused, match="another message"):
        messages.move(conn, a, "ready")
    messages.move(conn, b, "rejected")
    messages.move(conn, a, "ready")
    with pytest.raises(Refused):
        messages.move(conn, a, "sent")


@pytest.mark.parametrize("sql, why", [
    ("INSERT INTO messages(brand_id,channel,body,status,approved_mark,approved_at,created_at) VALUES (1,'instagram','x','approved','m','t','t')", "never starts with a yes"),
    ("UPDATE messages SET status='sent' WHERE id=1", "Only a text with a yes"), ("UPDATE messages SET body='x' WHERE id=2", "locked"),
    ("UPDATE messages SET to_name='x' WHERE id=2", "locked"), ("UPDATE messages SET status='ready' WHERE id=3", "already sent"),
    ("UPDATE messages SET status='approved', approved_mark='m', approved_at='t' WHERE id=4", "waits for a yes"), ("UPDATE messages SET body='x' WHERE id=3", "locked"),
    ("UPDATE messages SET status='approved' WHERE id=1", "CHECK"), ("INSERT INTO messages(brand_id,channel,body,created_at) VALUES (1,'email','x','t')", "CHECK"),
])  # fmt: skip
def test_the_database_holds_the_line_too(conn, me, brand, sql, why):
    for n in range(4):
        put(conn, brand, f"text {n}")
    conn.execute("UPDATE messages SET status='approved', approved_mark='m', approved_at='t' WHERE id IN (2,3)")
    conn.execute("UPDATE messages SET status='sent', sent_at='t' WHERE id=3")
    conn.execute("UPDATE messages SET status='rejected' WHERE id=4")
    with pytest.raises(sqlite3.IntegrityError, match=why):
        conn.execute(sql)


# Never opened, never sent


def test_the_app_never_opens_or_sends_a_message(conn, me, ig, page):  # noqa: F811
    n = messages.write(conn, ig, "instagram")
    yes(conn, n)
    root = Path(messages.__file__).parent
    assert "messages" not in re.sub(r"messages=|\"messages\"", "", (root / "sender.py").read_text()) and "messages" not in dir(sender)
    for path in (f"/brands/{ig}", "/writer?show=messages"):
        text = page.get(path).text
        assert "The app never opens Instagram or LinkedIn and never sends a message." in text and "I sent it myself" in text and "@claymoon" in text
        assert not re.search(r"(?:href|action|src)=\"[^\"]*(?:instagram|linkedin)", text, re.I)
    assert get(conn, n)["status"] == "approved"


def test_the_way_through_the_pages(conn, me, ig, page):  # noqa: F811
    here = f"/brands/{ig}"
    page.press(f"/do/brands/{ig}/message", referer=here, channel="instagram")
    page.rest()
    m = db.one(conn, "SELECT * FROM messages")
    text = page.get("/writer?show=messages").text
    assert "Instagram and LinkedIn <span>1</span>" in text and "Yes, this exact text" in text and 'data-copy="message-body' not in text and "Instagram and LinkedIn <span>1</span>" in page.get("/writer").text
    assert "Read 1 message and say yes or no" in page.get("/").text
    wrong = page.press(f"/do/messages/{m['id']}/yes", referer=here, mark="old").text
    assert "changed since you opened the page" in wrong and get(conn, m["id"])["status"] == "ready"
    text = page.press(f"/do/messages/{m['id']}/yes", referer=here, mark=messages.mark(m)).text
    assert f'data-copy="message-body-{m["id"]}">Copy' in text and "Copy 1 message and send by hand" in page.get("/").text
    page.press(f"/do/messages/{m['id']}/move", referer=here, to="ready")
    page.press(f"/do/messages/{m['id']}/edit", referer=here, body=GOOD)
    page.press(f"/do/messages/{m['id']}/yes", referer=here, mark=messages.mark(get(conn, m["id"])))
    text = page.press(f"/do/messages/{m['id']}/sent", referer=here, mark=messages.mark(get(conn, m["id"]))).text
    assert get(conn, m["id"])["status"] == "sent" and "Write another message" in text and "Sent by you" in text
    assert "Only you can start a second one" in page.press(f"/do/brands/{ig}/message", referer=here, channel="instagram").text
    assert "Pick Instagram or LinkedIn" in page.press(f"/do/brands/{ig}/message", referer=here, channel="email").text


def test_names_are_saved_on_the_page(conn, me, brand, page):  # noqa: F811
    here = f"/brands/{brand}"
    text = page.press(f"/do/brands/{brand}/names", referer=here, instagram="https://www.instagram.com/claymoon/", linkedin="https://www.linkedin.com/in/mira-sample-1/").text
    b = scout._brand(conn, brand)
    assert (b["instagram"], messages.to(conn, b, "linkedin")) == ("claymoon", "mira-sample-1") and "linkedin.com/in" not in text
    assert "Write the LinkedIn name as it stands on the profile" in page.press(f"/do/brands/{brand}/names", referer=here, linkedin="mira@x.example.com").text
    assert messages.to(conn, b, "linkedin") == "mira-sample-1"


# The second line


def test_the_book_line(conn, me, ig, page):  # noqa: F811
    b = scout._brand(conn, ig)
    assert messages.book_line(conn, b, me) == {"text": "", "stop": "Waiting: add your booking link in Meet options."}
    assert "Waiting: add your booking link in Meet options." in page.get(f"/brands/{ig}").text
    me = profile.save(replace(me, meet=replace(me.meet, booking_link="https://cal.example.com/robin")))
    auditor.add_reply(conn, ig, "Yes, a call is fine.")  # after a reply it is still there, because now they want it
    assert "https://cal.example.com/robin" in messages.book_line(conn, b, me)["text"] and 'data-copy="book-line"' in page.get(f"/brands/{ig}").text
    paths.exclusions().write_bytes(b"\xff\xfe\x00broken")
    assert messages.book_line(conn, b, me)["text"] == "" and 'data-copy="book-line"' not in page.get(f"/brands/{ig}").text


# Deleting a person


def test_the_words_after_forget_name_all_that_is_gone(page, ig):  # noqa: F811
    text = page.press(f"/do/brands/{ig}/forget", referer=f"/brands/{ig}").text
    assert "LinkedIn name of this person are deleted" in text and "emails and messages that did not leave" in text and "at most the day stays" in text


def test_writer_says_where_the_message_is(page, conn, me, ig):  # noqa: F811
    messages.write(conn, ig, "instagram")
    text = page.get("/writer").text
    assert "No email waits." in text and '1 message stands under <a href="/writer?show=messages">Instagram and LinkedIn</a>.' in text and "Nothing here." not in text


def test_forget_person_keeps_only_what_stops_a_second_message(conn, me, ig):
    n = messages.write(conn, ig, "instagram")
    messages.sent(conn, n, messages.mark(yes(conn, n)))
    messages.write(conn, ig, "linkedin")
    scout.forget_person(conn, ig)
    rows = db.rows(conn, "SELECT * FROM messages")
    assert [(m["id"], m["status"], m["to_name"], m["body"], m["fact_ids"]) for m in rows] == [(n, "sent", "", "", "[]")] and rows[0]["sent_at"]
    assert not conn.execute("SELECT 1 FROM linkedin").fetchone() and messages.taken(conn, ig, "instagram") == "sent"


# AI agents


@pytest.fixture
def allowed(home, monkeypatch):
    choice.save(way="claude", keys_too=False)
    monkeypatch.delenv("CLAUDECODE", raising=False)


def test_an_agent_drafts_and_never_says_yes(conn, me, ig, allowed):
    do = lambda command, **given: agent.do(command, given, "Claude")
    assert {"work": "write_message", "id": ig, "about": "Clay & Moon"} in do("work")["work"]
    out = do("brief", work="write_message", id=ig)
    assert out["ok"] and '"channel": "instagram"' in str(out).replace('\\"', '"') and "Mira Sample" not in str(out)
    bad = do("save", work="write_message", id=ig, result=SAID | {"body": GOOD.replace("Hi Mira,", "Dear Mira,")})
    assert not bad["ok"] and bad["repair"] and not conn.execute("SELECT 1 FROM messages").fetchone()
    assert not do("save", work="write_message", id=ig, result={"body": GOOD, "fact_ids": [1], "injection_suspected": False})["ok"]
    done = do("save", work="write_message", id=ig, result=SAID)
    assert done["ok"] and get(conn, done["message"])["status"] == "ready" and "Claude" in get(conn, done["message"])["made_by"]
    shown = do("brand", id=ig)
    assert shown["messages"][0]["channel"] == "instagram" and "Mira Sample" not in str(shown)
    assert any("1 message for Instagram or LinkedIn" in x for x in do("status")["needs_owner"])
    messages.sent(conn, done["message"], messages.mark(yes(conn, done["message"])))
    again = do("save", work="write_message", id=ig, result=SAID)
    assert not again["ok"] and "Only you can start" in again["say"]


@pytest.mark.parametrize("status", ["new", "no", "stopped"])
def test_an_agent_may_write_only_for_a_good_fit(conn, me, ig, allowed, status):
    conn.execute("UPDATE brands SET status=? WHERE id=?", (status, ig))
    assert not [w for w in agent.do("work", {}, "Claude")["work"] if w["work"] == "write_message"]
    for command, more in (("brief", {}), ("save", {"result": SAID})):
        assert not agent.do(command, {"work": "write_message", "id": ig, **more}, "Claude")["ok"]
    assert not conn.execute("SELECT 1 FROM messages").fetchone()


def test_the_prompt_goes_the_way_of_client_work():
    assert lanes.plan()["tasks"]["write_message"] == lanes.plan()["tasks"]["write_email"]
    assert writer.BEST and BODY


# The same person, the same account


@pytest.mark.parametrize("contact", ["Mira", ""])
def test_a_person_on_the_list_by_the_linkedin_name_gets_no_email_either(conn, me, ig, draft, contact):
    conn.execute("UPDATE brands SET contact_name=? WHERE id=?", (contact, ig))
    exclusions.add(person="Mira Sample", reason="She said no.")
    assert exclusions.sync(conn) == 1 and db.scalar(conn, "SELECT status FROM drafts WHERE id=?", draft) == "blocked"
    b = scout._brand(conn, ig)
    assert b["status"] == "stopped" and "Mira" not in b["scout_say"] and approval.problem(conn, draft)
    assert messages.waits(conn, b, "instagram", me) == ["This brand is on your do-not-contact list or was stopped."]
    with pytest.raises(ValueError, match="cannot be a good fit"):
        scout.decide(conn, ig, "good")


def test_an_email_with_a_yes_stops_when_only_the_linkedin_name_is_listed(conn, me, ig, draft):
    conn.execute("UPDATE brands SET contact_name='Mira'")
    approval.approve(conn, draft, approval.mark(db.one(conn, "SELECT * FROM drafts WHERE id=?", draft)))
    exclusions.add(person="Sample, Mira")
    exclusions.sync(conn)
    assert approval.good(conn, draft)


def test_one_instagram_name_stands_on_the_list_only_one_time(conn, me, ig):
    with pytest.raises(ValueError, match="already on your list for Clay & Moon"):
        scout.add_brand(conn, name="Clay and Moon Studio Shop", instagram="@ClayMoon")
    done = scout.import_csv(conn, "brand,instagram\nFern Lane,@fernlane\nFern Two,https://instagram.com/fernlane\n")
    assert done["added"] == 1 and "Instagram name" in done["skipped"][0]["why"]
    other = db.scalar(conn, "SELECT id FROM brands WHERE name='Fern Lane'")
    with pytest.raises(ValueError, match="already on your list for Clay & Moon"):
        messages.save_names(conn, other, "claymoon", "")
    messages.save_names(conn, other, "fernlane", "Mira Sample")  # two people can have one name


@pytest.mark.parametrize("name, why", [("stopped", "do-not-contact list"), ("reply", "wrote back"), ("sent", "got a message"), ("maybe", "may have got one"), ("nothing", "")])
def test_an_older_list_with_one_account_two_times_gives_no_second_message(conn, me, ig, name, why):
    n = put(conn, ig)
    if name in ("sent", "maybe"):
        seen = messages.mark(yes(conn, n))
        messages.sent(conn, n, seen) if name == "sent" else messages.stop(conn, ig, "Stopped.")
    elif name == "stopped":
        scout.decide(conn, ig, "stopped")
    elif name == "reply":
        auditor.add_reply(conn, ig, "Tell me more.")
    twin = shop(conn, "CM Workshop", "Two sisters run the shop near the old harbour.", instagram="claymoon")
    said = messages.waits(conn, scout._brand(conn, twin), "instagram", me)
    assert why in " ".join(said) and bool(said) == bool(why)
    if name != "stopped":  # that one is on your list with its Instagram name, so nothing at all goes to the twin
        assert messages.waits(conn, scout._brand(conn, twin), "linkedin", me) == [messages.MISSING["linkedin"]]


# No day and no deal, also without the word call


@pytest.mark.parametrize("said", [
    "Friday afternoon suits me.", "We have a deal.", "I accept your offer and I promise you many new customers.", "I am free tomorrow.", "Tuesday at 3 pm suits me.",
    "I am free on Friday at 10:00.",
])  # fmt: skip
def test_a_day_or_a_deal_is_a_hard_stop_in_every_sentence(conn, me, ig, allowed, said):
    body = GOOD.replace("A film may", f"{said} A film may")
    assert any("day" in x for x in hard("instagram", body, me)), said
    assert not agent.do("save", {"work": "write_message", "id": ig, "result": SAID | {"body": body}}, "Claude")["ok"]
    with pytest.raises(Refused):
        yes(conn, put(conn, ig, body))


def test_a_day_that_a_fact_names_can_stay_and_your_own_sentences_too(conn, me, ig):
    facts = ["The shop is open every Sunday.", "The new lamps came out in June."]
    look = lambda body, me=me, name="Mira Sample": messages._hard(messages.check("instagram", body, me, {"name": "Clay & Moon", "contact_name": name}, facts))
    body = GOOD.replace("your clay lamp is made by hand in small batches", "your shop is open every Sunday and that new lamps came out in June")
    assert look(body) == []
    assert look(body.replace("A film may", "Sunday suits me. A film may")) and look(body.replace("A film may", "I am free in June. A film may"))
    assert look(body.replace("Hi Mira", "Hi June"), name="June Sample") == []
    assert look(body.replace("A film may show how that work looks.", "If this is not for you, that is fine.")) == []
    own = replace(me, why_us="We promise a film in two weeks.")
    assert look(body.replace("A film may show how that work looks.", own.why_us), own) == []


# After a no


def test_no_book_line_after_a_stop(conn, me, ig, page):  # noqa: F811
    me = profile.save(replace(me, meet=replace(me.meet, booking_link="https://cal.example.com/robin")))
    b = scout._brand(conn, ig)
    auditor.add_reply(conn, ig, "This is a scam, I will report you to my lawyer.")
    book = messages.book_line(conn, b, me)
    assert book["text"] == "" and "Do not answer" in book["stop"] and "Copy the book line" not in page.get(f"/brands/{ig}").text
    auditor.add_reply(conn, ig, "Sorry, yes, a call is fine.")  # the newest words count
    assert messages.book_line(conn, b, me)["text"]
    scout.forget_person(conn, ig)
    assert messages.book_line(conn, scout._brand(conn, ig), me)["text"] == ""
    auditor.add_reply(conn, ig, "Stop writing to me.")
    auditor.add_reply(conn, ig, "Sorry, yes, a call is fine.")  # after a clear stop only you open it again
    assert messages.book_line(conn, scout._brand(conn, ig), me)["text"] == ""


def test_somebody_who_said_stop_gets_nothing_after_their_data_is_deleted(conn, me, ig, allowed, page):  # noqa: F811
    auditor.add_reply(conn, ig, "Stop. Delete my data and never write again.")
    scout.forget_person(conn, ig)
    b = scout._brand(conn, ig)
    assert messages.waits(conn, b, "instagram", me) == ["This brand is on your do-not-contact list or was stopped."]
    assert not [w for w in agent.do("work", {}, "Claude")["work"] if w["work"] in ("write_message", "write_email")]
    with pytest.raises(ValueError, match="do-not-contact list"):
        messages.write(conn, ig, "instagram")
    conn.execute("UPDATE brands SET contact_name='Kim', contact_email='kim@claymoon.example.com', status='good'")
    with pytest.raises(ValueError, match="do-not-contact list"):
        writer.write_first(conn, ig)
    paths.exclusions().write_text(",".join(exclusions.HEADER) + "\n")  # also after you took them off the list
    with pytest.raises(ValueError, match="wrote back"):
        writer.write_first(conn, ig)
    assert "stop" not in "\n".join(str(tuple(r)) for r in db.rows(conn, "SELECT * FROM note")).casefold()
    text = page.get(f"/brands/{ig}/page").text
    assert "They wrote back once. You deleted their words." in text and "They did not write back yet." not in text


def test_a_message_that_you_sent_before_the_stop_can_still_be_noted(conn, me, ig, page):  # noqa: F811
    here, n = f"/brands/{ig}", put(conn, ig)
    seen = messages.mark(yes(conn, n))
    page.press("/do/reply", referer=here, brand=str(ig), text="Thank you, tell me more.")
    page.rest()  # the app drafts an answer to the reply, and that one has a copy button of its own
    text = page.get(here).text
    assert get(conn, n)["status"] == "blocked" and "I sent it myself" in text and "Copy the message" not in text and messages.taken(conn, ig, "instagram") == "maybe"
    one = page.get(f"{here}/page").text
    assert "You said yes to a message on Instagram" in one and "does not know if you sent it" in one and "Nothing was sent yet." not in one
    with pytest.raises(Refused):
        messages.move(conn, n, "ready")
    with pytest.raises(Refused):
        messages.sent(conn, n, "old")
    page.press(f"/do/messages/{n}/sent", referer=here, mark=seen)
    assert get(conn, n)["status"] == "sent" and get(conn, n)["sent_at"] and messages.taken(conn, ig, "instagram") == "sent"


def test_a_stopped_message_without_a_yes_can_never_be_marked_as_sent(conn, me, ig):
    n = put(conn, ig)
    scout.decide(conn, ig, "stopped")
    with pytest.raises(Refused, match="with your yes"):
        messages.sent(conn, n, messages.mark(get(conn, n)))
    for sql in ("status='sent'", "approved_mark='m'"):
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(f"UPDATE messages SET {sql} WHERE id=?", (n,))
    assert messages.taken(conn, ig, "instagram") == ""


@pytest.mark.parametrize("stopped", [True, False])
def test_forget_person_keeps_the_day_of_a_message_with_a_yes(conn, me, ig, stopped):
    n = put(conn, ig)
    yes(conn, n)
    if stopped:
        messages.stop(conn, ig, "This brand wrote back.")
    with pytest.raises(sqlite3.IntegrityError, match="locked"):
        conn.execute("UPDATE messages SET body='x' WHERE id=?", (n,))
    scout.forget_person(conn, ig)
    m = get(conn, n)
    assert (m["status"], m["to_name"], m["body"], m["approved_mark"]) == ("blocked", "", "", "deleted") and m["approved_at"]
    messages.save_names(conn, ig, "claymoon", "")
    with pytest.raises(ValueError, match="does not know if you sent it"):
        messages.write(conn, ig, "instagram")
    fact(conn, ig, "Two sisters run the shop near the old harbour.")
    assert messages.write(conn, ig, "instagram", again=True)  # your own click


def test_an_older_data_file_gets_the_new_triggers(conn, me, ig):
    for name in ("message_locked_words", "message_sent_after_yes"):
        conn.execute(f"DROP TRIGGER {name}")
    conn.execute("CREATE TRIGGER message_sent_needs_yes BEFORE UPDATE OF status ON messages WHEN new.status='sent' AND old.status NOT IN ('approved','sent')"
                 " BEGIN SELECT RAISE(ABORT, 'Only a text with a yes can be sent.'); END")  # fmt: skip
    conn.execute("CREATE TRIGGER message_locked_text BEFORE UPDATE OF body, to_name, brand_id, channel ON messages WHEN old.status IN ('approved','sent')"
                 " AND NOT (old.status='sent' AND new.body='' AND new.to_name='') BEGIN SELECT RAISE(ABORT, 'This text is locked.'); END")  # fmt: skip
    n = put(conn, ig)
    seen = messages.mark(yes(conn, n))
    messages.stop(conn, ig, "This brand wrote back.")
    db.connect().close()
    messages.sent(conn, n, seen)
    assert get(conn, n)["status"] == "sent"


# Names, and a long list


@pytest.mark.parametrize("name", ["J.R.R. Sample", "A.P.J. Example", "Mira Sample M.B.A.", "S.K. Sample", "\u0645\u06cc\u200c\u0631\u0627", "Mira \U0001f469\u200d\U0001f3a8"])
def test_a_real_linkedin_name_is_taken(conn, me, ig, name):
    messages.save_names(conn, ig, "claymoon", name)
    assert messages.to(conn, scout._brand(conn, ig), "linkedin") == name


@pytest.mark.parametrize("name", ["www.clay.example.com", "clay.example.com", "mira@example.com", "\u200d", "Mira\u202eSample"])
def test_a_website_or_a_hidden_sign_is_no_linkedin_name(conn, me, ig, name):
    with pytest.raises(ValueError, match="as it stands on the profile"):
        messages.save_names(conn, ig, "claymoon", name)


def test_the_messages_page_reads_the_list_the_same_few_times_for_many_brands(conn, me, page, monkeypatch):  # noqa: F811
    real, times = exclusions.read, []
    monkeypatch.setattr(exclusions, "read", lambda: times.append(1) or real())

    def reads():
        times.clear()
        assert page.get("/writer?show=messages").status_code == 200
        return len(times)

    few = reads()
    for n in range(30):
        put(conn, shop(conn, f"Shop {n}", f"The lamp number{n} is made of clay{n}."), f"Hi, clay{n} is nice.")
        shop(conn, f"Other {n}", f"The cup number{n} is made of tin{n}.")
    assert reads() == few and len(messages.can_write(conn)) == 60


def test_the_brands_for_a_message_are_the_ones_that_can_still_get_one(conn, me, ig):
    yes(conn, put(conn, ig))
    assert [b["id"] for b in messages.can_write(conn)] == [ig]  # LinkedIn is still open
    put(conn, ig, channel="linkedin", to="Mira Sample")
    wrote, gone = shop(conn, "Paper Fox"), shop(conn, "Paper Owl")
    for b in (wrote, gone):
        auditor.add_reply(conn, b, "Hello.")
    scout.forget_person(conn, gone)
    shop(conn, "Not Yet", status="new")
    assert messages.can_write(conn) == [] and onepage.make(conn, gone, me)["back"]
