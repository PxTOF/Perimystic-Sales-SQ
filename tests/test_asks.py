"""Questions that only the owner answers, and what Scout reads on more pages: a website that moved or closed, a name of the do-not-contact list, two brands
that may be one, the Instagram name, addresses, rests of a website and the page budget."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import httpx
import pytest
from test_app import Page, alone  # noqa: F401

from brain import agent, approval, asks, clock, db, exclusions, finder, messages, scout, web, writer

PLACES = lambda host: ["93.184.215.14"]
LONG = "<p>We make clay lamps by hand in a small workshop by the river, and every lamp dries for twelve days before it goes into the oven.</p>"


def site(pages, asked=None, robots=None):
    """A pretend internet: {host and path: text, or a response}."""

    def take(request):
        at = f"{request.url.host}{request.url.path}".rstrip("/")
        if request.url.path == "/robots.txt":
            return robots or httpx.Response(404)
        if asked is not None:
            asked.append(at)
        got = pages.get(at)
        if callable(got):
            got = got()
        if isinstance(got, httpx.Response):
            return got
        return httpx.Response(200 if got is not None else 404, text=got or "", headers={"content-type": "text/html"})

    return httpx.MockTransport(take)


@pytest.fixture
def now(monkeypatch):
    at = [datetime(2030, 1, 7, 11, 0).astimezone()]
    monkeypatch.setattr(clock, "now", lambda: at[0])
    web._last.clear()
    return at


@pytest.fixture
def shop(conn, me, now):
    n = scout.add_brand(conn, name="Clay & Moon", website="https://claymoon.example.com")
    conn.execute("UPDATE brands SET status='good'")
    return n


@pytest.fixture
def freemail(monkeypatch):
    """A pretend place where everybody can get a mailbox, like Gmail."""
    monkeypatch.setattr(exclusions, "FREE_MAIL", exclusions.FREE_MAIL | {"freemail.example.net"})
    monkeypatch.setattr(exclusions, "SHARED_SITES", exclusions.SHARED_SITES | {"freemail.example.net"})


def look(conn, n, pages, **more):
    return scout.look(conn, n, http=site(pages, **more), resolver=PLACES)


def row(conn, n):
    return db.one(conn, "SELECT * FROM brands WHERE id=?", n)


def facts(conn, n, kind=None):
    return [r["text"] for r in db.rows(conn, "SELECT kind, text FROM facts WHERE brand_id=? AND active=1 ORDER BY id", n) if kind in (None, r["kind"])]


def question(conn, n):
    [q] = asks.open_for(conn, n)
    return q


def held(conn, n):
    """Nothing may be written, by no way."""
    conn.execute("UPDATE brands SET contact_email='mira@claymoon.example.com' WHERE id=?", (n,))
    scout.add_fact(conn, n, "The clay lamp is made by hand in small batches.")
    assert asks.WAITS in scout.standing(conn, row(conn, n)) and messages._stops(conn, row(conn, n), finder.profile.load()) == asks.WAITS
    with pytest.raises(ValueError, match="Scout has a question"):
        writer.write_first(conn, n)
    d = conn.execute("INSERT INTO drafts(brand_id,kind,to_email,subject,body,created_at) VALUES (?,'first','mira@claymoon.example.com','A question','Hi',?)", (n, clock.iso())).lastrowid
    assert approval.problem(conn, d) == asks.WAITS
    conn.execute("DELETE FROM drafts")
    return True


# A website that moved ----------------------------------------------------------------------------------------------------

MOVED = {"claymoon.example.com": httpx.Response(301, headers={"location": "https://otherhouse.example.org/"}), "otherhouse.example.org": LONG}


def test_a_website_of_another_house_is_asked_about_and_nothing_is_saved(conn, shop):
    say = look(conn, shop, MOVED)["say"]
    q = question(conn, shop)
    assert "otherhouse.example.org" in say and "otherhouse.example.org. Is that the same company?" in q["say"] and not facts(conn, shop) and held(conn, shop)
    said = asks.answer(conn, shop, q["id"], True)
    b = row(conn, shop)
    assert "otherhouse.example.org" in said and (b["domain"], b["website"], b["scouted_at"]) == ("otherhouse.example.org", "https://otherhouse.example.org/", None)
    assert not asks.open_for(conn, shop) and [x["id"] for x in finder.unread(conn)] == [shop]


def test_no_means_nobody_writes_to_it(conn, shop):
    look(conn, shop, MOVED)
    asks.answer(conn, shop, question(conn, shop)["id"], False)
    assert row(conn, shop)["status"] == "no" and row(conn, shop)["domain"] == "claymoon.example.com"


@pytest.mark.parametrize("to", ["www.claymoon.example.com", "shop.claymoon.example.com"])
def test_the_same_house_is_not_asked_about(conn, shop, to):
    look(conn, shop, {"claymoon.example.com": httpx.Response(301, headers={"location": f"https://{to}/"}), to: LONG})
    assert not asks.open_for(conn, shop)


def test_a_moved_website_of_the_do_not_contact_list_is_refused(conn, shop):
    look(conn, shop, MOVED)
    exclusions.add(domain="otherhouse.example.org")
    with pytest.raises(ValueError, match="do-not-contact"):
        asks.answer(conn, shop, question(conn, shop)["id"], True)
    assert row(conn, shop)["domain"] == "claymoon.example.com" and asks.open_for(conn, shop), "the question stays when nothing was saved"


# A shop that is closed ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("home", [
    "<p>Dear friends, we have closed our doors for good. Thank you for ten years.</p>", "<title>Sale</title><p>This domain is for sale. Buy this domain today.</p>",
    "<p>Opening soon. Enter store using password</p>", "<p>Clay and Moon has ceased trading.</p>",
])  # fmt: skip
def test_a_dead_shop_is_asked_about_and_gets_no_text(conn, shop, home):
    done = look(conn, shop, {"claymoon.example.com": home})
    q = question(conn, shop)
    assert not done["facts"] and "Is Clay & Moon still open?" in q["say"] and held(conn, shop)
    asks.answer(conn, shop, q["id"], True)  # you know better
    look(conn, shop, {"claymoon.example.com": home + LONG})
    assert not asks.open_for(conn, shop)


def test_a_dead_shop_that_opens_again_is_not_asked_about_any_more(conn, shop):
    look(conn, shop, {"claymoon.example.com": "<p>This domain is for sale.</p>"})
    look(conn, shop, {"claymoon.example.com": LONG})
    assert not asks.open_for(conn, shop)


def test_a_living_shop_can_be_closed_on_monday(conn, shop):
    look(conn, shop, {"claymoon.example.com": f"{LONG}<p>We are closed on Monday. The workshop is closed in August.</p>"})
    assert not asks.open_for(conn, shop)


# Names of the do-not-contact list ----------------------------------------------------------------------------------------


def test_a_listed_name_on_the_website_is_a_question_with_its_sentence(conn, shop):
    exclusions.add(brand="Paper Fox Studio")
    look(conn, shop, {"claymoon.example.com": f"{LONG}<p>We belong to the Paper Fox Studio family.</p>"})
    q = question(conn, shop)
    assert "We belong to the Paper Fox Studio family." in q["say"] and held(conn, shop)
    asks.answer(conn, shop, q["id"], True)
    assert row(conn, shop)["status"] == "stopped" and exclusions.hit({"name": "Clay & Moon"})


def test_the_other_answer_is_remembered(conn, shop):
    exclusions.add(brand="Paper Fox Studio")
    pages = {"claymoon.example.com": f"{LONG}<p>Our neighbour is Paper Fox Studio.</p>"}
    look(conn, shop, pages)
    asks.answer(conn, shop, question(conn, shop)["id"], False)
    look(conn, shop, pages)
    assert not asks.open_for(conn, shop) and row(conn, shop)["status"] == "good"


@pytest.mark.parametrize("words", ["Our lamps glow like paper fox studio nights.", "We like Tide."])
def test_plain_words_and_one_word_names_are_no_question(conn, shop, words):
    exclusions.add(brand="Paper Fox Studio")
    exclusions.add(brand="Tide")
    look(conn, shop, {"claymoon.example.com": f"{LONG}<p>{words}</p>"})
    assert not asks.open_for(conn, shop)


# Two that may be one -------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("name, same", [("Clay Moon Studio", True), ("The Clay Moon Company", True), ("Clay & Noon", False), ("Clay & Moon 2", False)])
def test_two_brands_that_may_be_one_are_asked_about(conn, shop, name, same):
    n = scout.add_brand(conn, name=name)
    assert [("same company" in q["say"], "Clay & Moon" in q["say"]) for q in asks.open_for(conn, n)] == ([(True, True)] if same else [])
    assert not asks.open_for(conn, shop), "the older one goes on"
    if same:
        assert held(conn, n)
        asks.answer(conn, n, question(conn, n)["id"], True)
        assert row(conn, n)["status"] == "no" and row(conn, shop)["status"] == "good"


def test_one_mailbox_stands_on_the_list_one_time(conn, shop):
    """Only at Gmail do dots not count, so it is named here. Gmail gives nobody a name with less than 6 letters."""
    conn.execute("UPDATE brands SET contact_email='m.oon@gmail.com'")
    with pytest.raises(ValueError, match="already on your list for Clay & Moon"):
        scout.add_brand(conn, name="Paper Fox", contact_email="moon@gmail.com")
    other, page = scout.add_brand(conn, name="Paper Fox", website="https://paperfox.example.com"), Page()
    page.press(f"/do/brands/{other}/contact", contact_email="m.oon@gmail.com")
    assert row(conn, other)["contact_email"] == ""
    conn.execute("UPDATE brands SET contact_email='hello@paperfox.example.com' WHERE id=?", (shop,))
    look(conn, other, {"paperfox.example.com": f"{LONG}<a href='mailto:hello@paperfox.example.com'>hello@paperfox.example.com</a>"})
    assert row(conn, other)["contact_email"] == "", "Scout does not use it either"


# The Instagram name --------------------------------------------------------------------------------------------------------


def test_the_one_clear_instagram_name_is_saved_with_its_page(conn, shop):
    links = "<a href='https://www.instagram.com/clayandmoon/'>I</a><a href='https://instagram.com/p/abc/'>P</a><a href='https://instagram.com/webagency'>By</a>"
    asked = []
    say = look(conn, shop, {"claymoon.example.com": LONG + links.replace("clayandmoon", "claymoon.shop")}, asked=asked)["say"]
    b = row(conn, shop)
    assert (b["instagram"], b["instagram_source"]) == ("claymoon.shop", "https://claymoon.example.com") and "@claymoon.shop" in say
    assert not any("instagram" in x for x in asked), "Instagram is never opened"


def test_an_unclear_instagram_name_is_asked_about_and_blocks_nothing(conn, shop):
    pages = {"claymoon.example.com": f"{LONG}<a href='https://instagram.com/riverhands'>Follow us</a>"}
    look(conn, shop, pages)
    q = question(conn, shop)
    assert "@riverhands" in q["say"] and not asks.waits(conn, shop) and row(conn, shop)["instagram"] == ""
    asks.answer(conn, shop, q["id"], False)
    look(conn, shop, pages)
    assert not asks.open_for(conn, shop)
    conn.execute("DELETE FROM asks")
    look(conn, shop, pages)
    asks.answer(conn, shop, question(conn, shop)["id"], True)
    assert row(conn, shop)["instagram"] == "riverhands"


def test_your_own_instagram_name_stays(conn, shop):
    messages.save_names(conn, shop, "@myown", "")
    look(conn, shop, {"claymoon.example.com": f"{LONG}<a href='https://instagram.com/claymoon'>I</a>"})
    assert row(conn, shop)["instagram"] == "myown" and not asks.open_for(conn, shop)


# Addresses and pages ---------------------------------------------------------------------------------------------------------


def test_a_free_mail_address_with_the_name_of_the_shop_is_theirs(conn, shop, freemail):
    look(conn, shop, {"claymoon.example.com": f"{LONG}<p>Write to claymoon.lamps@freemail.example.net</p>"})
    assert row(conn, shop)["contact_email"] == "claymoon.lamps@freemail.example.net"


def test_another_free_mail_address_is_only_shown(conn, shop, freemail):
    look(conn, shop, {"claymoon.example.com": f"{LONG}<p>Write to river.hands@freemail.example.net or to web@agency.example.org</p>"})
    assert row(conn, shop)["contact_email"] == "" and facts(conn, shop, "email") == ["river.hands@freemail.example.net"]


def test_more_pages_are_read_also_one_that_only_another_page_links_to(conn, shop):
    links = "".join(f"<a href='/{p}'>{p}</a>" for p in ("about", "contact", "reviews", "team", "careers", "journal", "stockists"))
    asked = []
    look(conn, shop, {"claymoon.example.com": LONG + links, "claymoon.example.com/contact": f"{LONG}<a href='/privacy-policy'>Privacy policy</a>",
                      "claymoon.example.com/privacy-policy": "<p>Clay Moon GmbH. Mail office@claymoon.example.com. We were founded in 1901.</p>",
                      **{f"claymoon.example.com/{p}": LONG for p in ("about", "reviews", "team", "careers", "journal", "stockists")}}, asked=asked)  # fmt: skip
    assert {x.partition("/")[2] for x in asked} == {"", "about", "contact", "reviews", "team", "careers", "journal", "stockists", "privacy-policy"}
    assert row(conn, shop)["contact_email"] == "office@claymoon.example.com" and not [f for f in facts(conn, shop) if "1901" in f], "a privacy page gives no fact"


def test_the_pages_of_one_website_have_an_end(conn, shop):
    asked = []
    links = "".join(f"<a href='/{p}'>{p}</a>" for p in ("about", "best-sellers", "products", "contact", "reviews", "team", "careers", "creators", "news", "press", "stores",
                                                        "privacy", "about/x", "products/y"))  # fmt: skip
    look(conn, shop, {"claymoon.example.com": LONG + links}, asked=asked)
    assert len(asked) == scout.MOST_PAGES + 1


# A website that wants a rest ---------------------------------------------------------------------------------------------------


def test_a_website_that_says_wait_is_left_alone_so_long(conn, shop, now):
    asked, busy = [], httpx.Response(429, headers={"retry-after": str(3 * 86_400)})
    with pytest.raises(web.WebError):
        look(conn, shop, {"claymoon.example.com": busy}, asked=asked)
    now[0] += timedelta(days=2, hours=20)
    assert finder.unread(conn) == [], "the next try waits too"
    with pytest.raises(web.WebError, match="stay away until 2030-01-10"):
        look(conn, shop, {"claymoon.example.com": LONG}, asked=asked)
    assert len(asked) == 1
    now[0] += timedelta(hours=5)
    assert look(conn, shop, {"claymoon.example.com": LONG}, asked=asked)["facts"] is not None and len(asked) == 2


def test_a_closed_door_rests_until_midnight(conn, shop, now):
    with pytest.raises(web.WebError):
        look(conn, shop, {"claymoon.example.com": httpx.Response(403)})
    with pytest.raises(web.WebError, match="stay away"):
        look(conn, shop, {"claymoon.example.com": LONG})
    now[0] += timedelta(hours=14)
    look(conn, shop, {"claymoon.example.com": LONG})


@pytest.mark.parametrize("value, seconds", [("120", 120), ("Mon, 07 Jan 2030 13:00:00 GMT", None), ("soon", 0), ("-5", 0), ("999999999", web.LONGEST_REST)])
def test_retry_after_is_a_number_or_a_date(now, value, seconds):
    got = web._asked_to_wait(value)
    assert got == seconds if seconds is not None else got == max(0, int(datetime.fromisoformat("2030-01-07T13:00:00+00:00").timestamp()) - clock.epoch())


def test_the_pages_of_one_day_have_an_end_that_is_not_the_fault_of_a_website(conn, me, now, shop, monkeypatch):
    monkeypatch.setattr(web, "PAGES_A_DAY", 1)
    look(conn, shop, {"claymoon.example.com": f"{LONG}<a href='/about'>About</a>"})
    other = scout.add_brand(conn, name="Paper Fox", website="https://paperfox.example.com")
    with pytest.raises(web.Enough, match="goes on tomorrow"):
        look(conn, other, {"paperfox.example.com": LONG})
    assert not row(conn, other)["look_tries"] and not row(conn, other)["scouted_at"] and [b["id"] for b in finder.unread(conn)] == [other]
    now[0] += timedelta(days=1)
    look(conn, other, {"paperfox.example.com": LONG})


# The pages of the app ----------------------------------------------------------------------------------------------------------


def test_the_question_stands_on_the_brand_the_list_and_home(conn, shop, monkeypatch):
    look(conn, shop, MOVED)
    q, page = question(conn, shop), Page()
    shown = page.get(f"/brands/{shop}").text
    assert "Is that the same company?" in shown and "Yes, the same company" in shown and "https://otherhouse.example.org" in shown
    assert "Clay &amp; Moon" in page.get("/scout?show=asks").text and "Questions for you" in page.get("/scout").text
    assert "Answer a question about 1 brand" in page.get("/").text
    page.press(f"/do/brands/{shop}/answer", question=str(q["id"]), yes="maybe")
    assert asks.open_for(conn, shop)
    page.press(f"/do/brands/{shop}/answer", question=str(q["id"]), yes="yes")
    assert row(conn, shop)["domain"] == "otherhouse.example.org" and "Questions for you" not in page.get("/scout").text


def test_the_data_of_a_person_goes_with_the_questions(conn, shop):
    exclusions.add(person="Mira Sample")
    look(conn, shop, {"claymoon.example.com": f"{LONG}<p>Made by Mira Sample.</p>"})
    assert "Mira Sample" in question(conn, shop)["say"]
    scout.forget_person(conn, shop)
    assert not db.rows(conn, "SELECT * FROM doubts")


def test_no_command_of_an_agent_answers_a_question():
    source = Path(agent.__file__).read_text()
    assert "asks." not in source and "messages.go_on" not in source
