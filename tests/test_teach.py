from __future__ import annotations

import html
import json
import re
from dataclasses import asdict, fields, replace
from pathlib import Path

import pytest
from conftest import ME
from test_app import BAD, Page, jobs_end  # noqa: F401

from brain import agent, approval, choice, db, exclusions, onboard, paths, profile, teach
from brain import app as web_app

TYPED = {
    "company": {"brand_name": "Paper Kite Films"},
    "sells": {"sells": "Short films for shops."},
    "area": {"service_area": "All of Spain."},
    "languages": {"languages": "English and Spanish."},
    "links": {"website": "https://kite.example.com", "social_links": "https://social.example.com/kite\nhttps://photos.example.com/kite"},
    "offer": {"offer": "We plan and edit one short film."},
    "buyers": {"target_client": "Small shops that sell lamps."},
    "skip": {"skip_clients": "Big chains\nCar makers"},
    "problem": {"problem": "They have no time to make films."},
    "why": {"why_us": "One small team does all the work."},
    "proof": {"proof": "We made 12 films for a test shop.\nWe work in a small team."},
    "price": {"price_range": "I say the sum after a call.", "price_never": "day rate\nbulk deal"},
    "voice": {"voice": "Calm and sure."},
    "words": {"words_use": "handmade\nsmall team", "banned_words": "viral"},
    "rules": {"rules": "Never say that we used the product."},
    "sign": {"owner_name": "Kim Sample", "sign_off": "Best,\nKim"},
    "competitors": {"competitors": "Example Films\nSample Video House"},
    "objections": {"objections": "We have no time = We do the rest.\nMaybe later = That is fine."},
    "faqs": {"faqs": "Do you write the script? = Yes, and you read it first."},
    "call": {"call_to_action": "Can we do a short call this week?", "minutes": "30", "booking_link": "https://kite.example.com/call"},
    "contact": {"contact_rules": "Never write to schools.", "never_brands": "Paper Moon Candles", "never_people": "Kim Example"},
    "approval": {"approval_rules": "Delivery dates\nTest films"},
}
OPTIONAL = [q.name for q in teach.QUESTIONS if not q.needed]
NOT_ASKED = {"price_words", "words_min", "words_max", "followup_days", "accounts", "opens", "closes", "weekdays", "daily_total", "nothing_for", "meet", "size_min", "size_max", "size_currency", "size_small", "size_big", "size_unknown", "look_first", "own_subject", "own_email", "own_followup", "own_last", "own_message", "messages_per_day"}


@pytest.fixture
def me(me):
    """Here nobody said yet that the do-not-contact list is empty on purpose."""
    return profile.save(replace(me, nothing_for=[]))


def listed():
    return len(exclusions.read())


def words_of(q):
    return [q.ask, q.say, q.short, q.why, q.after, q.group, q.example, *(x for b in q.boxes for x in (b.label, b.hint, b.must, *b.chips))]


# The questions


def test_every_answer_of_the_owner_has_a_question():
    asked = [f for q in teach.QUESTIONS for f in q.fields]
    assert len(asked) == len(set(asked)) and set(asked) == {f.name for f in fields(profile.Profile)} - NOT_ASKED
    assert teach.NAMES == tuple(TYPED) and list(teach.BY_NAME) == list(TYPED)
    assert {f for q in teach.QUESTIONS if q.needed for f in q.fields} >= set(profile.NEEDED)


def test_every_question_has_an_example_a_reason_and_plain_words():
    for q in teach.QUESTIONS:
        assert q.example and q.why and q.after and set(q.used_by) <= {"Scout", "Writer", "Auditor", "Sender", "Meet"} and q.used_by
        assert not re.search(r"[\u2012-\u2015]", " ".join(words_of(q))), q.name
        assert all(b.must for b in q.boxes if b.name in profile.NEEDED) and {b.name for b in q.boxes} == set(TYPED[q.name])
    files = [Path(teach.__file__), *(Path(teach.__file__).parent / "templates").glob("ask*.html")]
    assert len(files) == 3 and not any(re.search(r"[\u2012-\u2015]", f.read_text()) for f in files)


# How far you are


def test_an_older_settings_file_counts_and_the_next_question_is_really_open(home):
    paths.settings().write_text(json.dumps(ME | {"nothing_for": []}))
    s = teach.state(profile.load(), 0)
    done = {r["name"] for g in s["groups"] for r in g["rows"] if r["done"]}
    assert done == {"company", "links", "offer", "buyers", "proof", "voice", "rules", "sign", "call"} and s["next"] == "sells"
    assert s["done"] == 9 and s["percent"] == 900 // len(teach.NAMES) and [r["name"] for r in s["missing"]][0] == "sells"


