"""Ask your Brain knows your answers and your notes, takes a new answer in plain words, and what is private stays on this Mac."""

from __future__ import annotations

import html as web
import json
import re

import pytest
from ai import fake, ready
from conftest import ME
from test_app import Page, alone, jobs_end  # noqa: F401

from brain import (
    agent,
    answers,
    approval,
    auditor,
    call,
    choice,
    db,
    exclusions,
    lanes,
    meet,
    memory,
    onboard,
    paths,
    profile,
    replies,
    teach,
    writer,
)

BAD = "<script>alert(1)</script>"
TAUGHT = ME | {
    "why_us": "One small zebra team does it all.", "price_range": "Secretrange 700 to 900", "price_never": ["bulk deal"],
    "faqs": ["Do you write the script? = Yes, in 2 drafts."], "contact_rules": ["Never write to schools."], "service_area": "All of Narnia.",
}  # fmt: skip
found = lambda q, **more: [(f["title"], f["private"], f["to"]) for f in memory.find(q, **more)]


@pytest.fixture
def me(home):
    return profile.save(profile.make(TAUGHT))


@pytest.fixture
def page(me):
    return Page()


def note(name, text):
    (paths.knowledge() / name).write_text(text, encoding="utf-8")


# The search


def test_each_answer_is_found_under_its_own_title(me):
    assert found("zebra") == [("Your answer: Why you", False, "/ask/questions/why")]
    assert memory.find("zebra")[0]["text"] == "Why us: One small zebra team does it all."
    assert found("What is our offer?")[0] == ("Your answer: Your offer", False, "/ask/questions/offer")
    assert found("script drafts")[0][2] == "/ask/questions/faqs" and found("narnia")[0][2] == "/ask/questions/area"


def test_every_question_can_be_found(home):
    """One word that stands nowhere else in each box, also in the ones that come later."""
    own = {b.name: f"Zq{n}word" for n, b in enumerate(b for q in teach.QUESTIONS for b in q.boxes) if b.name not in ("minutes", *teach._NAMES)}
    links = {"website": "https://zqsite.example.com", "social_links": "https://zqsocial.example.com", "booking_link": "https://zqbook.example.com"}
    given = own | links
    book = given.pop("booking_link")
    profile.save(profile.make(given | {"meet": {"booking_link": book}}))
    words = own | {"website": "zqsite", "social_links": "zqsocial", "booking_link": "zqbook"}
    exclusions.add(person="Zqperson Sample")
    for q in teach.QUESTIONS:
        for b in q.boxes:
            if b.name in words:
                assert (f"Your answer: {q.short}", b.name == "price_range", f"/ask/questions/{q.name}") in found(words[b.name]), b.name
    assert found("zqperson") == [("Your answer: Do not contact", True, "/ask/questions/contact")]
    assert len(teach.QUESTIONS) == 22


def test_an_answer_that_changed_a_second_ago_is_right(me):
    assert found("zebra")
    onboard.change(why_us="One small tiger team.")
    assert not found("zebra") and found("tiger")
    onboard.change(why_us="")
    assert not found("tiger")
    exclusions.add(person="Kim Sample")
    assert found("Kim")
    onboard.drop_never({"brand": "", "instagram": "", "domain": "", "email": "", "person": "Kim Sample", "reason": ""})
    assert not found("Kim")


def test_the_search_file_never_keeps_an_answer(me, home):
    exclusions.add(person="Kim Placeholder")
    note("a.md", "Zebra cups.")
    assert found("Placeholder") and found("Secretrange") and len(found("zebra")) == 2
    raw = b"".join(f.read_bytes() for f in home.glob("memory.db*"))
    assert b"Zebra cups" in raw and not [w for w in (b"Placeholder", b"Secretrange", b"zebra team") if w in raw]


def test_notes_and_answers_are_ranked_together(me):
    note("open.md", "# Zebra\n\nZebra, zebra and zebra again.")
    note("far.md", "# Cups\n\n" + "Many other words stand in this long note about cups. " * 12 + "One zebra.")
    assert [f["file"] or f["to"] for f in memory.find("zebra")] == ["open.md", "/ask/questions/why", "far.md"]


