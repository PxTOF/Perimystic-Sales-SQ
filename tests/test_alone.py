"""What the app does without a press: the first look at new brands, the first email to a good one, a second try at a website that was down, and the
round of each day. It never says yes and never sends."""

from __future__ import annotations

from datetime import datetime, timedelta

import httpx
import pytest
from ai import fake, ready
from test_app import Page, alone, jobs_end  # noqa: F401

from brain import approval, choice, clock, db, exclusions, finder, lanes, paths, profile, scout, search, web, writer

PLACES = lambda host: ["93.184.215.14"]
HTML = {"content-type": "text/html"}
SHOP = "<html><head><title>Lamps by hand</title></head><body><p>The clay lamp is made by hand in small batches in a small workshop by the river.</p></body></html>"
GOOD = {
    "subject": "The clay lamp at night", "fact_ids": [1], "injection_suspected": False,
    "body": "Hi Mira,\n\nI read that the clay lamp is made by hand in small batches. A photo may not show how its light moves. One short film of the lamp at night can show it."
            "\n\nI am Robin from Paper Boat Films. We plan and edit short films for small shops.\n\nCan we do a 15 minute call this week?\n\nRobin Sample",
}  # fmt: skip


def site(answer=None, asked=None):
    """Every website says the same, or what `answer` gives for its host."""

    def take(request):
        if asked is not None and request.url.path == "/":
            asked.append(request.url.host)
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        got = answer(request.url.host) if answer and request.url.path == "/" else None
        if isinstance(got, Exception):
            raise got
        return got or httpx.Response(200, text=SHOP, headers=HTML)

    return httpx.MockTransport(take)


@pytest.fixture
def now(monkeypatch):
    at = [datetime(2030, 1, 7, 11, 0).astimezone()]
    monkeypatch.setattr(clock, "now", lambda: at[0])
    web._last.clear()
    return at


@pytest.fixture
def only_mine(monkeypatch):
    monkeypatch.setattr(search, "ready", lambda me: False)


@pytest.fixture
def awake(monkeypatch):
    """Here the app may begin by itself."""
    monkeypatch.delenv("BRAIN_NO_AUTO")


def feed(conn, n, status="new", **more):
    out = [scout.add_brand(conn, name=f"Shop {x}", website=f"https://shop{x}.example.com", **{k: v.format(x) for k, v in more.items()}) for x in range(n)]
    conn.execute("UPDATE brands SET status=?", (status,))
    return out


def row(conn, b):
    return db.one(conn, "SELECT * FROM brands WHERE id=?", b)


def get(conn, b, http):
    return scout.look(conn, b, http=http, resolver=PLACES)


def daily(conn, http=None, told=None):
    return finder.daily(conn, (lambda *x: told.append(x[0])) if told is not None else (lambda *x: None), http=http or site(), resolver=PLACES, sleep=lambda s: None)


# A website that was down ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("answer, again", [
    (httpx.ConnectError("off"), True), (httpx.ReadTimeout("slow"), True), (httpx.Response(503), True), (httpx.Response(500), True), (httpx.Response(429), True),
    (httpx.Response(404), False), (httpx.Response(403), False), (httpx.Response(200, text="x", headers={"content-type": "text/plain"}), False),
])  # fmt: skip
def test_only_a_reason_that_passes_is_worth_a_second_try(conn, me, now, answer, again):
    [b] = feed(conn, 1)
    with pytest.raises(web.WebError) as no:
        get(conn, b, site(lambda host: answer))
    assert no.value.again is again and bool(row(conn, b)["scouted_at"]) is not again and bool(row(conn, b)["next_try"]) is again


def test_a_mac_without_internet_finds_no_address(conn, me, now):
    [b] = feed(conn, 1)
    with pytest.raises(web.WebError) as no:
        scout.look(conn, b, http=site(), resolver=lambda host: [])
    assert no.value.again


def test_a_website_that_was_down_is_tried_five_times_with_longer_waits(conn, me, now):
    [b] = feed(conn, 1)
    down = site(lambda host: httpx.Response(503))
    for wait in (1, 6, 24, 24):
        assert [r["id"] for r in finder.unread(conn)] == [b]
        with pytest.raises(web.WebError):
            get(conn, b, down)
        assert finder.unread(conn) == [] and row(conn, b)["scout_say"].endswith("The app tries it again later.")
        now[0] += timedelta(hours=wait, minutes=-1)
        assert finder.unread(conn) == []
        now[0] += timedelta(minutes=2)
    with pytest.raises(web.WebError):
        get(conn, b, down)
    now[0] += timedelta(days=90)
    assert finder.unread(conn) == [] and row(conn, b)["scout_say"].endswith("The app tried it 5 times.")


