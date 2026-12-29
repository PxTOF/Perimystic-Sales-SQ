"""An older data folder keeps every answer, and the questions and Meet change what the agents get."""

from __future__ import annotations

import html
import json
from dataclasses import fields

from conftest import ME
from test_app import Page, alone, jobs_end  # noqa: F401
from test_onboard import ANSWERS, go, until

from brain import agent, approval, choice, db, exclusions, memory, onboard, paths, profile, teach


def test_an_older_data_folder_loses_nothing_and_is_not_asked_again(home, conn):
    old = {**ME, "sells": "Short films.", "skip_clients": "Big chains", "price_words": ["A film starts at 10 dollars."], "banned_words": ["viral"]}
    paths.settings().write_text(json.dumps(old))
    page = Page()
    assert ">Welcome" not in page.get("/").text and "Short films." in page.get("/ask/questions/sells").text
    state = teach.state(profile.load(), 0)
    done = {r["name"] for g in state["groups"] for r in g["rows"] if r["done"]}
    assert {"company", "sells", "offer", "buyers", "skip", "proof", "voice", "words", "rules", "sign", "call"} <= done and state["next"] not in done
    page.press("/do/ask/questions/problem", problem="They have no time for videos.")
    page.press("/do/meet/options", type=["sales"], weekday=["1"], minutes_discovery="15", minutes_sales="45", minutes_followup="15", mode="phone", from1="11:00", to1="12:00", buffer="5", template="sales")  # fmt: skip
    now = json.loads(paths.settings().read_text())
    assert {k: now[k] for k in old} == old and now["problem"] == "They have no time for videos." and now["meet"]["minutes"]["sales"] == 45


def test_answers_of_the_first_talk_are_in_ask(home):
    page = Page()
    until(page, "email")
    for name in ("company", "sells", "offer", "voice", "proof"):
        words = next(iter(ANSWERS["client" if name == "buyers" else name].values())).split("\n")[0]
        assert words in page.get(f"/ask/questions/{name}").text


def test_all_questions_first_means_the_first_talk_is_over(home, conn):
    page = Page()
    assert "Or answer all 22 questions now" in page.get("/welcome").text and page.get("/ask").status_code == 200
    typed = {"company": {"brand_name": "Paper Boat Films"}, "offer": {"offer": "We plan and edit one short film."}, "buyers": {"target_client": "Small shops."},
             "voice": {"voice": "Warm."}, "sign": {"owner_name": "Robin Sample"}}  # fmt: skip
    for name, words in typed.items():
        page.press(f"/do/ask/questions/{name}", **words)
        assert page.get("/").url.path == "/welcome"
    page.press("/do/ask/questions/call", call_to_action="Can we do a short call this week?")
    assert page.get("/").url.path == "/" and db.note(conn, onboard.NOTE) == onboard.DONE


def test_the_middle_of_the_first_talk_goes_on_when_ask_changes_one_answer(home, conn):
    page = Page()
    until(page, "client")
    page.press("/do/ask/questions/sells", sells="Photos.")
    assert onboard.place(conn) == "client" and go(page, "client", target_client="Small shops.").url.path == "/ask/start/skip"


def test_two_notes_about_one_call_make_one_draft_that_only_you_can_send(me, conn, brand):
    page = Page()
    for title in ("Call one", "Call two"):
        got = page.press("/do/meet/note", referer="/meet", title=title, text="Secret zebra plan.", brand=str(brand), private="1").text
    rows = db.rows(conn, "SELECT * FROM drafts")
    assert "Copy the answer" in got and len(rows) == 1 and rows[0]["kind"] == "reply" and "zebra" not in rows[0]["body"] + rows[0]["why"]
    onboard.change(meet={"followup": False})
    conn.execute("DELETE FROM drafts")
    page.press("/do/meet/note", referer="/meet", title="Call three", text="More.", brand=str(brand))
    assert db.scalar(conn, "SELECT count(*) FROM drafts") == 0 and len(list(paths.knowledge().glob("*call-*"))) == 3


def test_next_and_skip_jump_over_what_is_answered(me, conn):
    page = Page()
    onboard.change(languages="English.", service_area="")
    assert page.press("/do/ask/questions/area", service_area="All of Europe.").url.path == "/ask/questions/skip"  # languages to buyers have an answer
    assert page.press("/do/ask/questions/skip", go="skip").url.path == "/ask/questions/problem"
    assert page.press("/do/ask/questions/approval", approval_rules="Samples").url.path == "/ask"