def test_the_words_of_the_invented_studio_are_no_answer(home):
    profile.save(profile.make(profile.EXAMPLE))
    assert answers.pieces() == []
    profile.save(profile.make(ME | {k: v for k, v in profile.EXAMPLE.items() if k in ("sells", "proof", "faqs", "price_range", "voice")}))
    assert {p["title"] for p in answers.pieces()} & {"What you sell", "Proof", "Common questions", "Prices", "Voice"} == set()
    ready_words = teach.BY_NAME["languages"].boxes[0].chips[1]
    assert ready_words == profile.EXAMPLE["languages"]
    profile.save(profile.make(ME | {"languages": ready_words}))  # you clicked it, so it is yours
    assert found("Spanish") == [("Your answer: Languages", False, "/ask/questions/languages")]


def test_nothing_is_there_before_the_first_answer(home):
    assert answers.pieces() == [] and memory.find("minutes call offer") == []


def test_settings_or_a_list_that_cannot_be_read_do_not_break_the_search(me):
    note("a.md", "Zebra cups.")
    paths.exclusions().write_text("nonsense\n")
    assert len(found("zebra")) == 2
    paths.settings().write_text("{")
    assert [f["file"] for f in memory.find("zebra")] == ["a.md"]


def test_no_name_on_the_list_is_cut_in_two(me):
    for n in range(80):
        exclusions.add(person=f"Kim Sample{n:03}", reason="A friend of ours")
    texts = [f["text"] for f in memory.find("friend", 50)]
    assert len(texts) > 2
    for n in range(80):
        assert sum(f"Kim Sample{n:03}, A friend of ours" in t for t in texts) == 1


# What is private


def ask(q, monkeypatch=None):
    """(the short answer, everything that an AI saw)"""
    hits = memory.find(q)
    ids = [f["id"] for f in hits]
    http, seen = fake(ask={"claims": [{"text": "It is so.", "chunk_ids": ids[:1]}], "injection_suspected": False})
    return memory.answer(q, hits, http=http), "\n".join(p for _, p in seen)


@pytest.mark.parametrize("q", ["What is our price range?", "Secretrange", "What are our prices?", "price", "Kim Placeholder", "Did we write to Kim Placeholder about films?",
                               "Who is on my do not contact list?", "contact", "oldmill.example.com"])  # fmt: skip
def test_a_private_answer_and_its_question_never_go_to_an_ai(me, q):
    ready()
    exclusions.add(person="Kim Placeholder")
    exclusions.add(brand="Old Mill", domain="oldmill.example.com")
    note("films.md", "# Films\n\nWe write about films, and films are our work.")
    assert memory.find(q) and ask(q) == ([], "")


def test_a_private_part_never_goes_along_with_an_open_question(me):
    ready()
    exclusions.add(brand="Zebra Placeholder")
    note("prices.md", "# Zebra prices\n\nZebra zebra zebra.")
    onboard.change(price_range="Secretrange zebra", why_us="Zebra zebra zebra team.")
    hits = memory.find("zebra")
    assert sum(f["private"] for f in hits) == 2 and not hits[0]["private"]
    said, seen = ask("zebra")
    assert said and "zebra" in seen.lower() and "Secretrange" not in seen and "Placeholder" not in seen


def test_a_list_that_cannot_be_read_sends_nothing(me):
    ready()
    paths.exclusions().write_text("nonsense\n")
    assert memory.find("zebra") and ask("zebra") == ([], "")


def test_the_short_answer_cites_an_answer_like_a_note(me):
    ready()
    said, seen = ask("zebra")
    assert [(f["title"], f["to"]) for f in said[0]["from"]] == [("Your answer: Why you", "/ask/questions/why")]
    assert "Your answer: Why you: Why us: One small zebra team does it all." in seen


# The command for agents


def test_the_command_notes_shows_only_notes(conn, me):
    choice.save(way="claude")
    exclusions.add(person="Zebra Placeholder")
    onboard.change(price_range="Secretrange zebra")
    nothing = agent.do("notes", {"find": "zebra"}, "Claude")
    assert nothing["notes"] == [] and nothing == agent.do("notes", {"find": "giraffe"}, "Claude")  # not even a hint
    note("a.md", "# Cups\n\nZebra cups.")
    got = agent.do("notes", {"find": "zebra"}, "Claude")
    assert got["notes"] == [{"title": "Cups", "text": "Zebra cups."}]
    assert not [w for w in ("Secretrange", "Placeholder", "team", "Your answer") if w in json.dumps(got)]


# The page


