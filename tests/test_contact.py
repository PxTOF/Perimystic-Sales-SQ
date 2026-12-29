"""Who to write to: the address and the name that a website shows, what its customers say, and if an address gets email at all."""

from __future__ import annotations

import json

import pytest
from test_app import page  # noqa: F401
from test_approval import yes
from test_scout import html, site

from brain import approval, db, exclusions, mailcheck, people, scout, web, writer

SITE = "https://claymoon.example.com"
MX = "claymoon.example.com mail is handled by 10 mx.example.com."


@pytest.fixture(autouse=True)
def fresh():
    web._last.clear()


@pytest.fixture
def host(monkeypatch):
    """What the internet says about a domain. It counts the questions."""
    says, asked = {}, []

    def answer(domain, what):
        asked.append((domain, what))
        return says.get((domain, what), says.get(domain))

    monkeypatch.setattr(mailcheck, "_host", answer)
    says["asked"] = asked
    return says


def shop(conn, **more):
    n = scout.add_brand(conn, name="Clay & Moon", website=SITE, **more)
    return n


def look(conn, n, home, **pages):
    return scout.look(conn, n, http=site({"/": html(home)} | {f"/{k}": html(v) for k, v in pages.items()}))


def box(conn, n):
    b = db.one(conn, "SELECT * FROM brands WHERE id=?", n)
    return b["contact_name"], b["contact_role"], b["contact_email"], b["contact_source"]


def mailto(*addresses):
    return "".join(f'<p><a href="mailto:{a}">{a}</a></p>' for a in addresses)


# The words of an address --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("address", "says"), [
    ("mira@claymoon.example.com", "person"), ("m.sample@claymoon.example.com", "person"), ("mira.sample@claymoon.example.com", "person"), ("hello@claymoon.example.com", "shared"),
    ("hello.claymoon@claymoon.example.com", "shared"), ("care@claymoon.example.com", "shared"), ("press@claymoon.example.com", "side"), ("wholesale@claymoon.example.com", "side"),
    ("careers@claymoon.example.com", "wrong"), ("refunds@claymoon.example.com", "wrong"), ("privacy-team@claymoon.example.com", "wrong"), ("kim@claymoon.example.com", "unknown"),
    ("noreply@claymoon.example.com", "useless"), ("john.doe@claymoon.example.com", "useless"), ("you@mailinator.com", "useless"), ("hello@yourdomain.com", "useless"),
])  # fmt: skip
def test_who_reads_an_address(address, says):
    assert mailcheck.kind(address, "Mira Sample", "Clay & Moon") == says


@pytest.mark.parametrize(("said", "takes"), [
    ({"x.example.com": "x.example.com mail is handled by 10 mx.example.com."}, True), ({"x.example.com": "x.example.com mail is handled by 0 ."}, False),
    ({"x.example.com": "Host x.example.com not found: 3(NXDOMAIN)"}, False), ({("x.example.com", "MX"): "x.example.com has no MX record", ("x.example.com", "A"): "x.example.com has address 93.184.215.14"}, True),
    ({"x.example.com": "x.example.com has no MX record"}, False), ({}, None),
])  # fmt: skip
def test_does_a_domain_take_email(host, said, takes):
    host.update(said)
    assert mailcheck.takes_mail("x.example.com") is takes


def test_an_answer_is_remembered_and_only_read_before_sending(conn, host):
    host["dead.example.com"] = "Host dead.example.com not found: 3(NXDOMAIN)"
    assert mailcheck.known_bad(conn, "kim@dead.example.com") == "" and host["asked"] == [], "reading asks nobody"
    assert mailcheck.look(conn, "kim@dead.example.com") == mailcheck.known_bad(conn, "Mira@Dead.example.com") == "No email arrives at dead.example.com. Check the address."
    mailcheck.look(conn, "other@dead.example.com")
    assert len(host["asked"]) == 1
    del host["dead.example.com"]  # no internet now
    assert mailcheck.look(conn, "kim@dead.example.com", now=True), "without an answer the old one stays"
    host["dead.example.com"] = "dead.example.com mail is handled by 5 mx.example.com."
    assert mailcheck.look(conn, "kim@dead.example.com", now=True) == ""
    conn.execute("INSERT OR REPLACE INTO mail_domains VALUES ('old.example.com', 0, '2020-01-01T10:00:00+00:00')")
    assert mailcheck.known_bad(conn, "a@old.example.com") == "", "an old no says nothing about today"


