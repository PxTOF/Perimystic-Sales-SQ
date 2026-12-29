"""Your calls: the options, the brief before a call and the page for notes after it."""

from __future__ import annotations

import html
import re

import pytest
from test_app import BAD, Page, alone, jobs_end  # noqa: F401

from brain import meet, onboard, paths, profile

FORM = {
    "type": ["discovery", "sales"], "minutes_discovery": "20", "minutes_sales": "45", "minutes_followup": "15", "mode": "phone",
    "booking_link": "https://studio.example.com/book", "weekday": ["0", "2"], "from1": "10:00", "to1": "13:00", "from2": "15:00", "to2": "18:00",
    "timezone": "Asia/Kolkata", "buffer": "30", "joins": "Sam Sample,  who films", "agenda": "What hurts most?\r\n\r\nWho says yes?\r\n",
    "template": "sales", "followup": "1", "speech": "hi-IN",
}  # fmt: skip
TAUGHT = {
    "problem": "No time to film.", "why_us": "One small team.", "sells": "Short films.", "price_range": "From small to big.",
    "price_never": ["day rate"], "competitors": ["Sample Video House"], "objections": ["No time = We do the rest", "Too early"],
    "faqs": ["Do you write? = Yes, always"], "service_area": "All of Europe.", "languages": "English and Spanish.",
    "approval_rules": ["Delivery dates"],
}  # fmt: skip


@pytest.fixture
def page(me):
    return Page()


def saved(**other):
    onboard.change(meet=meet.from_form(FORM | other))
    return profile.load()


def ticked(text, name):
    return re.findall(rf'<input type="checkbox" name="{name}" value="([^"]*)" checked>', text)


def picked(text, name):
    box = re.search(rf'<select name="{name}">(.*?)</select>', text, re.S)[1]
    return re.findall(r'value="([^"]*)" selected', box)


# The form


def test_every_option_is_saved_and_read_again(me):
    m = saved().meet
    assert m.types == ["discovery", "sales"] and m.minutes == {"discovery": 20, "sales": 45, "followup": 15}
    assert (m.mode, m.booking_link, m.weekdays, m.timezone) == ("phone", "https://studio.example.com/book", [0, 2], "Asia/Kolkata")
    assert m.windows == [["10:00", "13:00"], ["15:00", "18:00"]] and m.buffer == 30 and m.joins == "Sam Sample, who films"
    assert m.agenda == ["What hurts most?", "Who says yes?"] and m.template == "sales" and m.followup is True


def test_the_saved_options_fill_the_form_and_give_the_same_options_again(me):
    for one in (me, saved(), saved(followup="", from2="", to2="", agenda="", booking_link="")):
        onboard.change(meet=meet.from_form(meet.options_view(one)["now"]))
        assert profile.load() == one


def test_empty_answers_are_kept_empty(me):
    form = {k: v for k, v in FORM.items() if k != "followup"} | {"from2": "", "to2": "", "agenda": " \n", "joins": "", "timezone": ""}
    onboard.change(meet=meet.from_form(form))
    m = profile.load().meet
    assert m.followup is False and m.windows == [["10:00", "13:00"]] and (m.agenda, m.joins, m.timezone) == ([], "", "")