def test_the_page_says_what_it_searches_and_links_to_the_question(page):
    html = page.get("/ask?q=zebra").text
    assert "Your Brain looks in your answers and notes on this Mac. When it does not know something, you tell it here." in html
    assert "Your answer: Why you" in html and 'href="/ask/questions/why?from=ask"' in html and page.get("/ask/questions/why?from=ask").status_code == 200
    assert "private, stays on this Mac" not in html and "private, stays on this Mac" in page.get("/ask?q=secretrange").text


def test_each_sentence_shows_its_sources_by_name(page, monkeypatch):
    note("cups.md", f"# Cups {BAD}\n\nZebra cups.")
    pick = lambda q, hits: [{"text": "One.", "from": hits[:1]}, {"text": f"Two. {BAD}", "from": hits}]
    monkeypatch.setattr(memory, "answer", pick)
    html = page.press("/do/answer", referer="/ask", q="zebra").text
    short = re.search(r"Short answer</h2>(.*?)</section>", html, re.S)[1]
    one, two = short.split("Two.")
    assert BAD not in html and one.count("From:") == two.count("From:") == 1
    assert ("cups.md" in one) != ("Your answer: Why you" in one)
    assert "(cups.md)" in two and 'href="/ask/questions/why?from=ask">Your answer: Why you</a>' in two


def test_the_page_says_why_there_is_no_short_answer(page, monkeypatch):
    ready()
    monkeypatch.setattr(lanes, "ask", lambda *a, **k: pytest.fail("This question is private."))
    assert "your question is private and stays on this Mac" in page.press("/do/answer", referer="/ask", q="secretrange").text


# Names from the do-not-contact list, and the price range


def test_a_note_that_names_somebody_from_the_list_never_goes_along(me):
    ready()
    exclusions.add(brand="Fern Lane")
    exclusions.add(person="Tilda Quill")
    note("a.md", "# Films\n\nA short product film takes two weeks. Tilda Quill of Fern Lane was not happy with the last film.")
    q = "How long takes a short product film?"
    assert found(q)[0] == ("Films", False, "") and ask(q)[1].count("Tilda") == 0
    note("b.md", "# Time\n\nA short product film takes nine days.")
    said, seen = ask(q)
    assert "nine days" in seen and not [w for w in ("Tilda", "Quill", "Fern") if w in seen]
    assert "Tilda Quill" in memory.find(q)[0]["text"] + memory.find(q)[1]["text"], "you still see your own note"


def test_when_every_note_names_somebody_nothing_is_asked(page):
    ready()
    exclusions.add(person="Tilda Quill")
    note("a.md", "# Lamps\n\nTilda Quill likes purple lamps.")
    assert len(memory.find("purple lamps")) == 1 and ask("purple lamps") == ([], "")
    html = page.get("/ask?q=purple+lamps").text
    assert "Tilda Quill likes purple lamps." in html and "Write a short answer with AI" not in html


@pytest.mark.parametrize("q, stays", [
    ("Would 8700 be too much for a short product film?", True), ("Is 4300 to 8700 too much for a film?", True), ("Would 8.7k be too much for a film?", True),
    ("Would 4300 be fine for a film?", True), ("Is a film of 12 minutes too long?", False),
])  # fmt: skip
def test_a_question_with_a_number_of_the_price_range_stays_here(me, q, stays):
    ready()
    onboard.change(price_range="Between 4,300 and 8,700 euros for one film.")
    note("a.md", "# Short product film\n\nA short product film for a shop. A film is too much work for one day, and too long is not good.")
    assert not memory.find(q)[0]["private"] and (ask(q)[1] == "") == stays


def test_the_page_offers_no_ai_when_the_question_stays_here(page):
    button, stays = "Write a short answer with AI", "This question stays on this Mac, so no AI answers it."
    html = page.get("/ask?q=secretrange").text
    assert stays in html and button not in html and "This sends your question" not in html
    html = page.get("/ask?q=zebra").text
    assert stays not in html and button in html and "This sends your question" in html
    paths.exclusions().write_text("nonsense\n")
    html = page.get("/ask?q=zebra").text
    assert stays in html and button not in html