def test_a_throwaway_address_is_refused_without_asking(conn, host):
    assert "throwaway" in mailcheck.look(conn, "a@mailinator.com", now=True) and "Nobody reads" in mailcheck.look(conn, "no-reply@x.example.com") and len(host["asked"]) == 1


def test_a_dead_domain_gets_no_email_and_no_yes(conn, me, brand, draft, host):
    host["claymoon.example.com"] = "Host claymoon.example.com not found: 3(NXDOMAIN)"
    assert mailcheck.waiting(conn) == 1
    with pytest.raises(approval.Refused, match="No email arrives at claymoon.example.com"):
        yes(conn, draft)
    assert "No email arrives" in " ".join(scout.standing(conn, scout._brand(conn, brand)))


def test_a_dead_address_is_not_saved_by_hand(page, conn, brand, host):  # noqa: F811
    host["gone.example.com"] = "Host gone.example.com not found: 3(NXDOMAIN)"
    page.press(f"/do/brands/{brand}/contact", referer=f"/brands/{brand}", contact_name="Mira Sample", contact_email="mira@gone.example.com")
    assert box(conn, brand)[2] == "mira@claymoon.example.com"


# The address and the name from the website -----------------------------------------------------------------------------


def test_the_founder_and_the_address_are_filled_in_with_their_page(conn, page):  # noqa: F811
    n = shop(conn)
    done = look(conn, n, f'<p>We make lamps.</p><a href="/about">About</a>{mailto("press@claymoon.example.com", "hello@claymoon.example.com")}', about="<p>Our studio was founded by Mira Sample in 2015.</p>")
    assert box(conn, n) == ("Mira Sample", "founder", "hello@claymoon.example.com", SITE)
    assert "saved as its address" in done["say"] and "The website names Mira Sample as founder" in done["say"]
    fact = db.one(conn, "SELECT * FROM facts WHERE kind='person'")
    assert fact["text"] == "Mira Sample, founder" and "founded by Mira Sample" in fact["quote"] and fact["source"] == f"{SITE}/about"
    text = page.get(f"/brands/{n}").text
    assert "The address stands in public on" in text and "press@claymoon.example.com" in text and "Use this name" not in text
    assert "Mira Sample, founder" not in "".join(f["text"] for f in writer._facts(conn, n)), "a person is no fact for a text"


def test_the_own_address_of_the_founder_comes_first(conn):
    n = shop(conn)
    look(conn, n, f"<p>Mira Sample, Founder</p>{mailto('hello@claymoon.example.com', 'mira@claymoon.example.com')}")
    assert box(conn, n)[:3] == ("Mira Sample", "founder", "mira@claymoon.example.com")


def test_what_you_typed_always_stays(conn):
    n = shop(conn, contact_name="Kim Other", contact_email="kim@claymoon.example.com")
    look(conn, n, f"<p>Mira Sample, Founder</p>{mailto('mira@claymoon.example.com')}")
    assert box(conn, n) == ("Kim Other", "", "kim@claymoon.example.com", "you")


def test_an_address_that_you_took_away_does_not_come_back(conn, page):  # noqa: F811
    n = shop(conn, contact_email="hello@claymoon.example.com")
    page.press(f"/do/brands/{n}/contact", referer=f"/brands/{n}", contact_name="", contact_email="")
    look(conn, n, mailto("hello@claymoon.example.com"))
    assert box(conn, n)[2:] == ("", "you")