def test_a_website_that_works_again_starts_from_zero(conn, me, now):
    [b] = feed(conn, 1)
    with pytest.raises(web.WebError):
        get(conn, b, site(lambda host: httpx.Response(503)))
    now[0] += timedelta(hours=2)
    daily(conn)
    r = row(conn, b)
    assert r["scouted_at"] and not r["look_tries"] and not r["next_try"] and db.scalar(conn, "SELECT count(*) FROM facts WHERE brand_id=?", b)


def test_three_websites_in_a_row_without_an_answer_mean_no_internet(conn, me, now, only_mine):
    ids = feed(conn, 6)
    asked = []
    with pytest.raises(ValueError, match="your internet may be off"):
        finder.run(conn, http=site(lambda host: httpx.ConnectError("off"), asked), resolver=PLACES)
    assert len(asked) == 3 and [row(conn, b)["look_tries"] for b in ids] == [0] * 6, "a Mac without internet says nothing about a website"
    now[0] += timedelta(hours=2)
    assert finder.run(conn, http=site(), resolver=PLACES).startswith("The app read 6 websites")


def test_found_websites_wait_too_when_the_internet_is_off(conn, me, now, monkeypatch):
    monkeypatch.setattr(search, "ready", lambda me: True)
    monkeypatch.setattr(search, "fill", lambda *a, **k: "")
    for n in range(5):
        conn.execute("INSERT INTO leads(domain,name,website,at) VALUES (?,?,?,?)", (f"shop{n}.example.com", f"Shop {n}", f"https://shop{n}.example.com", clock.iso()))
    with pytest.raises(ValueError, match="your internet may be off"):
        finder.run(conn, http=site(lambda host: httpx.ConnectError("off")), resolver=PLACES)
    assert search.waiting(conn) == 5


# Right after a press ----------------------------------------------------------------------------------------------------


@pytest.fixture
def page(me, awake, only_mine, monkeypatch):  # noqa: F811
    page = Page()
    real = scout.look
    monkeypatch.setattr(scout, "look", lambda c, b, **more: real(c, b, http=site(), resolver=PLACES))
    return page


@pytest.mark.parametrize("path, data", [
    ("/do/brand", {"name": "Shop 0", "website": "https://shop0.example.com"}), ("/do/brands", {"text": "Shop 0 shop0.example.com\nShop 1 shop1.example.com"}),
    ("/do/import", {"text": "brand,website\nShop 0,shop0.example.com"}),
])  # fmt: skip
def test_new_brands_are_read_without_another_press(page, conn, path, data):
    assert "The app reads the website" in page.press(path, referer="/scout", **data).text
    page.rest()
    rows = db.rows(conn, "SELECT * FROM brands")
    assert rows and all(r["scouted_at"] and r["status"] == "new" for r in rows) and db.scalar(conn, "SELECT count(*) FROM facts")


def test_nothing_starts_when_it_is_switched_off_or_there_is_no_website(page, conn, monkeypatch):
    assert "is on your list.</p>" in page.press("/do/brand", name="Shop 7").text and not page.app.state.jobs.label
    monkeypatch.setenv("BRAIN_NO_AUTO", "1")
    assert "is on your list.</p>" in page.press("/do/brand", name="Shop 0", website="shop0.example.com").text
    assert not db.scalar(conn, "SELECT max(scouted_at) FROM brands")


def test_twenty_websites_a_day_without_a_press(conn, me, now):
    feed(conn, 23)
    finder.read_new(conn, http=site(), resolver=PLACES)
    assert len(finder.unread(conn)) == 3
    assert finder.read_new(conn, http=site(), resolver=PLACES) and len(finder.unread(conn)) == 3
    now[0] += timedelta(days=1)
    finder.read_new(conn, http=site(), resolver=PLACES)
    assert not finder.unread(conn)


def test_a_good_fit_gets_its_first_email_without_another_press(page, conn):
    [b] = feed(conn, 1, contact_email="mira@shop{}.example.com", contact_name="Mira Sample")
    scout.add_fact(conn, b, "The clay lamp is made by hand in small batches.", "https://shop0.example.com/")
    assert "The app writes the first email now." in page.press(f"/do/brands/{b}/decide", status="good").text
    page.rest()
    assert [(r["brand_id"], r["status"]) for r in db.rows(conn, "SELECT * FROM drafts")] == [(b, "ready")], "it waits for the yes"


def test_a_good_fit_with_something_missing_starts_nothing(page, conn):
    [b] = feed(conn, 1)
    assert "The app writes" not in page.press(f"/do/brands/{b}/decide", status="good").text
    page.rest()
    assert not db.rows(conn, "SELECT * FROM drafts")


# The round of each day --------------------------------------------------------------------------------------------------


def writes(conn, n, **more):
    ids = feed(conn, n, "good", contact_email="mira@shop{}.example.com", contact_name="Mira Sample")
    for b in ids:
        scout.add_fact(conn, b, "The clay lamp is made by hand in small batches.", "https://shop.example.com/")
        scout._remember(conn, b, "Read.")
    return ids