def test_an_empty_brain_and_the_example_words_are_not_done(home):
    s = teach.state(profile.load(), 0)
    assert s["percent"] == s["done"] == 0 and s["next"] == "company" and len(s["missing"]) == s["total"]
    p = profile.make({k: profile.EXAMPLE[k] for k in ("brand_name", "owner_name", "offer")})
    assert teach.state(p, 0)["done"] == 0


def test_names_on_the_list_count_as_an_answer(me):
    rows = {r["name"]: r for g in teach.state(me, 2)["groups"] for r in g["rows"]}
    assert rows["contact"]["done"] and "2 on your" in rows["contact"]["text"]


def test_a_hundred_percent_comes_only_with_the_last_answer(conn):
    for n, (name, typed) in enumerate(TYPED.items(), 1):
        teach.save(conn, name, typed)
        s = teach.state(profile.load(), listed())
        assert s["done"] == n and (s["percent"] == 100) == (n == len(TYPED)) and s["next"] == (teach.NAMES[n] if n < len(TYPED) else "")


# Saving


@pytest.mark.parametrize("name", teach.NAMES)
def test_each_answer_is_saved_and_comes_back(conn, me, name):
    before = asdict(me)
    said = teach.save(conn, name, TYPED[name])
    now, want = profile.load(), dict(TYPED[name]) | dict.fromkeys(set(TYPED[name]) & {"never_brands", "never_people"}, "")
    assert teach.values(now, name) == want and said and "{" not in said
    others = set(before) - set(teach.BY_NAME[name].fields) - ({"meet"} if name == "call" else set())
    assert all(asdict(now)[k] == before[k] for k in others)


def test_the_call_question_keeps_the_other_call_options(conn, me):
    p = profile.load()
    p.meet = profile.Meet(types=["sales", "followup"], mode="phone", buffer=30, joins="Kim", agenda=["Why now?"], template="blank", followup=False)
    profile.save(p)
    old = asdict(profile.load().meet)
    teach.save(conn, "call", {"call_to_action": "Can we talk?", "minutes": "45", "booking_link": "kite.example.com/call"})
    new = asdict(profile.load().meet)
    assert new == old | {"minutes": old["minutes"] | {"sales": 45}, "booking_link": "https://kite.example.com/call"}


@pytest.mark.parametrize("name, typed, words", [
    ("company", {"brand_name": " "}, "name of your company"), ("company", {"brand_name": "Example Studio"}, "only our example"),
    ("company", {"brand_name": 'A "B"'}, "one short line"), ("sign", {"owner_name": "", "sign_off": "Best"}, "your name"),
    ("offer", {"offer": profile.EXAMPLE["offer"]}, "only our example"), ("sells", {"sells": "x" * 2001}, "too long"),
    ("rules", {"rules": "a\n" * 51}, "too long"), ("links", {"website": "https://new.example.com", "social_links": "not a link"}, "not a web link"),
    ("links", {"website": "no site", "social_links": ""}, "Write your website"),
    ("call", {"call_to_action": "New?", "minutes": "30", "booking_link": "javascript:alert(1)"}, "not a web link"),
    ("call", {"call_to_action": "New?", "minutes": "17", "booking_link": ""}, "length of a call"),
    ("contact", {"contact_rules": "New rule", "never_brands": "Good Name", "never_people": "One, Two"}, "without a comma"),
    ("contact", {"contact_rules": "a\n" * 51, "never_brands": "Good Name", "never_people": ""}, "too long"),
    ("nope", {}, "no such question"),
])  # fmt: skip
def test_a_wrong_answer_changes_nothing_at_all(conn, me, name, typed, words):
    before = paths.settings().read_bytes(), paths.exclusions().read_bytes()
    with pytest.raises(ValueError, match=words):
        teach.save(conn, name, typed)
    assert (paths.settings().read_bytes(), paths.exclusions().read_bytes()) == before


def test_an_emptied_answer_is_gone(conn, me):
    assert teach.save(conn, "proof", {"proof": " "}) == teach.GONE
    assert profile.load().proof == [] and teach.save(conn, "proof", {"proof": ""}) == teach.NO_ANSWER


@pytest.mark.parametrize("name", OPTIONAL)
def test_nothing_to_add_counts_until_there_is_an_answer(conn, home, name):
    before = asdict(profile.load())
    teach.nothing(name)
    teach.nothing(name)
    p = profile.load()
    assert asdict(p) == before | {"nothing_for": [name]}
    row = next(r for g in teach.state(p, 0)["groups"] for r in g["rows"] if r["name"] == name)
    assert row["done"] and row["none"] and "nothing to add" in str(teach.learned(p, 0))
    teach.save(conn, name, TYPED[name])
    assert profile.load().nothing_for == []
    with pytest.raises(ValueError, match="answer already"):
        teach.nothing(name)