@pytest.mark.parametrize("words", [
    mailto("press@claymoon.example.com"), mailto("careers@claymoon.example.com"), mailto("kim@claymoon.example.com"), mailto("hello@another.example.org"), mailto("your-name@claymoon.example.com"),
    '<a href="mailto:hello@claymoon.example.com">info@claymoon.example.com</a>',
    "<p>Write to Mira, she has an address at our domain.</p>",
])  # fmt: skip
def test_other_addresses_are_only_shown_and_none_is_made_up(conn, words):
    n = shop(conn)
    look(conn, n, f"<p>We make lamps from clay.</p><p>Mira Sample, Founder</p>{words}".replace("info@claymoon.example.com</a>", "info@claymoon.example.org</a>"))
    assert box(conn, n)[2:] == ("", "")


def test_an_address_that_gets_no_email_is_not_filled_in(conn, host):
    host["claymoon.example.com"] = "Host claymoon.example.com not found: 3(NXDOMAIN)"
    n = shop(conn)
    done = look(conn, n, mailto("hello@claymoon.example.com"))
    assert box(conn, n)[2] == "" and "Check it, then save it yourself" in done["say"]


def test_somebody_on_the_list_is_never_filled_in(conn):
    exclusions.add(person="Mira Sample", reason="No.")
    exclusions.add(email="hello@claymoon.example.com", reason="No.")
    n = scout.add_brand(conn, name="Fern Lane", website="https://fernlane.example.com")
    scout.look(conn, n, http=site({"/": html(f"<p>Mira Sample, Founder</p>{mailto('mira@fernlane.example.com')}")}))
    assert box(conn, n) == ("", "", "", "") and "Mira" not in str([tuple(f) for f in db.rows(conn, "SELECT text FROM facts WHERE kind='person'")])


def test_two_founders_are_a_question(conn, page):  # noqa: F811
    n = shop(conn)
    done = look(conn, n, f"<p>Founded by Mira Sample and Kim Testwood in our garage.</p>{mailto('hello@claymoon.example.com')}")
    assert box(conn, n)[:3] == ("", "", "hello@claymoon.example.com") and "Look if it is right" in done["say"]
    here, ids = f"/brands/{n}", {f["text"].split(",")[0]: f["id"] for f in db.rows(conn, "SELECT id, text FROM facts WHERE kind='person'")}
    text = page.get(here).text
    assert text.count("Use this name") == 4 or text.count(">Use this name<") == 2
    page.press(f"/do/facts/{ids['Kim Testwood']}/remove", referer=here)
    look(conn, n, "<p>Founded by Mira Sample and Kim Testwood in our garage.</p>")
    assert not db.scalar(conn, "SELECT active FROM facts WHERE id=?", ids["Kim Testwood"]), "a No is remembered"
    page.press(f"/do/brands/{n}/person", referer=here, fact=str(ids["Mira Sample"]))
    assert box(conn, n)[:2] == ("Mira Sample", "founder") and "Use this name" not in page.get(here).text


def test_a_deleted_person_does_not_come_back(conn, page):  # noqa: F811
    n, home = shop(conn), f"<p>Mira Sample, Founder</p>{mailto('mira@claymoon.example.com')}"
    look(conn, n, home)
    scout.forget_person(conn, n)
    look(conn, n, home)
    assert box(conn, n) == ("", "", "", "") and "Mira" not in str([tuple(f) for f in db.rows(conn, "SELECT * FROM facts")])
    page.press(f"/do/brands/{n}/contact", referer=f"/brands/{n}", contact_name="Kim Other", contact_email="kim@claymoon.example.com")
    assert not db.note(conn, f"no_person:{n}"), "a new person that you typed counts again"


def test_a_website_that_leads_to_another_domain_fills_nothing(conn):
    import httpx

    n = shop(conn)
    pages = lambda r: httpx.Response(404) if r.url.path == "/robots.txt" else httpx.Response(302, headers={"location": "https://bighouse.example.org/"}) if "claymoon" in r.url.host or r.headers["host"].startswith("claymoon") \
        else html(mailto("hello@bighouse.example.org"))  # fmt: skip
    scout.look(conn, n, http=httpx.MockTransport(pages), resolver=lambda host: ["93.184.215.14"])
    assert box(conn, n)[2] == ""


