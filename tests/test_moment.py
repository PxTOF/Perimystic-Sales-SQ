"""Why now: what a shop calls its best, what is new, its stars, open jobs and calls for creators. And how old facts leave again."""

# ruff: noqa: F811
from __future__ import annotations

import json
from datetime import timedelta

import httpx
import pytest
from test_app import Page, alone  # noqa: F401
from test_asks import LONG, facts, look, now, row, shop  # noqa: F401

from brain import catalogue, db, finder, scout, signals, writer

SHOPIFY = f'{LONG}<script src="https://cdn.shopify.com/s/x.js"></script>'
AT = "claymoon.example.com"


def products(*rows, total=20):
    """A public product list. Each row is (name, day, can it be bought)."""
    old = [(f"Old Bowl {n}", "2028-02-01", True) for n in range(total - len(rows))]
    return {"products": [{"title": t, "handle": t.lower().replace(" ", "-"), "published_at": f"{d}T10:00:00+01:00", "variants": [{"available": there, "price": "49.00"}]}
                         for t, d, there in (*rows, *old)]}  # fmt: skip


def as_json(what):
    return httpx.Response(200, text=json.dumps(what), headers={"content-type": "application/json; charset=utf-8"})


# The shop ------------------------------------------------------------------------------------------------------------------


def test_a_new_product_of_a_shopify_shop_is_a_fact_with_its_day_and_never_its_price(conn, shop):
    look(conn, shop, {AT: SHOPIFY, f"{AT}/products.json": as_json(products(("Moon Lamp", "2030-01-02", True), ("Gift Card", "2030-01-03", True), ("Tide Lamp", "2029-10-01", True)))})
    f = db.one(conn, "SELECT * FROM facts WHERE kind='launch'")
    assert (f["text"], f["day"], f["source"]) == ("New in the shop: Moon Lamp.", "2030-01-02", "https://claymoon.example.com/products/moon-lamp")
    assert facts(conn, shop, "launch") == ["New in the shop: Moon Lamp."] and not [x for x in conn.iterdump() if "49" in x and "INSERT" in x]


def test_a_shop_that_moved_has_nothing_new_and_a_sold_out_product_is_no_reason(conn, shop):
    look(conn, shop, {AT: SHOPIFY, f"{AT}/products.json": as_json(products(*((f"Lamp {n}", "2030-01-02", True) for n in range(12)), total=12))})
    look(conn, shop, {AT: SHOPIFY, f"{AT}/products.json": as_json(products(("Moon Lamp", "2030-01-02", False)))})
    assert facts(conn, shop, "launch") == []


@pytest.mark.parametrize("answer", [
    httpx.Response(404), httpx.Response(403), as_json({"products": "x"}), as_json([]), httpx.Response(200, text="{bad", headers={"content-type": "application/json"}),
    httpx.Response(200, text="<p>x</p>", headers={"content-type": "text/html"}), as_json({"products": [1, {"title": 5}, {"title": "A lamp", "handle": "../../x"}]}),
])  # fmt: skip
def test_another_shape_gives_nothing_and_breaks_nothing(conn, shop, answer):
    look(conn, shop, {AT: SHOPIFY, f"{AT}/products.json": answer})
    assert facts(conn, shop, "launch") == [] and row(conn, shop)["scouted_at"]


def test_a_shop_that_does_not_want_it_is_not_asked(conn, shop):
    asked = []
    look(conn, shop, {AT: SHOPIFY, f"{AT}/products.json": as_json(products(("Moon Lamp", "2030-01-02", True)))}, asked=asked,
         robots=httpx.Response(200, text="User-agent: *\nDisallow: /products.json"))  # fmt: skip
    assert f"{AT}/products.json" not in asked and facts(conn, shop, "launch") == []
    look(conn, shop, {AT: LONG}, asked=asked)
    assert not [x for x in asked if "json" in x], "a website that is no such shop is not asked either"


def test_woocommerce_names_are_read_without_a_day(now):  # noqa: F811
    rows = [{"name": "Moon <b>Lamp</b>", "permalink": "https://claymoon.example.com/product/moon", "is_in_stock": False}, {"name": "Tide", "permalink": "https://other.example.org/x"}]
    made = catalogue._woo(rows, "https://claymoon.example.com/")
    assert [(p.name, p.day, p.there) for p in made] == [("Moon Lamp", "", False)] and catalogue.new(made) == []


BLOCK = '<h2>{}</h2><div><a href="/products/moon"><img></a><a href="/products/moon">Moon Lamp</a><span>$49</span><a href="/products/tide">Tide Lamp Regular price $20.00</a></div><h2>Our story</h2><a href="/products/other">Other Lamp</a>'