def test_each_common_question_is_found_alone(me):
    """So one name from the list, or one long list, does not take the other answers along."""
    onboard.change(faqs=["Do you film cups? = Yes, a = b.", "Who films? = Kim Placeholder does.", "A line alone"], objections=["No time for cups = We do the rest."])
    exclusions.add(person="Kim Placeholder")
    got = {f["text"]: f["to"] for f in memory.find("cups")}
    assert got == {"Do you film cups?\nYes, a = b.": "/ask/questions/faqs", "No time for cups\nWe do the rest.": "/ask/questions/objections"}
    ready()
    said, seen = ask("Who films cups?")
    assert said and "Do you film cups?" in seen and "Placeholder" not in seen


# Telling it what it does not know


NEW = {"question": "Do you travel by train?", "answer": "Yes, with a small bag."}


def tell(page, **typed):
    return page.press("/do/ask/answer", referer="/ask", **typed)


def test_what_it_does_not_know_can_be_told_in_plain_words(page, conn, brand):
    html = page.get("/ask?q=Do+you+travel+by+train%3F").text
    assert "Your Brain does not know this yet. Teach it now." in html and '<details class="card" id="tell" open>' in html
    assert 'name="question" value="Do you travel by train?"' in html and "Only for me, never show it to an AI" in html
    got = tell(page, **NEW)
    assert got.url.path == "/ask" and got.url.params["q"] == NEW["question"] and "Saved. The Writer, Meet and this page can use this answer" in got.text
    assert "Your answer: Common questions" in got.text and "Yes, with a small bag." in got.text and "does not know this yet" not in got.text
    me = profile.load()
    assert me.faqs == [*TAUGHT["faqs"], "Do you travel by train? = Yes, with a small bag."]
    # the Writer, Meet and Ask have it at once
    reply = auditor.add_reply(conn, brand, "Do you travel by train?")
    assert "Yes, with a small bag." in writer.reply_values(conn, reply)["faqs"]
    assert replies.fitting("Hi! Do you travel by train?", me) == [("Do you travel by train?", "Yes, with a small bag.")]
    assert "Yes, with a small bag." in meet.brief(conn, brand, me)
    ready()
    said, seen = ask("travel by train")
    assert [(f["title"], f["to"]) for f in said[0]["from"]] == [("Your answer: Common questions", "/ask/questions/faqs")] and "Yes, with a small bag." in seen


def test_a_found_answer_that_does_not_fit_leaves_the_form_closed_but_there(page, monkeypatch):
    html = page.get("/ask?q=zebra").text
    assert '<details class="card" id="tell"><summary>Not the right answer? Teach it now.' in html and 'id="tell"' not in page.get("/ask").text
    monkeypatch.setattr(memory, "answer", lambda q, found: [])
    assert '<details class="card" id="tell" open>' in page.press("/do/answer", referer="/ask", q="zebra").text  # the AI found it not enough
    monkeypatch.setattr(memory, "answer", lambda q, found: (_ for _ in ()).throw(lanes.LanesOff("no")))
    assert '<details class="card" id="tell">' in page.press("/do/answer", referer="/ask", q="zebra").text


@pytest.mark.parametrize("answer", ["It costs 500 euros.", "Between 300 and 500 for one film.", "$40", "Rs 20,000", "The first film is free.", "You get 10% off.", "The price is five thousand.", "4300"])
def test_a_price_is_refused_and_the_words_are_kept(page, answer):
    before = paths.settings().read_bytes()
    onboard.change(price_words=["It costs 500 euros."])  # also when this sentence may stand in an email
    before = paths.settings().read_bytes()
    got = tell(page, question="What does one film cost?", answer=answer)
    assert "This looks like a price or a sum" in got.text and 'tick "Only for me" below and save again' in web.unescape(got.text)
    assert 'value="What does one film cost?"' in got.text and f"{answer}</textarea>" in web.unescape(got.text) and '<details class="card" id="tell" open>' in got.text
    assert paths.settings().read_bytes() == before and not list(paths.knowledge().glob("private-*"))
    ready()
    got = tell(page, question="What does one film cost?", answer=answer, private="1")
    assert "Saved as a private note." in got.text and paths.settings().read_bytes() == before and "private, stays on this Mac" in got.text
    assert ask("What does one film cost?") == ([], "")


@pytest.mark.parametrize("answer", ["You hear the price after a short call.", "Robin tells you after a call of 15 minutes.", "We look at your budget first."])
def test_words_about_money_without_a_sum_are_fine(page, answer):
    assert "Saved." in tell(page, question="How much does a film cost?", answer=answer).text and profile.load().faqs[-1].endswith(answer)