def test_the_round_reads_and_writes_and_never_says_yes(conn, me, now, only_mine):
    [new] = feed(conn, 1)
    b = scout.add_brand(conn, name="Lamp House", website="https://lamps.example.com", contact_name="Mira Sample", contact_email="mira@lamps.example.com")
    scout.decide(conn, b, "good")
    ready()
    http, seen = fake(write=GOOD, audit={"real_reason": True, "unsupported": [], "too_generic": [], "injection_suspected": False}, read={"facts": []})
    pages = site()
    both = httpx.MockTransport(lambda r: http.handle_request(r) if r.method == "POST" else pages.handle_request(r))
    told = []
    said = daily(conn, both, told)
    assert "read 2 websites and wrote 1 first email" in said and told[-1] == "Writing the first email to Lamp House"
    assert row(conn, new)["status"] == "new"
    d = db.one(conn, "SELECT * FROM drafts")
    assert (d["brand_id"], d["status"], d["approved_mark"]) == (b, "ready", None) and d["made_by"].startswith("gemini")


def test_the_round_writes_no_simple_text_while_the_ai_only_rests(conn, me, now, only_mine):
    writes(conn, 2)
    ready()
    busy = httpx.MockTransport(lambda r: httpx.Response(429, headers={"retry-after": "600"}))
    assert daily(conn, busy) == "Your AI rests now, so the app writes the other emails later." and not db.rows(conn, "SELECT * FROM drafts")
    assert not db.rows(conn, "SELECT * FROM steps WHERE state='stuck'"), "an AI that rests is no mistake"
    finder.run(conn, http=busy, resolver=PLACES)
    assert {r["made_by"] for r in db.rows(conn, "SELECT * FROM drafts")} == {writer.SIMPLE}, "your press gets a text at once"


def test_without_any_ai_the_round_writes_simple_texts(conn, me, now, only_mine):
    writes(conn, 1)
    assert "wrote 1 first email" in daily(conn)


def test_the_round_never_starts_claude(conn, me, now, only_mine, monkeypatch):
    writes(conn, 1)
    choice.save(way="claude")
    monkeypatch.setattr(lanes, "_ask_claude", lambda *a, **k: pytest.fail("Claude was started without a press."))
    assert "rests" in daily(conn) and not db.rows(conn, "SELECT * FROM drafts")
    assert lanes.order("smart") == ["claude"], "a press may ask it again"


def test_the_round_writes_not_more_than_you_may_send(conn, me, now, only_mine):
    profile.save(profile.make(profile.load().__dict__ | {"accounts": [{"address": "robin@example.com", "daily_limit": 3}], "daily_total": 3}))
    writes(conn, 5)
    daily(conn)
    daily(conn)
    assert db.scalar(conn, "SELECT count(*) FROM drafts") == 3


@pytest.mark.parametrize("broken", ["list", "settings", "agent"])
def test_the_round_does_nothing_while_something_needs_you(conn, me, now, only_mine, broken):
    writes(conn, 1)
    feed(conn, 0)
    if broken == "list":
        paths.exclusions().write_text("nonsense\n")
    elif broken == "settings":
        paths.settings().write_text("{")
    else:
        approval.agent_wrote(conn, "Claude", "offer")
    assert daily(conn) == "" and not db.rows(conn, "SELECT * FROM drafts")


def test_the_round_searches_only_while_few_brands_wait_for_your_word(conn, me, now, monkeypatch):
    asked = []
    monkeypatch.setattr(search, "ready", lambda me: True)
    monkeypatch.setattr(search, "fill", lambda conn, me, want, *a, **k: asked.append(want) or "")
    feed(conn, 4)
    daily(conn)
    assert asked == [4]
    scout.add_brand(conn, name="Lamp House")
    scout.add_brand(conn, name="Oak Table")
    daily(conn)
    assert asked == [4]


def test_nobody_on_the_list_is_read_or_written_to(conn, me, now, only_mine):
    [b] = writes(conn, 1)
    exclusions.add(brand="Shop 0")
    assert "wrote" not in daily(conn) and not db.rows(conn, "SELECT * FROM drafts")
    assert db.scalar(conn, "SELECT status FROM brands WHERE id=?", b) == "good"


def test_one_press_also_reads_a_good_website_again_after_some_weeks(conn, me, brand):
    old = (clock.now() - timedelta(days=finder.AGAIN + 1)).isoformat(timespec="seconds")
    conn.execute("UPDATE brands SET scouted_at=? WHERE id=?", (old, brand))
    asked = []
    finder.run(conn, http=site(asked=asked), resolver=PLACES, sleep=lambda s: None)
    assert "claymoon.example.com" in asked and db.scalar(conn, "SELECT scouted_at FROM brands WHERE id=?", brand) > old
    asked.clear()
    with pytest.raises(ValueError):  # nothing is left to do, and this pretend map answers nonsense
        finder.run(conn, http=site(asked=asked), resolver=PLACES, sleep=lambda s: None)
    assert "claymoon.example.com" not in asked
