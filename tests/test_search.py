"""The search for new companies: the plan from your answers, the two free ways, what may become a brand, and the one big button."""

from __future__ import annotations

import html
import json
import re
from datetime import datetime, timedelta

import httpx
import pytest
from ai import fake, ready
from test_app import Page
from test_first_screen import words

from brain import clock, db, exclusions, finder, lanes, live, onboard, paths, places, profile, scout, search, sender, today, web

PLACES = lambda host: ["93.184.215.14"]
SHOP = """<html><head><title>{name} | Pottery from Porto</title><meta name="description" content="{name} makes blue bowls by hand in Porto."></head>
<body><p>{name} fires each bowl for 12 hours in a small kiln.</p><a href="mailto:hello@{host}">Write to us</a></body></html>"""


def thing(n, name=None, site=None, **tags):
    return {"type": "node", "id": n, "tags": {"shop": "pottery", "name": name or f"Bowl House {n}", "website": site or f"https://bowl{n}.example.com/en?x=1", **tags}}


def net(things=(), sites=None, busy=0, asked=None, ai=None):
    """A pretend internet: the map, the websites, and an AI when `ai` is given."""
    left = [busy]

    def answer(request):
        if asked is not None:
            asked.append(request)
        host = request.url.host
        if str(request.url) == search.MAP:
            if left[0]:
                left[0] -= 1
                return httpx.Response(504, text="too busy")
            return httpx.Response(200, json={"elements": list(things)})
        if request.method == "POST":
            return ai.handle_request(request) if ai else httpx.Response(500)
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        named = next((t["tags"]["name"] for t in things if exclusions.domain(t["tags"]["website"]) == host), "Bowl House")
        page = (sites or {}).get(host, SHOP.format(name=named, host=host) if request.url.path == "/" else None)
        return page if isinstance(page, httpx.Response) else httpx.Response(200, text=page, headers={"content-type": "text/html"}) if page else httpx.Response(404)

    return httpx.MockTransport(answer)


@pytest.fixture(autouse=True)
def quick():
    web._last.clear()


@pytest.fixture
def who(me):
    return onboard.change(target_client="Small pottery studios.", service_area="Porto") or profile.load()


def go(conn, http, told=None, **more):
    return finder.run(conn, (lambda *x: told.append(x)) if told is not None else (lambda *x: None), http=http, resolver=PLACES, sleep=lambda s: None, **more)


# Who and where


def test_the_plan_comes_from_your_answers_without_any_ai(who):
    p = search.by_hand(who)
    assert p.kinds == ("pottery shop",) and p.tags == ("shop=pottery", "craft=pottery") and [c[0] for c in p.cities] == ["Porto"] and p.known_place


@pytest.mark.parametrize("area, first, known", [
    ("All of Europe. We film in our own studio.", "Berlin", True), ("Lisboa", "Lisbon", True), ("India", "Mumbai", True), ("", "London", False), ("Only online", "London", False),
])  # fmt: skip
def test_where_to_look(area, first, known):
    cities, said = places.cities(area)
    assert cities[0][0] == first and said is known and len({c[0] for c in cities}) == len(cities)


def test_what_you_skip_is_never_searched(me):
    onboard.change(target_client="Food shops and wine shops.", skip_clients="Shops that sell alcohol.", contact_rules=["Never write to schools or hospitals."])
    p = search.by_hand(profile.load())
    assert "shop=wine" not in p.tags and "shop=deli" in p.tags and p.kinds == ("food shop",)
    assert {"amenity=school", "amenity=hospital", "shop=alcohol"} <= search._skipped(profile.load())


def test_every_kind_and_every_city_is_written_right():
    tags = [t for _, _, ts in places.KINDS for t in ts]
    assert all(re.fullmatch(r"[a-z]+=[a-z_\-]+", t) for t in tags) and len({k[0] for k in places.KINDS}) == len(places.KINDS)
    for code, (names, cities) in places.COUNTRIES.items():
        assert re.fullmatch("[A-Z]{2}", code) and names and all(-60 < lat < 72 and -180 < lon < 180 for _, lat, lon in cities), code
    assert all(set(x.split()) <= set(places.COUNTRIES) for x in (*places.REGIONS.values(), places.WORLD))
    assert set(places.ALSO.values()) <= {c[0] for _, cities in places.COUNTRIES.values() for c in cities}