@pytest.mark.parametrize("name", [q.name for q in teach.QUESTIONS if q.needed])
def test_a_needed_question_cannot_be_nothing(me, name):
    with pytest.raises(ValueError, match="needs this answer"):
        teach.nothing(name)


def test_names_on_the_list_are_an_answer_already(conn, me):
    teach.save(conn, "contact", {"never_brands": "Paper Moon Candles"})
    with pytest.raises(ValueError, match="answer already"):
        teach.nothing("contact")


# What it knows


def test_the_summary_tells_every_answer(conn):
    for name, typed in TYPED.items():
        teach.save(conn, name, typed)
    rows = {r["name"]: r for g in teach.learned(profile.load(), listed()) for r in g["rows"]}
    assert tuple(rows) == teach.NAMES
    for name, typed in TYPED.items():
        text = rows[name]["text"].casefold()
        for box, value in typed.items():
            if box not in ("never_brands", "never_people"):
                assert all(part.strip().rstrip(".").casefold() in text for part in re.split(r"[\n=]", value)), (name, box)
    assert rows["sells"]["text"] == "Paper Kite Films sells short films for shops."
    assert "You never want these words: viral." in rows["words"]["text"] and "The first call takes 30 minutes." in rows["call"]["text"]
    assert f"{listed()} names are on your do-not-contact list" in rows["contact"]["text"] and "every price and discount" in rows["approval"]["text"]


@pytest.mark.parametrize("sells, text", [
    ("We sell films", "What you sell: We sell films."), ("Instagram ads", "Paper Boat Films sells Instagram ads."), ("Films\nPhotos", "What you sell:\nFilms\nPhotos"),
])  # fmt: skip
def test_the_sentence_fits_the_way_you_wrote(me, sells, text):
    p = profile.make(ME | {"sells": sells})
    assert teach.learned(p, 0)[0]["rows"][1]["text"] == text


def test_what_is_always_yours_stands_there_from_the_start(home):
    assert [r["name"] for g in teach.learned(profile.load(), 0) for r in g["rows"]] == ["approval"]


# The pages


@pytest.fixture
def page(me):
    return Page()


def go(page, name, how="next", came="", **typed):
    return page.press(f"/do/ask/questions/{name}", referer=f"/ask/questions/{name}", **{"go": how, "from": came}, **typed)


def test_the_overview_shows_how_far_you_are(page, me):
    got = page.get("/ask").text
    assert got.count("<h1") == 1 and "Ask your Brain</h1>" in got and f"{teach.state(me, listed())['done']} of 22 questions answered" in got
    assert 'href="/ask/questions/sells"' in got and "Answer the next question" in got and "See what is still missing" in got
    assert all(f'href="/ask/questions/{n}?from=ask"' in got for n in teach.NAMES)


@pytest.mark.parametrize("name", teach.NAMES)
def test_each_question_is_one_page_with_its_example_and_the_old_answer(page, conn, name):
    teach.save(conn, name, TYPED[name])
    q, got = teach.BY_NAME[name], page.get(f"/ask/questions/{name}").text
    assert got.count("<h1") == 1 and html.escape(q.ask, quote=False) in html.unescape(got) and "Example answer" in got
    assert q.example in html.unescape(got) and f"Question {teach.NAMES.index(name) + 1} of {len(teach.NAMES)}" in got
    for box, value in teach.values(profile.load(), name).items():
        assert f'<label for="{box}">' in got and f'name="{box}"' in got and value in html.unescape(got)
    assert not re.search(r"<script(?! src=)| style=|[\u2012-\u2015]", got)


@pytest.mark.parametrize("n", range(len(teach.NAMES)))
def test_next_saves_and_opens_the_next_open_question(page, n):
    name = teach.NAMES[n]
    got = go(page, name, **TYPED[name])
    still = [r["name"] for r in teach.state(profile.load(), 0)["missing"] if teach.NAMES.index(r["name"]) > n]
    assert got.url.path == (f"/ask/questions/{still[0]}" if still else "/ask")
    assert teach.values(profile.load(), name).items() >= {k: v for k, v in TYPED[name].items() if not k.startswith("never_")}.items()


def test_skip_and_back_save_nothing(page):
    before = paths.settings().read_bytes()
    assert go(page, "voice", "skip", voice="Loud").url.path == "/ask/questions/words"
    assert go(page, "voice", "back", voice="Loud").url.path == "/ask/questions/price"
    assert go(page, "company", "back").url.path == "/ask"
    assert paths.settings().read_bytes() == before