@pytest.mark.parametrize("label, there", [("Our Bestsellers", True), ("Most loved", True), ("Best selling lamps", True), ("New in", False)])
def test_what_the_website_calls_a_bestseller(conn, shop, label, there):
    look(conn, shop, {AT: LONG + BLOCK.format(label)})
    assert facts(conn, shop, "bestseller") == (["Moon Lamp is a bestseller on the website.", "Tide Lamp is a bestseller on the website."] if there else [])


def test_a_page_of_bestsellers_counts_but_not_one_with_the_whole_shop(conn, shop):
    page = "<h1>All</h1>" + "".join(f'<a href="/products/{n}">Lamp {"ABCDEFGHIJKLMNOP"[n]}</a>' for n in range(14))
    link = '<a href="/collections/best-sellers">Best sellers</a>'
    look(conn, shop, {AT: LONG + link, f"{AT}/collections/best-sellers": page})
    assert facts(conn, shop, "bestseller") == []
    look(conn, shop, {AT: LONG + link, f"{AT}/collections/best-sellers": '<a href="/products/a">Moon Lamp</a><a href="/products/b">Tide Lamp Sold out</a>'})
    assert facts(conn, shop, "bestseller") == ["Moon Lamp is a bestseller on the website."]


def test_a_sold_out_bestseller_is_left_out(conn, shop):
    look(conn, shop, {AT: SHOPIFY + BLOCK.format("Bestsellers"), f"{AT}/products.json": as_json(products(("Moon Lamp", "2028-01-02", False), ("Tide Lamp", "2028-01-02", True)))})
    assert facts(conn, shop, "bestseller") == ["Tide Lamp is a bestseller on the website."]


STARS = '<script type="application/ld+json">{{"@type":"Product","name":"Moon Lamp","aggregateRating":{{"ratingValue":"{}","reviewCount":"{}","bestRating":"{}"}}}}</script>'


@pytest.mark.parametrize("value, n, most, said", [
    ("4.8", "312", "5", ["Moon Lamp has 4.8 of 5 stars from 312 reviews."]), ("4.8", "0", "5", []), ("96", "312", "100", []), ("4.8", "many", "5", []),
])  # fmt: skip
def test_stars_come_only_with_their_number_of_reviews(conn, shop, value, n, most, said):
    look(conn, shop, {AT: LONG + STARS.format(value, n, most)})
    assert facts(conn, shop, "rating") == said


# What goes on there --------------------------------------------------------------------------------------------------------


def test_an_open_job_and_a_call_for_creators(conn, shop):
    pages = {AT: f"{LONG}<a href='/careers'>Careers</a><p>We are looking for creators who love clay.</p>",
             f"{AT}/careers": "<h1>Jobs</h1><p>Social Media Manager (full time)</p><p>Potter</p><p>Videographer, position filled</p>"}  # fmt: skip
    look(conn, shop, pages)
    assert facts(conn, shop, "job") == ["There is an open job on the website: Social Media Manager."]
    assert facts(conn, shop, "creators") == ["The website says that they look for creators to work with."]


@pytest.mark.parametrize("day, there", [("2 January 2030", True), ("2030-01-02", True), ("Jan 2, 2030", True), ("2 January 2029", False), ("9 January 2030", False), ("02/01/2030", False)])
def test_news_need_a_day_of_these_weeks(conn, shop, day, there):
    look(conn, shop, {AT: f"{LONG}<a href='/news'>News</a>", f"{AT}/news": f"<p>{day}</p><h3>We open a new shop by the harbour</h3><p>We wish you a calm year.</p>"})
    assert facts(conn, shop, "news") == (['News on the website: "We open a new shop by the harbour"'] if there else [])


def test_the_score_fades_and_old_news_are_no_reason(now):  # noqa: F811
    f = lambda kind, days, dated=True: {"kind": kind, "text": kind, "day": (now[0] - timedelta(days=days)).date().isoformat() if dated else "", "created_at": now[0].isoformat()}
    score = lambda *fs: signals.score(fs, False)
    assert score(f("job", 0, False)) == 3 and score(f("creators", 0, False)) == score(f("launch", 20)) == 2 and score(f("launch", 2)) == 3 and score(f("launch", 40)) == 1
    assert score(f("launch", 100)) == score(f("story", 1)) == score() == 0 and score(f("news", 20), f("news", 21)) == 1
    assert signals.score([f("news", 20)], True) > 1 and signals.score([], True) == 0