# The whole file as the version before wrote it, key by key. No value of it may change by itself.
BEFORE = {
    "brand_name": "Paper Kite Films", "owner_name": "Kim Sample", "sign_off": "Best,\nKim", "sells": "Short films for shops.",
    "offer": "We plan and edit one short film.", "target_client": "Small shops that sell lamps.", "skip_clients": "Big chains\nCar makers", "voice": "Calm and sure.",
    "proof": ["We made 12 films for a test shop.", "We work in a small team."], "rules": ["Never say that we used the product."],
    "call_to_action": "Can we do a short call this week?", "website": "https://kite.example.com", "price_words": ["A film starts at 10 dollars."],
    "banned_words": ["viral"], "words_min": 40, "words_max": 120, "followup_days": [5, 12], "accounts": [{"address": "kim@example.com", "daily_limit": 7}],
    "opens": 9, "closes": 17, "weekdays": [0, 2, 4], "daily_total": 12, "problem": "They have no time to make films.", "why_us": "One small team does all the work.",
    "price_range": "Secretrange, I say the sum after a call.", "price_never": ["day rate", "bulk deal"], "words_use": ["handmade", "small team"],
    "competitors": ["Example Reels", "Sample Video House"], "objections": ["We have no time = We do the rest.", "Maybe later = That is fine."],
    "faqs": ["Do you write the script? = Yes, and you read it first.", "Is 1+1=2? = Yes = always.", "A line without an answer", "What does it cost? = From 900 euros."],
    "service_area": "All of Spain.", "languages": "English and Spanish.", "social_links": ["https://social.example.com/kite"],
    "contact_rules": ["Never write to schools."], "approval_rules": ["Delivery dates"], "nothing_for": ["skip", "area"],
    "meet": {
        "types": ["sales", "followup"], "minutes": {"discovery": 20, "sales": 45, "followup": 15}, "mode": "phone", "booking_link": "https://kite.example.com/call",
        "weekdays": [1, 3], "windows": [["09:00", "11:00"], ["14:00", "16:00"]], "timezone": "Europe/Madrid", "buffer": 15, "joins": "Robin",
        "agenda": ["Why now?"], "template": "sales", "followup": False,
    },
    "size_min": 1000, "size_max": 9000, "size_currency": "coins", "size_small": "wait", "size_big": "tell", "size_unknown": "wait", "look_first": True,
}  # fmt: skip


NEW = {"own_subject": "", "own_email": "", "own_followup": "", "own_last": "", "own_message": "", "messages_per_day": 10}  # settings that came later


def test_all_22_answers_of_the_version_before_are_there_and_stay(home, conn):
    paths.settings().write_text(json.dumps(BEFORE, ensure_ascii=False, indent=2) + "\n")
    exclusions.add(brand="Paper Moon Candles", reason="A friend")
    exclusions.add(person="Tilda Quill")
    memory.keep("Zebra plan", "The secret zebra plan.", True)
    (paths.knowledge() / "private-old.md").write_text("# Old\n\nAn old zebra note.")
    approval.agent_wrote(conn, "Claude", "offer", "We film.")
    listed, notes = paths.exclusions().read_bytes(), {f.name: f.read_bytes() for f in paths.knowledge().rglob("*") if f.is_file()}
    unread, wrote = approval.to_read(conn), db.note(conn, approval.AGENT_WROTE)
    rest = lambda: (paths.exclusions().read_bytes(), {f.name: f.read_bytes() for f in paths.knowledge().rglob("*") if f.is_file()}, db.note(conn, approval.AGENT_WROTE))
    saved = lambda: json.loads(paths.settings().read_text())
    state = teach.state(profile.load(), 2)
    assert state["done"] == state["total"] == 22 and set(BEFORE) | set(NEW) == {f.name for f in fields(profile.Profile)}

    page = Page()
    for path in ("/", "/ask", "/teach", "/teach/learned", "/ask?q=zebra", "/setup", "/meet/options", *(f"/teach/{n}" for n in teach.NAMES)):
        assert page.get(path).status_code == 200, path
    assert saved() == BEFORE and rest() == (listed, notes, wrote) and approval.to_read(conn) == unread
    shown = html.unescape(page.get("/ask").text).casefold()
    for name, value in BEFORE.items():
        if name in {f for q in teach.QUESTIONS for f in q.fields}:
            lines = value if isinstance(value, list) else [value]
            assert all(part.strip(" .").casefold() in shown for x in lines for part in x.replace("=", "\n").split("\n")), name
    assert len(memory.find("zebra")) == 2 and "claude wrote these answers: your offer." in shown

    page.press("/do/ask/questions/problem", go="next", problem="They film once a year.")  # one answer changes, and nothing else
    now = NEW | BEFORE | {"meet": BEFORE["meet"] | {"speech": "en-US"}}  # the option that came later stands there with its first choice
    assert saved() == now | {"problem": "They film once a year."} and rest() == (listed, notes, wrote)
    page.press("/do/ask/answer", question="Do you film at night?", answer="Yes, we do.")
    want = now | {"problem": "They film once a year.", "faqs": [*BEFORE["faqs"], "Do you film at night? = Yes, we do."]}
    assert saved() == want and rest() == (listed, notes, wrote)
    choice.save(way="claude")
    assert agent.do("status", {}, "Claude")["setup"]["done"] == 22 and saved() == want