@pytest.mark.parametrize("wrong, words", [
    ({"type": []}, "one or more kinds"), ({"weekday": []}, "one or more days"), ({"type": None}, "one or more kinds"),
    ({"weekday": ["7"]}, "Day"), ({"minutes_sales": "17"}, "length of a call"), ({"minutes_sales": ""}, "length of a call"),
    ({"mode": "fax"}, "how you meet"), ({"mode": ""}, "how you meet"), ({"template": ""}, "page for your notes"),
    ({"template": "long"}, "page for your notes"), ({"buffer": "7"}, "free time"), ({"buffer": ""}, "free time"),
    ({"timezone": "Mars/Base"}, "time zone"), ({"booking_link": "javascript:alert(1)"}, "not a web link"),
    ({"from1": "", "to1": "", "from2": "", "to2": ""}, "one or two times"), ({"to2": ""}, "like 10:00"),
    ({"from1": "14:00"}, "before it ends"), ({"from2": "12:00"}, "must not cross"),
    ({"speech": "xx"}, "language of your calls"), ({"agenda": "\n".join(f"Question {i}?" for i in range(21))}, "at most 20"), ({"agenda": "x" * 301}, "too long"), ({"joins": "x" * 301}, "too long"),
])  # fmt: skip
def test_wrong_input_is_refused_in_plain_words_and_nothing_changes(me, wrong, words):
    before = saved()
    with pytest.raises(ValueError, match=words):
        onboard.change(meet=meet.from_form(FORM | wrong))
    assert profile.load() == before


def test_twenty_questions_are_all_kept(me):
    assert len(saved(agenda="\n".join(f"Question {i}?" for i in range(20))).meet.agenda) == 20


# Times and zones


def test_the_hours_in_plain_words(me):
    assert meet.hours(saved()) == "Monday and Wednesday, 10:00 to 13:00 and 15:00 to 18:00, Asia/Kolkata time"
    assert meet.hours(saved(weekday=list("0123456"), from2="", to2="")) == "Every day, 10:00 to 13:00, Asia/Kolkata time"


def test_the_zone_of_this_mac(me, tmp_path, monkeypatch):
    link = tmp_path / "localtime"
    monkeypatch.setattr(meet, "LOCAL", str(link))
    assert meet.zone(me) == "" and meet.hours(me).endswith("10:00 to 18:00, in the time of this Mac")
    assert meet.options_view(me)["zones"][0] == ("", "The time zone of this Mac")
    link.write_text("no link")
    assert meet.zone(me) == ""
    link.unlink()
    link.symlink_to("/var/db/timezone/zoneinfo/Europe/Madrid")
    assert meet.zone(me) == "Europe/Madrid" and meet.options_view(me)["zones"][0] == ("", "The time zone of this Mac (Europe/Madrid)")
    assert meet.zone(saved()) == "Asia/Kolkata"


def test_the_list_of_zones_has_no_odd_names_but_always_the_saved_one(me):
    names = [z for z, _ in meet.options_view(me)["zones"]]
    assert "Asia/Kolkata" in names and not [z for z in names[1:] if "/" not in z or z.startswith("Etc/")]
    assert "Etc/UTC" in [z for z, _ in meet.options_view(saved(timezone="Etc/UTC"))["zones"]]


# The brief


def test_the_brief_uses_each_option(conn, me, brand):
    got = meet.brief(conn, brand, saved(), "sales")
    for words in ("Call with Clay & Moon", "Person: Mira Sample", "Kind of call: Sales call, to show", "Length: 45 minutes, by phone",
                  "Also there from your side: Sam Sample, who films", "Free time after it: 30 minutes", "https://studio.example.com/book",
                  "Monday and Wednesday, 10:00 to 13:00 and 15:00 to 18:00, Asia/Kolkata time", "No time is agreed yet",
                  "Good questions:\n- What hurts most?\n- Who says yes?"):  # fmt: skip
        assert words in got
    assert "three months" not in got


def test_the_brief_uses_each_taught_answer(conn, me, brand):
    onboard.change(**TAUGHT)
    got = meet.brief(conn, brand, profile.load())
    for words in ("customers:\nNo time to film.", "What you sell:\nShort films.", "pick you:\nOne small team.", "- They say: No time\n  You say: We do the rest\n- Too early",
                  "- Do you write?\n  Answer: Yes, always", "- Sample Video House", "Where you work:\nAll of Europe.", "Languages:\nEnglish and Spanish.",
                  "Only for your eyes. You alone name a price:\nFrom small to big.", "never use:\n- day rate", "- Every meeting time", "- Delivery dates"):  # fmt: skip
        assert words in got