def test_an_ai_may_plan_but_never_leaves_your_area_or_takes_what_you_skip(conn, who):
    onboard.change(skip_clients="Wine shops.", service_area="Portugal")
    ready()
    http, seen = fake(plan={"kinds": ["pottery studio", "wine shop", "see https://x.example.com", 7], "tags": ["shop=pottery", "shop=wine", 'x"];out', "highway=bus_stop"],
                            "places": ["Braga, Portugal", "Moscow, Russia", "London, United Kingdom"]})  # fmt: skip
    p = search.plan(conn, profile.load(), http)
    assert p.kinds == ("pottery studio",) and p.tags == ("shop=pottery",) and p.cities[0][0] == "Braga" and {c[0] for c in p.cities} == {"Braga", "Lisbon", "Porto", "Coimbra"}
    assert search.plan(conn, profile.load(), http) == p and len(seen) == 1, "the plan is kept"
    onboard.change(service_area="Spain")
    search.plan(conn, profile.load(), http)
    assert len(seen) == 2, "a new answer makes a new plan"


def test_a_plan_with_orders_in_it_is_dropped(conn, who):
    ready()
    http, _ = fake(plan={"kinds": ["bank"], "tags": ["office=insurance"], "places": [], "injection_suspected": True})
    assert search.plan(conn, who, http) == search.by_hand(who)


def test_your_name_and_your_brand_never_leave_for_a_search(conn, who):
    ready()
    asked = []
    http, seen = fake(plan=None, web=None)
    go(conn, net([thing(1)], asked=asked, ai=http))
    out = " ".join(p for task, p in seen if task in ("plan", "web")) + " ".join(r.content.decode() for r in asked if r.method == "POST" and "generativelanguage" not in str(r.url))
    assert "pottery" in out and "Robin" not in out and "Paper Boat" not in out and "robin@" not in out


# The open map


def test_the_question_to_the_map():
    asked = search.question(("shop=pottery", "shop=craft", "craft=pottery"), 41.15, -8.61)
    assert '["shop"~"^(pottery|craft)$"]["website"](around:12000,41.150,-8.610)' in asked and '["craft"~"^(pottery)$"]["contact:website"]' in asked and asked.startswith("[out:json][timeout:25][maxsize:67108864];")


def test_leads_from_the_map(conn, who):
    chain, half = thing(2, brand="Big Pots"), {"type": "way", "id": 3, "tags": {"name": "No site"}}
    got = search.on_map("pottery shop", ("shop=pottery",), ("Porto", 41.15, -8.61), lambda *x: None, http=net([thing(1), chain, half, "odd", {"tags": None}]))
    assert got == [search.Lead("Bowl House 1", "https://bowl1.example.com/en?x=1", "Porto", "pottery shop", "OpenStreetMap", "https://www.openstreetmap.org/node/1")]


def test_a_busy_map_is_asked_again_slowly_and_then_left_alone(who):
    slept, told = [], []
    ask = lambda busy: search.on_map("pottery shop", ("shop=pottery",), ("Porto", 41.15, -8.61), lambda *x: told.append(x[0]), http=net([thing(1)], busy=busy), sleep=slept.append)
    assert len(ask(2)) == 1 and slept == list(search.MAP_WAITS[:2]) and slept[0] >= 10 and "The free map is busy" in told[0]
    with pytest.raises(search.Nothing, match="too busy now"):
        ask(99)
    assert len(slept) == 2 + len(search.MAP_WAITS)


@pytest.mark.parametrize("answer", [httpx.Response(302, headers={"location": "https://x.example.com"}), httpx.Response(200, text="<html>"), httpx.Response(200, json={"elements": 4}), httpx.Response(200, json=[])])
def test_an_odd_answer_of_the_map(answer):
    with pytest.raises(search.Nothing):
        search.on_map("x", ("shop=pottery",), ("Porto", 41.15, -8.61), lambda *x: None, http=httpx.MockTransport(lambda r: answer), sleep=lambda s: None)


def test_no_internet(conn, who):
    def dead(request):
        raise httpx.ConnectError("private words")

    with pytest.raises(ValueError, match="The open map does not answer") as no:
        go(conn, httpx.MockTransport(dead))
    assert "private words" not in str(no.value)


# The web search of a free AI service