def test_the_price_range_and_a_listed_name_stay_out(page):
    onboard.change(price_range="Between 4,300 and 8,700 for one film.")
    exclusions.add(person="Kim Placeholder")
    before = paths.settings().read_bytes()
    got = tell(page, question="How many cups do you own?", answer="Around 8700 cups.").text
    assert "a number of your price range" in got and "Around 8700 cups.</textarea>" in got
    for typed in ({"question": "Who is Kim Placeholder?", "answer": "A friend."}, {"question": "Who helps?", "answer": "Kim Placeholder."}):
        got = tell(page, **typed).text
        assert "names somebody from your do-not-contact list" in got and typed["answer"] in got
    paths.exclusions().write_text("nonsense\n")
    tell(page, **NEW)
    assert paths.settings().read_bytes() == before


def test_the_question_page_refuses_a_new_price_and_keeps_an_old_line(conn, me):
    onboard.change(faqs=["What is it? = 500 euros."])  # from a version that did not look
    teach.save(conn, "faqs", {"faqs": "What is it? = 500 euros.\nDo you film cups? = Yes."})
    with pytest.raises(ValueError, match="looks like a price"):
        teach.save(conn, "faqs", {"faqs": "What is it? = 500 euros.\nAnd two? = 800 euros."})
    assert profile.load().faqs == ["What is it? = 500 euros.", "Do you film cups? = Yes."]


def test_an_agent_cannot_put_a_price_there_either(conn, me):
    choice.save(way="claude")
    out = agent.do("answer", {"question": "faqs", "boxes": {"faqs": [*TAUGHT["faqs"], "What is it? = 500 euros."]}}, "Claude")
    assert not out["ok"] and out["say"] == agent.NOT_HERE
    assert profile.load() == me and approval.to_read(conn) == {}


def shown(page, q):
    """The mark of the answer on the page of this question."""
    return re.search(r'name="was" value="([^"]*)"', page.get("/ask", params={"q": q}).text)[1]


@pytest.mark.parametrize("new", ["Yes, but only with our zebra helper.", "Only when Zebra Helper has time."])
def test_only_for_me_takes_the_public_answer_away(page, conn, brand, new):
    ready()
    q, old = "Do you work at night?", "Yes, but only with our zebra helper."
    tell(page, question=q, answer=old)
    got = web.unescape(tell(page, question=q, answer=new, private="1").text)  # a page that did not show the public one
    assert f'There is an answer to this question already, and an AI may read it: "{old}".' in got and f"{new}</textarea>" in got
    assert not list(paths.knowledge().glob("private-*")) and len(profile.load().faqs) == 2
    got = web.unescape(tell(page, question=q, answer=new, private="1", was=shown(page, q)).text)
    assert "Saved as a private note." in got and f'taken out of your common questions: "{old}". An AI may have read it before.' in got
    assert profile.load().faqs == TAUGHT["faqs"] and len(list(paths.knowledge().glob("private-*"))) == 1
    assert "zebra helper" not in str(writer.reply_values(conn, auditor.add_reply(conn, brand, q))).lower()
    for ask_ in (q, "Common partner question", "zebra helper"):
        assert "zebra helper" not in str(memory.for_ai(ask_, memory.find(ask_))).lower() and "zebra helper" not in ask(ask_)[1].lower()


def test_a_private_note_that_cannot_be_saved_leaves_the_public_answer(conn, me, monkeypatch):
    monkeypatch.setattr(memory, "keep", lambda *a, **k: (_ for _ in ()).throw(ValueError("no room")))
    with pytest.raises(ValueError, match="no room"):
        memory.add_private(conn, "Do you write the script?", "No.", memory.mark("Yes, in 2 drafts."))
    assert profile.load() == me


def test_a_refused_private_note_stays_private(page):
    box = '<input type="checkbox" name="private" value="1"'
    part = lambda html: html[html.index('id="note"') :]
    got = page.press("/do/note", referer="/ask", title="", text="The door code is 4711", private="1").text
    assert "Give the note a name" in got and "The door code is 4711" in part(got) and f"{box} checked>" in part(got)
    assert f"{box}>" in part(page.press("/do/note", referer="/ask", title="", text="Hello").text)
    page.press("/do/note", referer="/ask", title="Door", text="The door code is 4711", private="1")
    assert [f.name.startswith("private-note-") for f in paths.knowledge().glob("*door*")] == [True]