def test_the_brief_keeps_facts_the_last_reply_and_the_honest_words(conn, me, brand):
    conn.execute("INSERT INTO facts(brand_id,kind,text,source,active,created_at) VALUES (?,'site','A clay lamp','their website',1,'2030')", (brand,))
    conn.execute("INSERT INTO replies(brand_id,text,created_at) VALUES (?,'Tell me more','2030')", (brand,))
    got = meet.brief(conn, brand, me)
    assert "What we know:\n- A clay lamp (from their website)" in got and "What they wrote last:\nTell me more" in got
    assert "Proof you may use:\n- We made 12 films for a test shop." in got and "What you offer:\nWe plan" in got
    assert got.endswith("only you decide them, in the call or after it.") and all(f"- {x}" in got for x in profile.ALWAYS_YOURS)


def test_empty_answers_leave_no_empty_heading(conn, me, brand):
    for form in ({}, {"agenda": "", "joins": "", "booking_link": "", "buffer": "0"}):
        lines = meet.brief(conn, brand, saved(**form)).split("\n")
        assert not [a for a, b in zip(lines, [*lines[1:], ""], strict=True) if a.endswith(":") and not b.strip()]
    for head in ("Good questions", "booking link", "Also there", "Free time", "price range", "Languages", "Competitors", "What you sell"):
        assert head not in "\n".join(lines)


def test_an_unknown_or_unticked_kind_is_the_first_one(conn, me, brand):
    me = saved(type=["sales"])
    assert {k: "Kind of call: Sales call" in meet.brief(conn, brand, me, k) for k in ("", "lunch", "discovery")} == {"": True, "lunch": True, "discovery": True}


def test_no_brief_without_a_brand(conn, me):
    with pytest.raises(ValueError, match="no such brand"):
        meet.brief(conn, 999, me)


# The notes


def test_the_pages_for_notes(me):
    pages = {t: meet.note_page(saved(template=t)) for t in profile.NOTES}
    assert pages["blank"] == "" and "What hurts most?" not in pages["simple"] and len({*pages.values()}) == 4
    assert all("What hurts most?\n\nWho says yes?\n\n" in pages[t] for t in ("discovery", "sales"))
    assert "Price and deal, decided only by you, the owner:" in pages["sales"]
    for text in pages.values():
        assert all(x.endswith((":", "?")) for x in text.split("\n") if x)
    me = saved(type=["sales", "followup"])
    assert "since the last call" in meet.note_page(me, "followup") and "since the last call" not in meet.note_page(me, "sales")


def test_a_page_with_nothing_written_in_it(me):
    me = saved(type=["discovery", "followup"], template="discovery")
    for kind in ("", "discovery", "followup"):
        text = meet.note_page(me, kind)
        assert meet.untouched("  " + text.replace("\n", "\r\n\n"), me) and not meet.untouched(text + "They like lamps.", me)
    assert meet.untouched("", me) and meet.untouched(meet.note_page(saved(template="simple")), me) and not meet.untouched("They like lamps.", me)


# The pages


def test_the_call_assistant_and_the_helper_stand_before_everything_else(page, brand):
    got = page.get("/meet").text
    order = ["<h1>Call assistant</h1>", ">Send the assistant into the call</button>", ">Start the call helper</button>", "What it can and cannot do", "Before a call:", "After a call:", 'href="/meet/options"']
    assert [got.index(x) for x in order] == sorted(got.index(x) for x in order) and "does not join, hear or record" not in got
    assert got.count('class="main"') == 1  # one main button
    assert got.count("<details open>") == 0 and "Your brief" not in got
    assert ticked(got, "private") == ["1"] and "What you promised:" in got and "thank-you draft" in got
    saved(followup="", template="blank")
    got = page.get(f"/meet?brand={brand}&kind=sales").text
    assert "Kind of call: Sales call" in got and picked(got, "brand") == [str(brand)] and picked(got, "kind") == ["sales"]
    assert "thank-you draft" not in got and "What you promised:" not in got and 'name="kind" value="sales"' in got


