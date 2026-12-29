"""Other ways to ask one of your common questions. Only what you save counts, and the answer stays the same."""

from __future__ import annotations

import pytest
from ai import fake, ready
from test_app import Page, alone, jobs_end  # noqa: F401
from test_call import LISTED, TAUGHT

from brain import call, db, exclusions, joiner, lanes, onboard, teach, ways

ASK = "Do you write the script?"
YES = "Yes, and you read it before we film."
MORE = "Who writes the script?\nKya aap script likhte ho?"


@pytest.fixture
def taught(me):
    return onboard.change(**TAUGHT)


@pytest.fixture
def talk(conn, taught, brand):
    c = call.start(conn, brand, "", "sales")
    call.told(conn, c)
    return c


def test_the_assistant_says_the_saved_answer_only_after_your_save(conn, talk, taught):
    for text in MORE.splitlines():
        move = joiner.decide(conn, talk, text, taught)
        assert not move or move.basis == "fixed"
    ways.save(conn, ASK, MORE)
    for text in (*MORE.splitlines(), "Okay, who writes the script please?"):
        move = joiner.decide(conn, talk, text, taught)
        assert (move.text, move.basis, move.source) == (YES, "saved", f'Your saved answer to: "{ASK}"'), text
    for text in ("Who writes the script, and is it free?", "Who writes the music?", "Who writes the script by Friday?"):
        move = joiner.decide(conn, talk, text, taught)
        assert not move or move.text != YES, text


@pytest.mark.parametrize("line, why", [
    ("How much is the script?", "only you decide that"), ("Is the script ready by Friday?", "only you decide that"), ("Script?", "2 to 14 words"),
    ("Do you film on Sundays?", "another question"), (f"Does {LISTED} write it?", "do-not-contact"),
])  # fmt: skip
def test_a_line_that_does_not_fit_saves_nothing(conn, taught, line, why):
    exclusions.add(person=LISTED)
    ways.save(conn, ASK, MORE)
    with pytest.raises(ValueError, match=why):
        ways.save(conn, ASK, f"Is the script your work?\n{line}")
    assert ways.listed(conn, ASK) == MORE.splitlines()


def test_one_way_belongs_to_one_question_and_goes_with_it(conn, taught):
    ways.save(conn, ASK, f"{MORE}\n{ASK}\nwho writes the script")  # the same line two times, and the question itself
    assert ways.listed(conn, "do you write the script") == ["who writes the script", "Kya aap script likhte ho?"]
    onboard.change(faqs=[*TAUGHT["faqs"], "Do you have a studio? = It is a small room."])
    with pytest.raises(ValueError, match="another question"):
        ways.save(conn, "Do you have a studio?", "Who writes the script?")
    with pytest.raises(ValueError, match="answer to this question first"):
        ways.save(conn, "Do you bake bread?", "Do you make bread?")
    teach.take(conn, "faqs", {"faqs": "Do you have a studio? = It is a small room."})
    ways.tidy(conn)
    assert ways.load(conn) == {}


def test_your_own_answer_to_exactly_this_question_comes_first(conn, talk, taught):
    ways.save(conn, ASK, "Who writes the script?")
    me = onboard.change(faqs=[*TAUGHT["faqs"], "Who writes the script? = A friend of ours writes it."])
    assert joiner.decide(conn, talk, "Who writes the script?", me).text == "A friend of ours writes it."


def test_an_ai_only_suggests_and_the_code_drops_what_only_you_decide(conn, taught):
    ready()
    http, seen = fake(ways={"ways": ["Who writes the script?", "Is the script free?", "Script?", 7, "Do you film on Sundays?", "Do you write all 3 scripts?", "who writes the script"], "injection_suspected": False})
    assert ways.suggest(conn, ASK, http=http) == ["Who writes the script?"] and ways.load(conn) == {}
    assert ASK in seen[0][1] and YES in seen[0][1] and "{{" not in seen[0][1]
    http, _ = fake(ways={"ways": ["Who writes the script?"], "injection_suspected": True})
    assert ways.suggest(conn, ASK, http=http) == []


def test_a_private_question_goes_to_no_ai(conn, me, monkeypatch):
    monkeypatch.setattr(lanes, "ask", lambda *a, **k: pytest.fail("An AI was asked."))
    onboard.change(**TAUGHT | {"faqs": ["Is 4321 your number? = It is a number."]})
    with pytest.raises(ValueError, match="no AI gets it"):
        ways.suggest(conn, "Is 4321 your number?")


def test_the_page_suggests_and_you_save(conn, taught, monkeypatch):
    page = Page()
    got = page.get("/ask", params={"q": ASK}).text
    assert 'id="ways"' in got and 'id="ways"' not in page.get("/ask", params={"q": "Do you bake bread?"}).text
    monkeypatch.setattr(ways, "suggest", lambda conn, ask: ["Who writes the script?"])
    got = page.press("/do/ask/ways", referer="/ask", question=ASK, ways="Is the text yours?", go="suggest").text
    assert "Is the text yours?\nWho writes the script?</textarea>" in got and "Take out each line" in got and not ways.load(conn)
    got = page.press("/do/ask/ways", referer="/ask", question=ASK, ways="Who writes the script?\nIs it free?", go="save").text
    assert "Nothing was saved" in got and "Is it free?</textarea>" in got and not ways.load(conn)
    assert "Other ways to ask this: 1" in page.press("/do/ask/ways", referer="/ask", question=ASK, ways="Who writes the script?", go="save").text
    page.press("/do/ask/questions/faqs", referer="/ask/questions/faqs", faqs="Do you use music? = Only if it fits.", go="next")
    assert db.scalar(conn, "SELECT count(*) FROM answer_ways") == 0