@pytest.mark.parametrize("line, words", [
    ("What is the smallest order? = 2400", "a number of your price range"), ("Did you work with Harbor School? = Yes, last year.", "names somebody"),
    ("Who helps you? = Kim Placeholder does.", "names somebody"),
])  # fmt: skip
@pytest.mark.parametrize("name", ["faqs", "objections"])
def test_every_way_to_save_looks_for_private_words(page, conn, brand, name, line, words):
    onboard.change(price_range="Between 2400 and 9000 for a film", objections=["Kim Placeholder? = An old line."])
    exclusions.add(brand="Harbor School")
    exclusions.add(person="Kim Placeholder")
    before = profile.load()
    old = teach.values(before, name)[name]
    got = page.press(f"/do/ask/questions/{name}", referer=f"/ask/questions/{name}", go="next", **{name: f"{old}\n{line}"}).text
    assert words in got and line in web.unescape(got) and profile.load() == before
    choice.save(way="claude")
    out = agent.do("answer", {"question": name, "boxes": {name: f"{old}\n{line}"}}, "Claude")
    assert out == {"ok": False, "say": agent.NOT_HERE} and profile.load() == before  # it does not say why, so an agent learns nothing
    teach.save(conn, name, {name: f"{old}\nDo you film cups? = Yes."})  # a line that stands there already is left alone
    assert "Do you film cups? = Yes." in getattr(profile.load(), name)


@pytest.mark.parametrize("line", [
    "What is the minimum? = 750", "What does one photo take? = 80 each", "What does one photo take? = Eighty each.", "Do you need a deposit? = Yes, 200 before we start",
    "How do we start? = With a down payment of 90.", "What is the smallest order? = 1500 and up", "What does a helper take? = 80 per hour",
    "How many films do you need at least? = 3, with a deposit of 80", "How much is a film? = 750", "How much is a film? = 2 films, 750", "How much is it? = 50 for 2 films",
    "How much is it? = 80 per film", "How much is it? = 750 to 2 people",
])  # fmt: skip
def test_a_price_without_a_price_word_is_refused(page, conn, brand, line):
    question, _, answer = line.partition(" = ")
    assert "This looks like a price or a sum" in tell(page, question=question, answer=answer).text and profile.load().faqs == TAUGHT["faqs"]
    with pytest.raises(teach.OnlyForYou):
        teach.save(conn, "objections", {"objections": line})
    talk = call.start(conn, brand, "", "sales")
    call.add(conn, talk, "them", question)
    assert not [n for n in re.findall(r"\d+", answer) if n in str([tuple(r) for r in db.rows(conn, "SELECT body FROM call_says")])]


def test_an_objection_with_a_price_is_refused(page):
    line = "It is too expensive = We can do 450 dollars for you"
    got = page.press("/do/ask/questions/objections", referer="/ask/questions/objections", go="next", objections=line).text
    assert "This looks like a price or a sum" in got and line in got and profile.load().objections == []


@pytest.mark.parametrize("line", [
    "How much time do you need from us? = 2 short calls", "How much time do you need? = 2 to 3 hours", "How much footage do we get? = 3 films", "How much footage do we get? = 3-5 short videos, and 1 photo",
    "Can we pay by card? = Yes, in 2 parts", "What is the minimum? = 10 pieces", "What is the minimum? = 2 weeks", "What is the minimum? = 30 seconds", "What do you need from us? = 50 per cent of one day", "Do you need a deposit? = No.",
    "What is the minimum number of photos? = 5", "How many photos do we get? = 5 per product", "How often do you post? = 3 per week", "What do you post? = 3 per week", "How big is a set? = 12 and up to 20 cups",
    "What is in it? = 3 films and 5 photos each",
])  # fmt: skip
def test_a_count_is_no_price(page, line):
    question, _, answer = line.partition(" = ")
    assert "Saved." in tell(page, question=question, answer=answer).text and profile.load().faqs[-1] == line