def groq():
    p = lanes.plan()["providers"]["groq"]
    lanes.keys._store(p["service"], p["account"], "fake-key-for-tests-only")


def test_the_web_search_of_a_free_service(conn, who):
    groq()
    bodies = []

    def answer(request):
        body = json.loads(request.content)
        bodies.append(body)
        said = {"companies": [{"name": "Clay Barn", "website": "claybarn.example.com/about", "city": "Porto"}, {"name": "No site"}, 5, {"name": "Portal", "website": "https://www.etsy.com/shop/x"}]}
        text = json.dumps(said).replace("Clay Barn", "Clay Barn\u30102\u2020L6-L10\u3011") if body.get("tools") else "{}"
        return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})

    leads = search.on_web(who, "pottery studio", "Porto", httpx.MockTransport(answer))
    assert bodies[-1]["tools"] == [{"type": "browser_search"}] and bodies[-1]["tool_choice"] == "required" and "tools" not in json.dumps(lanes.plan()["providers"]["groq"]["models"]["fast"])
    assert leads[0] == search.Lead("Clay Barn", "claybarn.example.com/about", "Porto", "pottery studio", "the web search of Groq", "claybarn.example.com/about")
    assert search.keep(conn, leads) == 1 and [r["website"] for r in db.rows(conn, "SELECT * FROM leads")] == ["https://claybarn.example.com/"]


def test_a_full_web_search_does_not_make_the_service_look_full():
    groq()
    lanes._rest("groq:web", 3600, "free limit reached")
    row = next(r for r in lanes.overview() if r["name"] == "groq")
    assert row["writes"] and not row["rests"]
    assert lanes.order("web") == ["groq"]
    lanes.choice.save(way="claude")
    assert lanes.order("web") == [], "Claude is started without any tool, so it cannot search"


# What may become a brand


@pytest.mark.parametrize("site", [
    "https://www.instagram.com/x", "https://yelp.com/biz/x", "https://m.facebook.com/x", "amazon.co.uk/x", "https://en.wikipedia.org/wiki/X", "nonsense", "", "javascript:alert(1)",
    "https://x.business.site", "ftp:///", "https://" + "a" * 3000 + ".example.com",
])  # fmt: skip
def test_portals_are_no_company(site):
    assert search.own_site(site) == ""


def test_who_is_never_a_lead(conn, who):
    scout.add_brand(conn, name="Old Pots", website="https://oldpots.example.com")
    exclusions.add(brand="Dear Client", domain="client.example.com")
    lead = lambda name, site: search.Lead(name, site)
    n = search.keep(conn, [lead("New name", "https://www.oldpots.example.com/x"), lead("OLD  pots", "https://other.example.com"), lead("Dear client", "https://a.example.com"),
                           lead("Shop", "https://shop.client.example.com"), lead("<b>", "https://b.example.com"), lead("Good", "https://good.example.com"), lead("Good two", "http://www.good.example.com/two")])  # fmt: skip
    assert n == 1 and [r["name"] for r in db.rows(conn, "SELECT name FROM leads")] == ["Good"]


def test_a_press_finds_reads_and_lists_new_companies_and_decides_nothing(conn, who):
    told = []
    said = go(conn, net([thing(n) for n in range(1, 4)]), told)
    rows = db.rows(conn, "SELECT * FROM brands ORDER BY id")
    assert [r["name"] for r in rows] == ["Bowl House 1", "Bowl House 2", "Bowl House 3"] and {r["status"] for r in rows} == {"new"}
    assert rows[0]["website"] == "https://bowl1.example.com/" and rows[0]["category"] == "pottery shop" and rows[0]["city"] == "Porto" and rows[0]["scouted_at"]
    assert said.startswith("The app found 3 new brands on the internet. Next: say which of the 3 new brands fit.")
    assert ("Searching the open map for pottery shop in Porto", "Scout") in told and ("Reading the website of Bowl House 1", "Scout") in told
    for f in db.rows(conn, "SELECT * FROM facts"):
        assert f["source"].startswith("https://bowl"), "each fact names the page where it stands"
    assert not db.scalar(conn, "SELECT count(*) FROM drafts") and not sender.waiting(conn)
    assert search.of_brand(conn, rows[0]["id"])["source"] == "https://www.openstreetmap.org/node/1"