def test_the_options_page_says_what_can_never_be_switched_off(page):
    got = page.get("/meet/options").text
    for words in ("These are only settings", "never agrees a time, a price or a deal", "is put off and stands on your list", "Its drafts wait for you, and you send them yourself", "cannot be switched off", "not look into a calendar"):
        assert words in got
    assert set(FORM) == set(re.findall(r'name="(\w+)"', got.split("<main")[1])) - {"form_token", "was"}
    assert not re.search(r"<script(?! src=)|\son\w+=|\sstyle=|[\u2013\u2014]", got)


def test_saved_options_stay_after_a_restart_and_change_the_brief(page, brand):
    got = page.press("/do/meet/options", referer="/meet/options", follow=False, **FORM)
    assert got.status_code == 303 and got.headers["location"].startswith("/meet/options?")
    assert "saved" in page.get(got.headers["location"]).text.lower()
    fresh = Page()
    got = fresh.get("/meet/options").text
    assert ticked(got, "type") == ["discovery", "sales"] and ticked(got, "weekday") == ["0", "2"] and ticked(got, "followup") == ["1"]
    assert [picked(got, n) for n in ("mode", "timezone", "buffer", "template", "minutes_sales")] == [["phone"], ["Asia/Kolkata"], ["30"], ["sales"], ["45"]]
    assert 'name="from2" value="15:00"' in got and "What hurts most?\nWho says yes?</textarea>" in got
    got = fresh.get(f"/meet?brand={brand}").text
    assert "Length: 20 minutes, by phone" in got and "- What hurts most?" in got and "Asia/Kolkata time" in got


def test_refused_options_come_back_as_typed(page):
    before = profile.load()
    typed = {k: v for k, v in FORM.items() if k not in ("type", "followup")} | {"joins": BAD, "weekday": ["5"], "from1": "19:00"}
    got = page.press("/do/meet/options", referer="/meet/options", **typed).text
    assert "Pick one or more kinds of calls" in got and profile.load() == before
    assert ticked(got, "type") == [] and ticked(got, "weekday") == ["5"] and ticked(got, "followup") == []
    assert 'name="from1" value="19:00"' in got and html.escape(BAD) in got and BAD not in got


def test_your_words_are_never_code_on_the_page(page, brand):
    saved(joins=BAD, agenda=BAD, template="discovery")
    onboard.change(objections=[f"{BAD} = {BAD}"], price_range=BAD)
    for path in ("/meet", f"/meet?brand={brand}", "/meet/options"):
        got = page.get(path).text
        assert BAD not in got and "&lt;script&gt;" in got


def test_a_note_is_saved_and_a_refused_one_comes_back(page, brand):
    got = page.press("/do/meet/note", referer="/meet", title="", text="They like <lamps>.", brand=str(brand), kind="sales", private="1").text
    assert "They like &lt;lamps&gt;.</textarea>" in got and picked(got.split("Notes after the call")[1], "brand") == [str(brand)]
    assert not [p for p in paths.knowledge().glob("*note-*")]
    page.press("/do/meet/note", referer="/meet", title="Lamp call", text="They like lamps.", brand="", kind="discovery", private="1")
    note, = paths.knowledge().glob("private-note-*lamp-call*.md")
    assert "They like lamps." in note.read_text()


def test_the_options_open_and_save_before_the_first_questions_are_done(home):
    page = Page()
    assert page.get("/meet", follow_redirects=False).headers["location"] == "/welcome"
    assert "You always decide" in page.get("/meet/options").text
    assert "options are saved" in page.press("/do/meet/options", referer="/meet/options", **FORM).text
    assert profile.load().meet.mode == "phone"