@pytest.mark.parametrize("one, two", [("Do you know C++?", "Do you know C#?"), ("\u0915\u0940 \u0939\u0948", "\u0915\u093e \u0939\u094b")])
def test_questions_that_differ_in_a_sign_that_counts_are_two(page, one, two):
    tell(page, question=one, answer="Yes we do")
    assert "Change your answer to this question" not in page.get("/ask", params={"q": two}).text
    assert "It takes the place" not in tell(page, question=two, answer="No").text
    assert profile.load().faqs == [*TAUGHT["faqs"], f"{one} = Yes we do", f"{two} = No"]


@pytest.mark.parametrize("same", ["do you FILM the caf\u00e9s lamp", "Do you film the cafe\u0301s \u201clamp\u201d ?!", "Do you film,  the caf\u00e9s lamp..."])
def test_questions_that_differ_only_in_sentence_signs_are_one(me, same):
    onboard.change(faqs=["Do you film the caf\u00e9s lamp? = Yes."])
    assert memory.known(same, profile.load()) == "Yes."


def test_a_page_that_was_open_shows_what_is_saved_now(page):
    """Ask, or an agent, wrote into the same list while the page was open. The second save would take that line away."""
    here = "/ask/questions/faqs"
    old = re.search(r'name="was" value="([^"]*)"', page.get(here).text)[1]
    tell(page, **NEW)
    mine = f"{TAUGHT['faqs'][0]}\r\nNew one? = Sure"
    assert "Saved now" not in page.get(here).text
    got = page.press(f"/do{here}", referer=here, go="next", was=old, faqs=mine).text
    assert "This answer was changed while the page was open" in got and "New one? = Sure</textarea>" in got
    assert re.search(r'Saved now:</strong> <span class="keep">[^<]*Do you travel by train\? = Yes, with a small bag\.</span>', got)
    assert NEW["question"] in str(profile.load().faqs)


def test_a_private_answer_is_a_note_and_no_common_question(page, conn, brand):
    ready()
    long = "Why " + "do we film zebras " * 10 + "at night?"
    got = tell(page, question=long, answer="Line one.\r\nLine two.", private="1")
    file = next(paths.knowledge().glob("private-*.md"))
    assert " ".join(long.split()) in file.read_text() and "Line one.\nLine two." in file.read_text() and profile.load().faqs == TAUGHT["faqs"]
    assert "Line two." in got.text and "no AI ever sees it" in got.text and ask("film zebras at night")[1] == ""
    reply = auditor.add_reply(conn, brand, "Do you film zebras at night?")
    assert "Line one" not in str(writer.reply_values(conn, reply))
    choice.save(way="claude")
    assert agent.do("notes", {"find": "zebras"}, "Claude")["notes"] == []


@pytest.mark.parametrize("typed, line", [
    ({"question": "Is 1 + 1 = 2?", "answer": "Yes = always."}, "Is 1 + 1 is 2? = Yes = always."),
    ({"question": " Do you\r\nfilm \u2028 cups? ", "answer": "Yes.\n\n= And\tlamps. "}, "Do you film cups? = Yes. = And lamps."),
])  # fmt: skip
def test_signs_and_line_ends_never_break_the_list(page, typed, line):
    tell(page, **typed)
    assert profile.load().faqs == [*TAUGHT["faqs"], line]
    assert memory.known(typed["question"], profile.load()) == line.partition(" = ")[2]


@pytest.mark.parametrize("typed, words", [
    ({}, "Write the question first."), ({"question": " = ?", "answer": "Yes"}, "Write the question first."), ({"question": "Who?", "answer": " \n"}, "Write the answer first."),
    ({"question": "Who?", "answer": "=", "private": "1"}, "Write the answer first."), ({"question": "?", "answer": "Yes", "private": "1"}, "Write the question first."),
    ({"question": "Who " * 200, "answer": "Me."}, "The question is too long."), ({"question": "Who?", "answer": "Me " * 900}, "Your answer is too long. Use at most 1993 letters."),
])  # fmt: skip
def test_a_wrong_form_saves_nothing_and_loses_no_word(page, typed, words):
    before, notes = paths.settings().read_bytes(), sorted(paths.knowledge().rglob("*"))
    got = tell(page, **typed)
    assert got.status_code == 200 and got.url.path == "/ask" and words in got.text and "</form>" in got.text
    assert all(v.strip() in web.unescape(got.text) for k, v in typed.items() if k != "private")
    assert ('name="private" value="1" checked' in got.text) == ("private" in typed)
    assert (paths.settings().read_bytes(), sorted(paths.knowledge().rglob("*"))) == (before, notes)