def test_the_second_press_finds_other_companies_without_asking_the_map_again(conn, who):
    asked, http = [], net([thing(n) for n in range(1, 40)])
    go(conn, http)
    first = {r[0] for r in db.rows(conn, "SELECT domain FROM brands")}
    assert len(first) == finder.NEW
    go(conn, net([thing(n) for n in range(1, 40)], asked=asked))
    assert db.scalar(conn, "SELECT count(*) FROM brands") == 2 * finder.NEW and not [r for r in asked if str(r.url) == search.MAP]


def test_the_same_question_is_asked_again_only_after_a_month(conn, who, monkeypatch):
    asked, http = [], lambda: net([thing(1)], asked=asked)
    maps = lambda: len([r for r in asked if str(r.url) == search.MAP])
    go(conn, http())
    with pytest.raises(ValueError, match="found no new company now"):
        go(conn, http())
    assert maps() == 1
    later = datetime.now().astimezone() + timedelta(days=search.AGAIN_DAYS + 1)
    monkeypatch.setattr(clock, "now", lambda: later)
    with pytest.raises(ValueError):
        go(conn, http())
    assert maps() == 2 and db.scalar(conn, "SELECT count(*) FROM brands") == 1


@pytest.mark.parametrize("page, why", [
    ("<title>Sale</title><p>This domain is for sale. Buy this domain now for a good sum of money.</p>", "not in use"),
    ("<title>Something else</title><p>We are a bank and nobody here ever made a cup of any kind.</p>", "does not name this company"),
    (httpx.Response(404), "error 404"), (httpx.Response(302, headers={"location": "https://www.instagram.com/x"}), "never opens"),
    (httpx.Response(302, headers={"location": "https://www.yelp.com/biz/x"}), "no website of one company"),
    (httpx.Response(302, headers={"location": "https://client.example.com/"}), "do-not-contact list"),
])  # fmt: skip
def test_websites_that_are_left_out_with_a_reason(conn, who, page, why):
    exclusions.add(domain="client.example.com")
    yelp = "<title>Some shops</title><p>Bowl House and many more companies stand here in one long list.</p>"
    said = None
    try:
        said = go(conn, net([thing(1, "Quiet Kiln", "https://a.example.com")], {"a.example.com": page, "www.yelp.com": yelp, "yelp.com": yelp}))
    except ValueError as exc:
        said = str(exc)
    assert not db.scalar(conn, "SELECT count(*) FROM brands") and why in db.scalar(conn, "SELECT why FROM leads") and "The app opened 1 website that the search found, and none of them was right." in said


def test_the_website_says_the_real_name(conn, who):
    page = '<title>Welcome</title><meta property="og:site_name" content="Kiln &amp; Co"><p>Cups and bowls, made slowly in a small room by the river.</p>'
    go(conn, net([thing(1, "Old name", "https://a.example.com")], {"a.example.com": page}))
    assert db.scalar(conn, "SELECT name FROM brands") == "Kiln & Co"


def test_what_an_ai_thinks_is_advice_and_you_decide(conn, who):
    ready()
    http, _ = fake(judge={"fit": "good", "why": "It makes bowls by hand."}, read={"facts": []}, plan=None)
    go(conn, net([thing(1)], ai=http))
    b = db.one(conn, "SELECT * FROM brands")
    assert b["status"] == "new" and scout.opinion(b["scout_say"]) == "good" and "You decide." in b["scout_say"]
    assert [scout.opinion(x) for x in ("", "Read 1 page.", "The AI thinks that this is a kind you skip: wine. You decide.", "Claude is not sure if this brand fits. You decide.")] == ["", "", "skip", "unsure"]


def test_a_broken_never_list_stops_the_search(conn, who):
    paths.exclusions().write_text("nonsense\n")
    asked = []
    with pytest.raises(ValueError, match="exclusions.csv"):
        go(conn, net([thing(1)], asked=asked))
    assert asked == []


def test_your_own_brands_are_read_first(conn, who):
    mine = scout.add_brand(conn, name="Mine", website="https://mine.example.com")
    told = []
    go(conn, net([thing(1)]), told)
    assert told[0] == ("Reading the website of Mine", "Scout") and db.scalar(conn, "SELECT scouted_at FROM brands WHERE id=?", mine)


def test_a_search_that_fails_never_hides_other_work(conn, who):
    scout.add_brand(conn, name="Mine", website="https://mine.example.com")
    said = go(conn, net(busy=99, sites={}))
    assert said.startswith("The app read 1 website.") and "The open map is too busy now." in said