def test_who_has_a_reason_now_is_written_to_and_shown_first(conn, me, now):  # noqa: F811
    ids = [scout.add_brand(conn, name=name, website=f"https://{name.lower()}.example.com", contact_email=f"hello@{name.lower()}.example.com") for name in ("Alder", "Birch", "Cedar")]
    conn.execute("UPDATE brands SET status='good'")
    for n in ids:
        scout.add_fact(conn, n, "The clay lamp is made by hand in small batches.")
    scout._keep_fact(conn, ids[2], "There is an open job on the website: Video Editor.", "https://cedar.example.com/jobs", "job")
    assert [b["name"] for b in finder.good(conn, me)[0]] == ["Cedar", "Alder", "Birch"]
    shown = Page().get("/scout").text
    assert shown.index("Cedar") < shown.index("Alder") < shown.index("Birch") and "Why now: There is an open job on the website: Video Editor." in shown


# Facts that are not true any more ----------------------------------------------------------------------------------------------


def test_a_fact_that_left_the_website_leaves_too_and_comes_back_with_it(conn, shop):
    mine = scout.add_fact(conn, shop, "I bought a lamp there.")
    pages = lambda label: {AT: LONG + BLOCK.format(label)}
    look(conn, shop, pages("Bestsellers"))
    say = look(conn, shop, pages("New in"))["say"]
    assert facts(conn, shop, "bestseller") == [] and "2 older facts do not stand there any more." in say
    assert db.scalar(conn, "SELECT count(*) FROM facts WHERE gone_at<>''") == 2 and db.scalar(conn, "SELECT active FROM facts WHERE id=?", mine) == 1
    look(conn, shop, pages("Bestsellers"))
    assert len(facts(conn, shop, "bestseller")) == 2
    scout.remove_fact(conn, db.scalar(conn, "SELECT id FROM facts WHERE kind='bestseller' ORDER BY id LIMIT 1"))
    look(conn, shop, pages("New in"))
    look(conn, shop, pages("Bestsellers"))
    assert facts(conn, shop, "bestseller") == ["Tide Lamp is a bestseller on the website."], "one that you removed stays away"


def test_a_fact_on_a_page_that_could_not_be_read_stays(conn, shop):
    pages = {AT: f"{LONG}<a href='/careers'>Careers</a>", f"{AT}/careers": "<p>Video Editor</p>"}
    look(conn, shop, pages)
    look(conn, shop, pages | {f"{AT}/careers": httpx.Response(500)})
    assert facts(conn, shop, "job")
    look(conn, shop, pages | {AT: LONG})
    assert facts(conn, shop, "job"), "the page is still there, only the link to it went"
    look(conn, shop, {AT: LONG})
    assert not facts(conn, shop, "job"), "the page is no more"
    look(conn, shop, pages)
    look(conn, shop, pages | {f"{AT}/careers": "<p>No open jobs now.</p>"})
    assert not facts(conn, shop, "job")


def test_a_good_brand_is_read_again_after_some_weeks(conn, shop, now, monkeypatch):  # noqa: F811
    look(conn, shop, {AT: LONG})
    ids = lambda: [b["id"] for b in finder.to_read_again(conn)]
    assert ids() == []
    now[0] += timedelta(days=8)
    assert ids() == []
    d = conn.execute("INSERT INTO drafts(brand_id,kind,to_email,subject,body,created_at) VALUES (?,'first','a@claymoon.example.com','A','B','2030-01-07')", (shop,)).lastrowid
    assert ids() == [shop], "sooner while an email waits"
    conn.execute("UPDATE drafts SET status='rejected' WHERE id=?", (d,))
    now[0] += timedelta(days=25)
    assert ids() == [shop]
    seen = []
    monkeypatch.setattr(finder.search, "ready", lambda me: False)
    monkeypatch.setattr(finder.scout, "look", lambda c, n, **more: seen.append(n) or c.execute("UPDATE brands SET scouted_at=?", (finder.clock.iso(),)) and {"say": "Read."})
    finder.daily(conn, resolver=lambda host: ["93.184.215.14"], sleep=lambda s: None)
    assert seen == [shop] and ids() == []
    conn.execute("UPDATE drafts SET status='ready'")
    conn.execute("UPDATE drafts SET status='approved', approved_mark='x', approved_at='2030-01-07'")
    conn.execute("UPDATE drafts SET status='sent'")
    now[0] += timedelta(days=60)
    assert ids() == [], "one that got an email is left alone"


def test_an_old_launch_opens_no_email(conn, shop, now):  # noqa: F811
    scout.add_fact(conn, shop, "The clay lamp is made by hand in small batches.")
    scout._keep_fact(conn, shop, "New in the shop: Moon Lamp.", "https://claymoon.example.com", "launch", "Moon Lamp", "code", "2030-01-02")
    texts = lambda: [f["text"] for f in writer._facts(conn, shop)]
    assert texts()[0] == "New in the shop: Moon Lamp."
    now[0] += timedelta(days=70)
    assert texts() == ["The clay lamp is made by hand in small batches."]