def test_a_full_list_says_so_and_drops_nothing(page):
    full = [f"Question {n} about cups? = Yes, a{n}." for n in range(50)]
    onboard.change(faqs=full)
    got = tell(page, **NEW)
    assert "Your list of common questions is full. It holds 50." in got.text and NEW["answer"] in got.text and profile.load().faqs == full
    old = re.search(r'name="was" value="([^"]*)"', page.get("/ask?q=question+7+about+cups").text)[1]
    tell(page, question="Question 7 about cups", answer="No.", was=old)  # a new answer to an old question still fits
    assert profile.load().faqs == [*full[:7], "Question 7 about cups = No.", *full[8:]]


def test_an_answer_that_is_there_is_shown_and_never_lost_without_a_word(page):
    ask_, old = "do you write the SCRIPT", "Yes, in 2 drafts."
    html = page.get(f"/ask?q={ask_}").text
    assert "<summary>Change your answer to this question" in html and f"{old}</textarea>" in html
    was = re.search(r'name="was" value="([^"]+)"', html)[1]
    got = tell(page, question="Do you write the script?", answer="No.")  # a page that did not show the old one
    assert f'There is an answer to this question already: "{old}".' in web.unescape(got.text) and "No.</textarea>" in got.text and profile.load().faqs == TAUGHT["faqs"]
    assert "Nothing changed" in tell(page, question="Do you write the script?", answer=old).text
    got = tell(page, question="Do you write the script?", answer="No.", was=was)
    assert f'It takes the place of the old one: "{old}".' in web.unescape(got.text) and profile.load().faqs == ["Do you write the script? = No."]


def test_typed_words_are_never_code(page):
    for typed in ({"question": BAD, "answer": BAD}, {"question": BAD, "answer": "500 euros"}, {"question": BAD, "answer": BAD, "private": "1"}):
        assert BAD not in tell(page, **typed).text
    assert BAD not in page.get("/ask", params={"q": BAD}).text


def test_an_answer_told_here_reads_nothing_of_an_agent(page, conn, draft):
    """You saw one answer, not the lines that an agent wrote next to it. So every yes still waits."""
    onboard.change(faqs=["Do you promise results? = Yes, always."])
    approval.agent_wrote(conn, "Claude", "faqs")
    assert "Saved." in tell(page, **NEW).text and approval.to_read(conn)["names"] == ["faqs"]
    mark = approval.mark(db.one(conn, "SELECT * FROM drafts"))
    assert "Read them on the page Ask your Brain first." in page.press("/do/approve", referer="/writer", item=f"{draft}:{mark}").text
    assert db.scalar(conn, "SELECT status FROM drafts") == "ready"
    with pytest.raises(approval.Refused, match="Claude wrote answers"):
        approval.approve(conn, draft, mark)
    seen = re.search(r'name="mark" value="(\w+)"', page.get("/ask").text)[1]
    page.press("/do/ask/read", referer="/ask", mark=seen)
    approval.approve(conn, draft, mark)
    assert db.scalar(conn, "SELECT status FROM drafts") == "approved"


def test_meet_options_the_price_range_and_listed_names_reach_no_ai(me):
    """What you told a second ago goes along, and nothing private does."""
    ready()
    exclusions.add(brand="Zebra Placeholder")
    onboard.change(price_range="Secretrange zebra 700", why_us="Zebra team. Zebra.", faqs=["Do you film a zebra? = Yes, a zebra."],
                   meet={"windows": [["09:07", "11:53"]], "timezone": "Europe/Madrid", "joins": "Zebra Helper", "agenda": ["Why a zebra now?"]})  # fmt: skip
    said, seen = ask("zebra")
    assert said and "Yes, a zebra." in seen
    assert not [w for w in ("Secretrange", "700", "Placeholder", "09:07", "11:53", "Madrid", "Helper", "Why a zebra now") if w in seen]


def test_the_page_works_before_the_first_questions_are_done(home):
    page = Page()
    assert page.get("/").url.path == "/welcome"
    html = page.get("/ask?q=cups").text
    assert "Your Brain does not know this yet. Teach it now." in html and "0 of 22 questions answered" in html and "Set up is not finished" not in html
    assert "Saved." in tell(page, **NEW).text and profile.load().faqs == ["Do you travel by train? = Yes, with a small bag."]
    assert page.get("/").url.path == "/welcome"
