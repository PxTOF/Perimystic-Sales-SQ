"""A no puts a company on your do-not-contact list, you can take it back, and a name that is almost on the list is asked about."""

from __future__ import annotations

import pytest
from test_app import page  # noqa: F401
from test_approval import yes
from test_asks import freemail  # noqa: F401
from test_messages import ig, put  # noqa: F401

from brain import approval, auditor, db, exclusions, finder, messages, near, never, onboard, paths, scout, writer


def shop(conn, name, **more):
    n = scout.add_brand(conn, name=name, **more)
    conn.execute("UPDATE brands SET status='good' WHERE id=?", (n,))
    conn.execute("INSERT INTO facts(brand_id,kind,text,source,created_at) VALUES (?,'product','They make moon lamps from clay.','https://x.example.com','2026-01-05')", (n,))
    return n


def state(conn, n):
    return db.scalar(conn, "SELECT status FROM brands WHERE id=?", n)


# Almost the same name ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("a", "b"), [
    ("Clay & Moon", "Clay and Moon Studio"), ("Clay & Moon", "claymoon.official"), ("The Clay Moon Co", "Claymoon"), ("Harbour Lamps", "Harbor Lamps"), ("Fernlane", "Fernlane Kids"),
    ("Laxmi Pots", "Lakshmi Pots"), ("Paperboat", "Paperbaot Paperboat"),
])  # fmt: skip
def test_names_that_may_be_one_company(a, b):
    assert near.close(a, b) and near.close(b, a)


@pytest.mark.parametrize(("a", "b"), [
    ("Clay & Moon", "Fern Lane"), ("Oak", "Oakwood Toys"), ("Moon", "Moonrise Candles"), ("AB", "AB"), ("Clay Shop 1", "Clay Shop 2"), ("Fern", "Fena"), ("Paper Boat", "Copper Goat"), ("", ""), ("Studio Kilnworks", "Studio Marigold"),
])  # fmt: skip
def test_names_that_are_two_companies(a, b):
    assert not near.close(a, b)


@pytest.mark.parametrize(("a", "b", "same"), [
    ("Mira Sample", "M. Sample", True), ("Mira Sample", "Mira Anne Sample", True), ("Sample Mira", "Mira Sample", True), ("Mira Sample", "Miro Sample", True), ("Mira", "Mira Sample", False),
    ("Mira Sample", "Kim Sample", False), ("Mira Sample", "Mira Other", False),
])  # fmt: skip
def test_two_names_of_one_person(a, b, same):
    assert near.same_person(a, b) is same


@pytest.mark.parametrize(("listed", "theirs"), [
    ({"brand": "Harbour Lamps"}, {"name": "Harbor Lamps"}), ({"domain": "harbourlamps.example.com"}, {"name": "HL", "website": "https://harbourlamp.example.com"}),
    ({"instagram": "harbourlamps"}, {"name": "HL", "instagram": "harbourlamps_official"}),
    ({"email": "kim@harbour.example.com"}, {"name": "HL", "website": "https://harbour.example.com"}),
    ({"person": "Mira Sample"}, {"name": "HL", "contact_name": "M. Sample"}),
])  # fmt: skip
def test_a_close_name_stops_everything_until_you_answer(conn, me, listed, theirs):
    exclusions.add(**listed, reason="A competitor")
    n = shop(conn, contact_email="hello@another.example.com", **theirs)
    b = scout._brand(conn, n)
    assert state(conn, n) == "good" and near.question(conn, b)["why"] == "A competitor"
    assert near.WAITS in scout.standing(conn, b) and messages.waits(conn, b, "instagram", me) == [near.WAITS]
    with pytest.raises(ValueError, match="looks like one on your do-not-contact list"):
        writer.write_first(conn, n)
    assert n not in [b["id"] for b in finder.good(conn, me)[0]] and near.waiting(conn) == {n}


def test_no_yes_while_the_question_is_open(conn, me, brand, draft):
    exclusions.add(brand="Clay Moons", reason="No.")
    with pytest.raises(approval.Refused, match="another company"):
        yes(conn, db.scalar(conn, "SELECT id FROM drafts"))
    near.another(conn, brand, near.question(conn, scout._brand(conn, brand))["candidate"])
    assert approval.problem(conn, draft) == "" and near.waiting(conn) == set()


def test_a_dead_address_is_no_question(conn, me):
    exclusions.add(email="old@harbour.example.com", reason="The email came back")
    assert not near.question(conn, scout._brand(conn, shop(conn, "HL", website="https://harbour.example.com")))


def test_you_answer_on_the_page(page, conn, me):  # noqa: F811
    exclusions.add(brand="Harbour Lamps", reason="A competitor")
    one, two = shop(conn, "Harbor Lamps"), shop(conn, "Harbour Lampe")
    html = page.get(f"/brands/{one}").text
    assert "On your do-not-contact list stands <strong>Harbour Lamps</strong> (A competitor). Is Harbor Lamps the same company?" in html
    key = near.question(conn, scout._brand(conn, one))["candidate"]
    assert "Say if 2 brands are on your do-not-contact list" in page.get("/").text
    assert "Harbor Lamps" in page.get("/scout?show=close").text and "Is it on your list?" in page.get("/scout").text
    page.press(f"/do/brands/{one}/near", referer=f"/brands/{one}", candidate="something else", same="no")
    assert near.question(conn, scout._brand(conn, one)), "an answer to another question does not count"
    page.press(f"/do/brands/{one}/near", referer=f"/brands/{one}", candidate=key, same="no")
    assert state(conn, one) == "good" and "the same company?" not in page.get(f"/brands/{one}").text
    page.press(f"/do/brands/{two}/near", referer=f"/brands/{two}", candidate=key, same="yes")
    assert state(conn, two) == "stopped" and exclusions.hit(dict(scout._brand(conn, two)))