def test_nothing_to_add_is_offered_only_where_it_fits(page):
    assert "Nothing to add</button>" in page.get("/ask/questions/area").text
    assert not any("Nothing to add</button>" in page.get(f"/ask/questions/{n}").text for n in ("voice", "proof"))
    assert go(page, "area", "none").url.path == "/ask/questions/languages" and profile.load().nothing_for == ["area"]


def test_a_refused_answer_stays_in_the_box(page):
    long = "Films " + "x" * 2100
    got = go(page, "sells", sells=long)
    assert got.url.path == "/ask/questions/sells" and "too long" in got.text and long in got.text and profile.load().sells == ""
    got = go(page, "contact", came="ask", contact_rules="Never write to schools.", never_brands="One, Two", never_people="Kim Example")
    assert "without a comma" in got.text and "One, Two" in got.text and "Kim Example" in got.text and "Never write to schools." in got.text
    assert 'name="from" value="ask"' in got.text and profile.load().contact_rules == []


def test_a_change_goes_back_to_where_you_came_from(page):
    assert ">Save</button>" in page.get("/ask/questions/voice?from=ask").text
    got = go(page, "voice", came="ask", voice="Calm and sure.")
    assert got.url.path == "/ask" and "Calm and sure." in got.text
    assert go(page, "voice", "back", came="ask").url.path == "/ask"
    back = page.press("/do/ask/questions/voice", follow=False, go="back", **{"from": "ask"}).headers["location"]
    assert back == "/ask#knows"


def test_your_words_are_never_code(page):
    go(page, "sells", sells=BAD)
    go(page, "competitors", competitors=BAD)
    for path in ("/ask", "/ask/questions/sells", "/ask/questions/competitors", "/ask?try=1"):
        got = page.get(path).text
        assert BAD not in got and (html.escape(BAD) in got or "try" in path)


def test_the_sample_is_only_a_sample(page, conn):
    assert "SAMPLE." not in page.get("/ask").text
    got = page.get("/ask?try=1").text
    assert "SAMPLE. Nothing is sent and nothing is saved." in got and "an invented shop" in got and "short films for small shops" in got
    assert db.scalar(conn, "SELECT count(*) FROM drafts") == db.scalar(conn, "SELECT count(*) FROM brands") == 0


def test_without_an_offer_the_sample_says_what_is_needed(home):
    got = Page().get("/ask?try=1").text
    assert "There is no line yet" in got and 'href="/ask/questions/offer?from=ask"' in got


def test_everything_is_there_after_a_restart(page):
    for name, typed in TYPED.items():
        go(page, name, **typed)
    later = Page()
    assert "22 of 22 questions answered" in later.get("/ask").text
    got = html.unescape(later.get("/ask").text)
    assert "Paper Kite Films sells short films for shops." in got and "You answered every question." in got
    assert "Yes, and you read it first." in later.get("/ask/questions/faqs").text


# The old addresses, and the name that is gone


@pytest.mark.parametrize("old, new", [
    ("/teach", "/ask"), ("/teach/learned", "/ask#knows"), ("/teach/learned?try=1", "/ask?try=1#knows"), ("/teach/nope", "/ask"), ("/teach/..%2Fsetup", None),
    *((f"/teach/{n}", f"/ask/questions/{n}") for n in teach.NAMES), ("/teach/offer?from=learned", "/ask/questions/offer?from=learned"),
])  # fmt: skip
def test_an_old_address_finds_its_new_place(page, old, new):
    got = page.get(old, follow_redirects=False)
    if new is None:
        assert got.status_code == 404
        return
    assert got.status_code == 302 and got.headers["location"] == new and page.get(old).status_code == 200


def test_an_old_link_back_still_saves_and_goes_to_ask(page):
    assert 'name="from" value="ask"' in page.get("/teach/voice?from=overview").text


def test_the_pages_in_the_side_are_these(page):
    side = re.search(r"<nav.*?</nav>", page.get("/").text, re.S)[0]
    assert re.findall(r'<a href="([^"]+)"', side) == ["/", "/scout", "/writer", "/ask"]
    assert [label for _, label, _ in web_app.NAV] == ["Home", "Brands", "Messages", "Ask Brain"]
    here = lambda path: re.findall(r'<a (?:class="settings" )?href="([^"]+)" aria-current="page">', page.get(path).text)
    assert here("/ask") == here("/ask/questions/offer") == here("/teach") == ["/ask"] and here("/meet") == ["/meet"]


