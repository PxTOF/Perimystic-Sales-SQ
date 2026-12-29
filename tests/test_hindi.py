"""Hindi in a call: a no, a price and a question are heard, in Hindi letters and in English letters. Nothing new is ever spoken by itself."""

from __future__ import annotations

import pytest
from test_call import TAUGHT

from brain import call, db, hindi, joiner, known, no_ai, onboard


@pytest.fixture
def taught(me):
    return onboard.change(**TAUGHT)


@pytest.fixture
def talk(conn, taught, brand):
    c = call.start(conn, brand, "", "sales")
    conn.execute("INSERT INTO joins(call_id,state,talks) VALUES (?,'in_call','itself')", (c,))
    call.told(conn, c)
    return c


@pytest.mark.parametrize("text", [
    "मुझे AI नहीं चाहिए", "रिकॉर्ड मत करो।", "रिकॉर्डिंग बंद कीजिए", "रिकॉर्डिंग बन्द करो", "Please recording mat karo", "ye baat record mat karna", "Humein ye bot nahi chahiye",
    "bot ko hatao", "AI se baat nahi karni", "aap jaiye", "ab chale jao", "meri baat delete kar do", "ये सब मत लिखो, notes nahi chahiye", "हमारी आवाज़ रिकॉर्ड मत करो",
])  # fmt: skip
def test_a_clear_no_in_hindi_is_heard(text):
    assert no_ai.against(text) == "leave"


@pytest.mark.parametrize("text", ["AI kyun hai yahan", "मुझे इंसान से बात करनी है", "is bot se mujhe thodi dikkat hai"])
def test_in_doubt_it_asks(text):
    assert no_ai.against(text) == "ask"


@pytest.mark.parametrize("text", [
    "AI se koi dikkat nahi hai", "कोई दिक्कत नहीं", "koi baat nahi", "एआई से कोई परेशानी नहीं है", "वीडियो में मशीन नहीं चाहिए", "Humein ek film chahiye", "हमें एक फिल्म चाहिए",
    "main nahi jaanta", "Our assistant has the machine off the table, no problem", "Our recording band plays on Friday", "A band plays in our shop", "The yoga mat is blue", "We sell bots and mats", "hum kal jayenge",
])  # fmt: skip
def test_a_friendly_line_is_no_no(text):
    assert no_ai.against(text) == ""


@pytest.mark.parametrize("text, soon", [("नहीं", "leave"), ("Nahi nahi, ye nahi chahiye", "leave"), ("जी नहीं", "leave"), ("nahi, koi dikkat nahi", ""), ("haan theek hai", "")])
def test_a_plain_no_right_after_the_first_words(text, soon):
    assert no_ai.against(text, soon=True) == soon and no_ai.against(text) == ""


@pytest.mark.parametrize("text, want", [("हाँ", "leave"), ("ji haan", "leave"), ("haan, chale jao", "leave"), ("नहीं, रहने दो", "stay"), ("nahi", "stay"), ("ruk jao", "stay"), ("mat jao", "stay"), ("हमारी फिल्म", ""),
    ("Nahi, leave the call", "leave"), ("nahi nahi, go away", "leave"), ("Nahi, isko nikalo", "leave"), ("नहीं, बंद करो", "leave"), ("nahi chahiye", "leave"), ("nahi, please don't leave", "stay"),
    ("nahi nahi, go on", "stay"), ("haan lekin rukiye", "stay"), ("Bilkul nahi", "stay")])  # fmt: skip
def test_the_answer_to_its_question(text, want):
    assert no_ai.says_leave(text) == want


@pytest.mark.parametrize("text, name", [
    ("कितना लगेगा?", "price"), ("इसका दाम क्या है?", "price"), ("kitne paise lagenge", "price"), ("thoda kam karo", "price"), ("५० हज़ार", "price"), ("muft mein karoge?", "price"), ("डिस्काउंट मिलेगा?", "price"),
    ("पक्का समझो", "deal"), ("deal final karte hain", "deal"), ("कल मिलते हैं", "date"), ("शुक्रवार को दो बजे", "date"), ("agle hafte tak", "date"), ("kab tak milega?", "date"),
])  # fmt: skip
def test_a_price_a_deal_and_a_day_stay_with_you(conn, talk, taught, text, name):
    assert name in dict(call.points(text))
    move = joiner.decide(conn, talk, text, taught)
    assert move is None or move.kind == "yours"
    if "?" in text:
        assert move.kind == "yours"


@pytest.mark.parametrize("text", ["हम मिट्टी के दीये बनाते हैं", "Humein ek chhoti film chahiye", "Our lamps are blue.", "The mat and the band"])
def test_a_line_about_their_work_is_no_price(text):
    assert call.points(text) == [] == list(hindi.points(text))


@pytest.mark.parametrize("text", ["क्या आप रोबोट हैं?", "kya aap insaan ho", "Aap kaun?", "aap AI hai kya", "कौन बोल रहा है?"])
def test_it_never_hides_what_it_is(conn, talk, taught, text):
    assert joiner.decide(conn, talk, text, taught).kind == "identity"


def test_it_says_that_it_writes_down(conn, talk, taught):
    assert joiner.decide(conn, talk, "क्या आप रिकॉर्ड कर रहे हैं?", taught).kind == "notes"


@pytest.mark.parametrize("text", ["Kya aap note kar rahe ho, final karte hain?", "Record kar rahe ho? Pakka samjhu?", "क्या आप रिकॉर्ड कर रहे हैं, पक्का समझो?"])
def test_a_deal_behind_a_question_about_the_notes_is_still_yours(conn, talk, taught, text):
    assert joiner.decide(conn, talk, text, taught).kind == "yours"


def test_a_question_that_is_not_taught_is_written_down(conn, talk, taught):
    for text in ("आप क्या करते हैं", "kya aap script likhte hain", "Aap kahan se ho"):
        assert call.wants_answer(text, []) == "ask"
        assert joiner.decide(conn, talk, text, taught).kind == "language"
    assert joiner.decide(conn, talk, "Do you write the script?", taught).kind == "saved"


def test_your_own_answer_in_hindi_is_said_word_for_word(conn, talk):
    me = onboard.change(faqs=["क्या आप स्क्रिप्ट लिखते हैं? = हम स्क्रिप्ट लिखते हैं।", "Kya aap script likhte hain? = Hum script likhte hain."])
    got = joiner.decide(conn, talk, "क्या आप स्क्रिप्ट लिखते हैं", me)
    assert (got.kind, got.text) == ("saved", "हम स्क्रिप्ट लिखते हैं।")
    assert joiner.decide(conn, talk, "kya aap script likhte hain?", me).text == "Hum script likhte hain."
    assert joiner.decide(conn, talk, "क्या आप स्क्रिप्ट लाते हैं?", me).kind == "language", "another word is another question"
    assert known._tokens("लिखते", False) == ["लिखते"]


def test_a_line_without_hindi_letters_stays_as_it_is():
    text = "Café, ½ price — “ok”\u00a0№ 5"
    assert hindi.roman(text) is text and hindi.roman("नमस्ते café।") == "नमस्ते café. "
    assert hindi.roman("फ़िल्म बढ़िया है।") == hindi.roman("फिल्म बढिया है।") and db