def test_an_answer_that_names_no_kind(conn, me):
    onboard.change(target_client="Nice people.")
    with pytest.raises(ValueError, match="cannot tell from your answer which kind"):
        go(conn, net())


# The pages


@pytest.fixture
def page(who):
    return Page()


def test_brands_has_one_big_button_and_the_box_is_small(page, conn):
    text = page.get("/scout").text
    find, add = text.index('id="find"'), text.index('id="add"')
    assert find < text.index('class="tabs"') < add and 'action="/do/find"' in text[find:add]
    assert re.search(r'id="add"><details><summary><h2>Add brands yourself</h2>', text), "it is closed"
    assert "Small pottery studios." in text and "Where: Porto" in text and "The app searches the internet" in words(text)


def test_the_button_searches_also_with_an_empty_list(page, conn, monkeypatch):
    began = []
    monkeypatch.setattr(finder, "run", lambda c, tell, **k: began.append(1) or "Done.")
    got = page.press("/do/find", referer="/scout")
    page.rest()
    assert began == [1] and got.url.path == "/scout"
    assert page.press("/do/find", referer="/").url.path == "/"


def test_the_results_stand_on_the_page_with_yes_and_no(page, conn):
    go(conn, net([thing(1), thing(2, "Gone", "https://gone.example.com")], {"gone.example.com": httpx.Response(404)}))
    conn.execute("UPDATE brands SET scout_say='The AI thinks that this may be a client you want: bowls. You decide.'")
    text = page.get("/scout").text
    one = re.search(r'id="brands">(.*?)</ul>', text, re.S)[1]
    assert "Found on the internet, with OpenStreetMap" in words(one) and "https://www.openstreetmap.org/node/1" in one and "Looks like a fit" in one and 'href="https://bowl1.example.com/"' in one
    assert re.findall(r'<button class="[^"]*" aria-label="([^"]+)"', one) == ["Bowl House 1 is a good fit", "Bowl House 1 is not a fit"]
    aside = re.search(r'id="left-out">(.*?)</details>', text, re.S)[1]
    assert "Gone" in aside and "error 404" in aside
    b = db.scalar(conn, "SELECT id FROM brands")
    assert "Found on the internet on" in words(page.get(f"/brands/{b}").text)
    page.press(f"/do/brands/{b}/decide", referer="/scout", status="good")
    assert db.scalar(conn, "SELECT status FROM brands") == "good" and "is a good fit" not in re.search(r'id="brands">(.*?)</ul>', page.get("/scout").text, re.S)[1]


def test_words_from_the_internet_stay_words(page, conn):
    go(conn, net([thing(1, "Pots & <script>alert(1)</script>"), thing(2, 'Kiln "x" & y')]))
    text = page.get("/scout").text
    assert "<script>alert" not in text and "Kiln &#34;x&#34; &amp; y" in text


def test_every_line_of_the_search_is_plain(page):
    for label in ("Looking for new clients", "Searching the internet for pottery shop in Porto", "Searching the open map for pottery shop in Porto",
                  "The free map is busy. Trying again for Porto, try 2 of 5", "Making a plan for the search from your answers"):  # fmt: skip
        assert live.doing(label) == label and label in (paths.ROOT / "src/brain/app.py").read_text() + label and today.plain(label) == label


def test_home_always_offers_the_search(page, conn):
    text = html.unescape(page.get("/").text)
    assert 'action="/do/find"' in text and "searches the internet" in words(text)


def test_what_the_search_keeps_goes_away_with_the_brand(conn, who):
    go(conn, net([thing(1)]))
    b = db.scalar(conn, "SELECT id FROM brands")
    conn.execute("DELETE FROM brands WHERE id=?", (b,))
    assert db.scalar(conn, "SELECT brand_id FROM leads") is None


def test_an_older_database_gets_the_new_columns_and_loses_nothing(conn, monkeypatch):
    b = scout.add_brand(conn, name="Clay & Moon")
    monkeypatch.setattr(db, "LATER", [("brands", "one_more", "TEXT NOT NULL DEFAULT 'x'")])
    for _ in range(2):
        again = db.connect()
        assert tuple(db.one(again, "SELECT name, one_more FROM brands WHERE id=?", b)) == ("Clay & Moon", "x")
        again.close()