def seen_words(text):
    """What a person sees, also what a screen reader says and what stands in an empty box."""
    said = re.findall(r'(?:aria-label|placeholder|title|data-ask)="([^"]*)"', text)
    return html.unescape(" ".join([re.sub(r"<[^>]+>", " ", re.sub(r"<(script|style).*?</\1>", " ", text, flags=re.S)), *said]))


def test_no_page_names_the_old_feature(page, conn, brand, draft):
    """The words "Teach it now" stand only on Ask your Brain, where you do it."""
    early = Page()
    paths_ = ["/", "/live", "/scout", f"/brands/{brand}", "/writer", "/sender", "/auditor", "/meet", f"/meet?brand={brand}", "/meet/options", "/ask", "/ask?q=offer",
              "/ask?q=giraffe", "/connect", "/setup", "/welcome/ready", "/ask?try=1", *(f"/ask/questions/{n}" for n in teach.NAMES), *(f"/welcome/{s.name}" for s in onboard.STEPS)]  # fmt: skip
    for path in paths_:
        got = page.get(path)
        said = seen_words(got.text).replace("Teach it now.", "") if path.startswith("/ask?q") else seen_words(got.text)
        assert got.status_code == 200 and not re.search(r"teach|taught|Ask the Brain|What your Brain learned", said, re.I), path
        assert "/teach" not in got.text and not re.search(r"[\u2012-\u2015]", said), path
    profile.save(profile.Profile())
    db.note(conn, onboard.NOTE, "")
    for path in ("/welcome", "/ask", "/ask/questions/company"):
        got = early.get(path)
        assert got.url.path == path and not re.search(r"teach|taught", seen_words(got.text), re.I) and "/teach" not in got.text


def test_no_word_for_agents_and_no_program_text_names_the_old_feature(conn, me):
    root = Path(teach.__file__).parent
    choice.save(way="claude")
    approval.agent_wrote(conn, "Claude", "offer")
    said = [agent.do("status", {}, "Claude"), agent.do("questions", {}, "Claude"), *(agent.do("question", {"name": n}, "Claude") for n in teach.NAMES),
            agent.do("answer", {"question": "why", "boxes": {"why_us": "One team."}}, "Claude")]  # fmt: skip
    assert all(x["ok"] for x in said) and "on the page Ask your Brain" in json.dumps(said[0]) and "on the page Ask your Brain" in said[-1]["say"]
    assert not re.search(r"\bteach|taught|What your Brain learned", json.dumps(said) + (root.parents[1] / "connect/commands.json").read_text(), re.I)
    for file in [*root.glob("*.py"), *(root / "templates").glob("*.html"), *(root / "static").glob("*.*")]:
        assert not re.search(r"Teach (?:your Brain(?! the answer</a>)|question|percent|the Brain|and Meet)|from Teach|a Teach|What your Brain learned|Ask the Brain", file.read_text()), file.name


# One clear next step


def mains(text):
    body = text[text.index("<main") :]
    return [seen_words(x).strip() for x in re.findall(r'<(?:button|a)[^>]*class="(?:button )?main"[^>]*>(.*?)</', body)]


def test_the_page_has_one_main_button_that_fits(page, conn):
    assert mains(page.get("/ask").text) == ["Answer the next question"]
    assert mains(page.get("/ask?q=films").text) == ["Ask"] and mains(page.get("/ask?q=giraffe").text) == ["Save the answer"]
    approval.agent_wrote(conn, "Claude", "offer")
    assert mains(page.get("/ask").text) == mains(page.get("/ask?q=giraffe").text) == ["I read them, they are right"]
    db.note(conn, approval.AGENT_WROTE, "")
    for name, typed in TYPED.items():
        teach.save(conn, name, typed)
    assert mains(page.get("/ask").text) == ["Ask"]
    profile.save(profile.Profile())
    for row in exclusions.read():
        onboard.drop_never(row)
    assert mains(page.get("/ask").text) == ["Answer the first question"]


def test_long_lists_are_closed_and_an_unread_answer_is_not(page, conn):
    closed = page.get("/ask").text
    assert all(f'<details id="{n}">' in closed for n in ("answers", "missing", "try", "note"))
    approval.agent_wrote(conn, "Claude", "offer", "We film.")
    text = page.get("/ask").text
    box = re.search(r'<section class="card" id="unread">.*?</section>', text, re.S)[0]
    assert "In a first email you offer: We plan and edit short films" in box and "Before:" in box and "We film." in box and "details" not in box


def test_an_unknown_question_is_not_found(page):
    assert page.get("/ask/questions/nope").status_code == 404 and page.press("/do/ask/questions/nope", go="next").status_code == 404