# A no ----------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("words", "why", "person"), [("No, thank you.", "They said no", ""), ("Please stop writing to me.", "They asked you to stop writing", "Mira Sample")])
def test_a_no_puts_all_their_names_on_the_list(conn, brand, draft, words, why, person):
    auditor.add_reply(conn, brand, words)
    (row,) = exclusions.read()
    b = scout._brand(conn, brand)
    assert (row["brand"], row["domain"], row["email"], row["person"]) == ("Clay & Moon", "claymoon.example.com", b["contact_email"], person)
    assert row["reason"].startswith(f"{why}, 2") and b["status"] == "stopped" and db.scalar(conn, "SELECT status FROM drafts WHERE id=?", draft) == "blocked"
    with pytest.raises(ValueError, match="do-not-contact"):
        scout.add_brand(conn, name="Another Name", contact_email=b["contact_email"])
    auditor.add_reply(conn, brand, "No thanks, really.")
    assert len(exclusions.read()) == 1


@pytest.mark.parametrize("text", ["Tell me more.", "I am out of office until Monday.", "How did you get my email?", "Not now, maybe in spring.", "This is a scam."])
def test_other_answers_put_nobody_on_the_list(conn, brand, text):
    auditor.add_reply(conn, brand, text)
    assert exclusions.read() == [] and state(conn, brand) == "good"


def test_a_shared_place_never_stands_on_the_list(conn, me, freemail):  # noqa: F811
    n = shop(conn, "Tilda Shop", contact_email="tilda.shop@freemail.example.net", contact_name="Tilda")
    conn.execute("UPDATE brands SET website='https://www.instagram.com/tildashop'")  # an older version could save this
    scout.decide(conn, n, "stopped")
    (row,) = exclusions.read()
    assert row["domain"] == "" and row["person"] == "" and row["email"] == "tilda.shop@freemail.example.net"


def test_this_was_not_a_no(page, conn, brand, draft):  # noqa: F811
    exclusions.add(brand="Somebody Else", reason="Mine")
    said = page.press("/do/reply", referer="/auditor", brand=str(brand), text="No, thank you.")
    assert state(conn, brand) == "stopped" and "This was not a no" in page.get("/auditor").text and said is not None
    page.press(f"/do/brands/{brand}/take-back", referer="/auditor")
    assert [r["brand"] for r in exclusions.read()] == ["Somebody Else"] and state(conn, brand) == "good"
    assert db.scalar(conn, "SELECT status FROM drafts WHERE id=?", draft) == "blocked", "a stopped email stays stopped"
    assert "This was not a no" not in page.get("/auditor").text


@pytest.mark.parametrize("text", ["Stop writing to me.", "Please delete my data."])
def test_a_request_to_stop_cannot_be_taken_back(page, conn, brand, text):  # noqa: F811
    auditor.add_reply(conn, brand, "No, thank you.")
    auditor.add_reply(conn, brand, text)
    assert "This was not a no" not in page.get("/auditor").text and "not a no" not in page.get(f"/brands/{brand}").text
    page.press(f"/do/brands/{brand}/take-back", referer="/auditor")
    assert len(exclusions.read()) == 1 and state(conn, brand) == "stopped"


def test_a_brand_that_was_new_goes_back_to_new_and_no_other_line_leaves(conn, brand):
    conn.execute("UPDATE brands SET status='new'")
    exclusions.add(domain="claymoon.example.com", reason="Mine")
    scout.decide(conn, brand, "stopped")
    with pytest.raises(ValueError, match="Another line"):
        never.take_back(conn, brand)
    assert [r["reason"] for r in exclusions.read()] == ["Mine"] and state(conn, brand) == "stopped"


def test_trouble_with_the_list_never_loses_the_reply(conn, brand):
    paths.exclusions().write_text("nonsense\n")
    n = auditor.add_reply(conn, brand, "Stop writing to me.")
    assert db.scalar(conn, "SELECT text FROM replies WHERE id=?", n) and state(conn, brand) == "stopped"
    assert "could not go on your do-not-contact list" in db.scalar(conn, "SELECT say FROM steps ORDER BY id DESC LIMIT 1")
    assert paths.exclusions().read_text() == "nonsense\n"


def test_a_message_waits_no_more_after_the_button(conn, me, ig):  # noqa: F811
    n = put(conn, ig)
    scout.decide(conn, ig, "stopped")
    assert db.scalar(conn, "SELECT status FROM messages WHERE id=?", n) == "blocked" and onboard._same(exclusions.read()[0])[1] == "claymoon"
    never.take_back(conn, ig)
    assert state(conn, ig) == "good" and exclusions.read() == []