# Who leads the company -------------------------------------------------------------------------------------------------


def names(text, data=()):
    return [(p.name, p.role, p.clear) for p in people.leaders([scout.Sheet(SITE, text=text, data=list(data))], "Clay & Moon")]


@pytest.mark.parametrize(("text", "found"), [
    ("Clay & Moon was founded by Mira Sample.", [("Mira Sample", "founder", True)]), ("Mira Sample, Founder & CEO", [("Mira Sample", "founder & CEO", True)]),
    ("Founder: Mira Sample", [("Mira Sample", "founder", True)]), ("Our founder Mira Sample works at night.", [("Mira Sample", "founder", True)]),
    ("Mira Sample, former owner of the shop", []), ("The bridge was founded by Mira Sample.", [("Mira Sample", "founder", False)]),
    ("I love it. Mira Sample, founder of Fern Lane", []), ("Meet our founder Mira.", []), ("The Founder Story", []), ("Moon Lamp, director of light", []),
    ("Jane Doe, Founder", []), ("Clay Moon, Founder", []), ("Hand made by our team.", []),
])  # fmt: skip
def test_who_leads_the_company(text, found):
    assert names(text) == found


def test_names_from_the_data_of_the_page():
    ours = {"@type": "Organization", "name": "Clay & Moon", "founder": {"@type": "Person", "name": "Mira Sample"}}
    assert names("", [ours]) == [("Mira Sample", "founder", True)]
    assert names("", [ours | {"name": "Fern Lane"}]) == [("Mira Sample", "founder", False)]


# What customers say ----------------------------------------------------------------------------------------------------


def test_the_words_of_customers_are_kept_word_for_word(conn):
    n = shop(conn)
    data = {"@type": "Product", "name": "Moon Lamp", "review": [
        {"@type": "Review", "author": {"name": "Tilda Testwood"}, "reviewBody": "Nice. The Moon Lamp throws soft dots on the whole wall."},
        {"@type": "Review", "reviewBody": "It healed my sleep problems in one week."}, {"@type": "Review", "reviewBody": "Fast delivery and a cheap price for this."},
    ]}  # fmt: skip
    look(conn, n, f'<script type="application/ld+json">{json.dumps(data)}</script><p>We make lamps.</p><a href="/reviews">Reviews</a>',
         reviews='<div class="testimonial-card"><p>The clay feels warm in the hand.</p><p>Tilda Testwood</p></div><div itemprop="reviewBody">My daughter sleeps next to this little lamp.</div><p>We say so ourselves every single day.</p>')
    rows = db.rows(conn, "SELECT text, source FROM facts WHERE kind='quote' ORDER BY id")
    assert [tuple(r) for r in rows] == [
        ('A customer wrote about Moon Lamp: "The Moon Lamp throws soft dots on the whole wall."', SITE), ('A customer wrote: "The clay feels warm in the hand."', f"{SITE}/reviews"),
        ('A customer wrote: "My daughter sleeps next to this little lamp."', f"{SITE}/reviews"),
    ]  # fmt: skip


def test_a_quote_ends_where_its_box_ends():
    s = scout.read_page(SITE, '<ul><li class="review-text">One two three<li>Four</ul><span itemprop="reviewBody">Five <span>six</span> seven</span> eight')
    assert s.quotes == ["One two three", "Five six seven"]


def test_a_quote_can_carry_an_email(conn, me, brand):
    conn.execute("INSERT INTO facts(brand_id,kind,text,source,created_at) VALUES (?,'quote',?,?,'2030-01-01')", (brand, 'A customer wrote about Moon Lamp: "The lamp throws soft dots on the whole wall."', SITE))
    body = db.scalar(conn, "SELECT body FROM drafts WHERE id=?", writer.write_first(conn, brand))
    assert "throws soft dots on the whole wall" in body
