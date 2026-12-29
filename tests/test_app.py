from __future__ import annotations

import json
import re
import socket
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from ai import GOOD_AUDIT, fake, ready
from fastapi.testclient import TestClient

from brain import (
    NAME,
    approval,
    auditor,
    clock,
    db,
    exclusions,
    keys,
    lanes,
    memory,
    onboard,
    paths,
    profile,
    scout,
    sender,
    share,
    writer,
)
from brain import app as web_app
from brain.app import create_app

HERE = "http://127.0.0.1:8791"
PASSWORD = "abcdefghijklmnop"
BAD = "<script>alert(1)</script>"
REAL_POPEN = subprocess.Popen  # only for the test that runs our own page script


class Page:
    """A browser on this Mac: it takes the form token from the app and says from which page a button was pressed."""

    def __init__(self) -> None:
        self.app = create_app()
        self.web = TestClient(self.app, base_url=HERE, client=("127.0.0.1", 50000))

    def get(self, path, **more):
        return self.web.get(path, **more)

    def press(self, path, *, referer="/", token=None, headers=None, follow=True, **data):
        given = {"origin": HERE, "referer": HERE + referer, "sec-fetch-site": "same-origin"} | (headers or {})
        form = {"form_token": self.app.state.form_token if token is None else token} | data
        return self.web.post(path, data=form, headers=given, follow_redirects=follow)

    def work(self, path, *, referer="/"):
        """Presses a button for slow work, waits, and gives back the next page."""
        assert self.press(path, referer=referer, follow=False).status_code == 303
        self.rest()
        return self.get(referer).text

    def rest(self):
        """Waits until the slow work is done."""
        for _ in range(500):
            if not self.get("/busy").json()["working"]:
                return
            time.sleep(0.01)
        pytest.fail("The work did not end.")


@pytest.fixture(autouse=True)
def jobs_end(monkeypatch):
    """No slow work may outlive its test, because then it would find the real data folder of this Mac."""
    yield
    for t in threading.enumerate():
        if t.name == "job":
            t.join(10)
            assert not t.is_alive()


@pytest.fixture(autouse=True)
def alone(monkeypatch):
    """No test of the pages may reach a network or start a program."""
    real = socket.socket.connect

    def connect(self, where):
        if self.family != socket.AF_UNIX:
            raise AssertionError(f"A test wanted the network: {where}")
        return real(self, where)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: pytest.fail("A test started a program."))


@pytest.fixture
def page(me):
    return Page()


def one(conn, sql, *args):
    return db.scalar(conn, sql, *args)


# Pages


@pytest.mark.parametrize("path, words", [
    ("/", "Your next step"), ("/scout", "Add one brand"), ("/writer", "Read each text"), ("/writer?show=approved", "With your yes"), ("/sender", "The Sender rests"),
    ("/auditor", "Check any words"), ("/meet", "Call assistant"), ("/ask", "Add a note"), ("/ask/questions/faqs", "What do people often ask you?"), ("/meet/options", "Meet options"), ("/ask?q=offer", "Your question"),
    ("/connect", "Connect your brain"), ("/setup", "Settings"), ("/welcome/ready", "Your Brain is set for Paper Boat Films"),
])  # fmt: skip
def test_each_page_opens_with_and_without_data(page, conn, path, words):
    assert (got := page.get(path)).status_code == 200 and words in got.text
    b = conn.execute("INSERT INTO brands(name,contact_email,status,created_at) VALUES ('Clay','m@clay.example.com','good','2030')").lastrowid
    conn.execute("INSERT INTO drafts(brand_id,kind,to_email,subject,body,created_at) VALUES (?,'first','m@clay.example.com','Hi','Short','2030')", (b,))
    conn.execute("INSERT INTO replies(brand_id,text,created_at) VALUES (?,'Yes please','2030')", (b,))
    assert page.get(path).status_code == 200


def test_the_page_of_a_brand_and_a_brief_for_a_call(page, brand, draft):
    assert "Clay &amp; Moon" in page.get(f"/brands/{brand}").text
    assert "Call with Clay &amp; Moon" in page.get(f"/meet?brand={brand}").text


def test_who_you_want_and_who_you_skip_stand_next_to_the_decision(page, conn, brand):
    onboard.change(skip_clients="Big <chains>", sells="Short films")
    conn.execute("UPDATE brands SET status='new'")
    html = page.get(f"/brands/{brand}").text
    assert "You skip: Big &lt;chains&gt;" in html and "You look for: Small shops" in html
    assert "What you sell:\nShort films" in page.get(f"/meet?brand={brand}").text


def test_health_and_unknown_pages(page):
    assert page.get("/health").json()["app"] == NAME == "perimystic-sales-sq"
    for path in ("/nope", "/brands/999", "/welcome/nope", "/docs", "/openapi.json"):
        assert page.get(path).status_code == 404


def test_the_name_of_the_app_is_right_on_each_page(page):
    for path in ("/", "/setup", "/welcome/ready", "/ask/start/company"):
        html = re.sub(r'<section class="card" id="share".*?</section>', "", page.get(path).text, flags=re.S)  # this part names who gets the data
        html = re.sub(r'<aside id="perimystic-card".*?</aside>', "", html, flags=re.S)  # and this one names who made the app
        assert "Perimystic Sales SQ" in html and NAME.split("-")[0] not in html.replace("Perimystic Sales SQ", "").lower() and "\u2014" not in html


def test_safe_headers_and_no_code_inside_the_page(page):
    for path in ("/setup", "/connect", "/welcome/ready", "/ask/start/voice", "/welcome/terms"):
        got = page.get(path)
        assert "default-src 'none'" in got.headers["content-security-policy"] and got.headers["cache-control"] == "no-store"
        assert not re.search(r"<script(?! src=)|\son\w+=|\sstyle=", got.text)


# The gate


@pytest.mark.parametrize("host", ["evil.example.com", "127.0.0.1.example.com", "192.168.1.5:8791", ""])
def test_a_foreign_host_gets_nothing(page, host):
    assert page.get("/", headers={"host": host}).status_code == 403
    assert page.press("/do/sender/stop", headers={"host": host}).status_code == 403


def test_another_computer_or_a_proxy_gets_nothing(page):
    assert TestClient(page.app, base_url=HERE, client=("192.168.1.9", 5)).get("/").status_code == 403
    assert page.get("/", headers={"x-forwarded-for": "1.1.1.1"}).status_code == 403


def every_action(app):
    out = []

    def walk(routes, prefix=""):
        for r in routes:
            if inner := getattr(r, "original_router", None):
                walk(inner.routes, prefix)
            elif "POST" in (getattr(r, "methods", None) or ()):
                out.append(re.sub(r"\{\w+\}", "1", r.path))

    walk(app.routes)
    return sorted(set(out))


def test_each_button_needs_the_token_and_our_own_page(page, conn, draft):
    actions = every_action(page.app)
    assert len(actions) >= 28 and all(a.startswith("/do/") for a in actions)
    before = "\n".join(conn.iterdump())
    for path in actions:
        path = path.replace("/welcome/1", "/welcome/sells")
        assert page.press(path, token="").status_code == 403, path
        assert page.press(path, token="wrong").status_code == 403, path
        assert page.press(path, headers={"origin": "https://evil.example.com"}).status_code == 403, path
        assert page.press(path, headers={"origin": "null"}).status_code == 403, path
        assert page.press(path, headers={"sec-fetch-site": "cross-site"}).status_code == 403, path
        assert page.web.post(path, data={"form_token": page.app.state.form_token}).status_code == 403, path  # no origin, no referer
        if "check-text" not in path and "/do/answer" != path:
            assert page.get(path).status_code in (404, 405), path  # a link never presses a button
    assert "\n".join(conn.iterdump()) == before


def test_too_much_is_refused(page):
    assert page.press("/do/note", title="x", text="y" * 1_100_000).status_code == 413


@pytest.mark.parametrize("came, lands, path, typed, say", [
    ("/do/check-text", "/auditor", "/do/reply", {"brand": "", "text": "Zebra words from them."}, "Pick the brand and paste what they wrote."),
    ("/do/answer", "/ask", "/do/note", {"title": "", "text": "Zebra words of mine."}, "Give the note a name and some text."),
])  # fmt: skip
def test_an_error_after_a_check_keeps_the_page_and_the_typed_words(page, came, lands, path, typed, say):
    got = page.press(path, referer=came, **typed)
    assert got.url.path == lands and say in got.text and typed["text"] in got.text


def test_a_reply_that_is_saved_after_a_check_ends_on_auditor(page, brand):
    got = page.press("/do/reply", referer="/do/check-text", brand=str(brand), text="Tell me more.")
    assert got.url.path == "/auditor" and "Draft an answer" in got.text
    assert page.press("/do/reply", referer="/do/drafts/1/edit", brand="", text="x").url.path == "/"  # no other address of a button is a page


def test_a_message_never_comes_from_a_link_and_back_stays_here(page):
    assert "Pay now" not in page.get("/?m=Pay+now").text
    for bad in ("//evil.example.com/x", "/do/sender/start"):
        to = page.press("/do/sender/resume", referer=bad, follow=False).headers["location"]
        assert urlsplit(to).netloc == "" and to.startswith("/?m=")


# Settings


def test_the_company_form_saves_and_keeps_wrong_input(page):
    typed = {
        "brand_name": "Paper Kite", "owner_name": "Robin Sample", "sells": "Films", "offer": "One film", "target_client": "Shops",
        "skip_clients": "Big chains", "voice": "Calm", "proof": "One\nTwo", "rules_text": "Be kind", "call_to_action": "Shall we talk?",
    }  # fmt: skip
    assert "now works for Paper Kite" in page.press("/do/profile", referer="/setup", **typed).text
    me = profile.load()
    assert (me.sells, me.skip_clients, me.proof, me.rules) == ("Films", "Big chains", ["One", "Two"], ["Be kind"])
    assert me.accounts[0].address == "robin@example.com"  # the rest stays
    got = page.press("/do/profile", referer="/setup", **typed | {"words_min": "many", "brand_name": "Not Yet"})
    assert "whole number" in got.text and "Not Yet" in got.text and profile.load().brand_name == "Paper Kite"


def test_sending_hours_and_accounts(page):
    page.press("/do/sending", referer="/setup", opens="9", closes="17", daily_total="12", followups="5, 9", weekday=["0", "2"])
    me = profile.load()
    assert (me.opens, me.closes, me.daily_total, me.followup_days, me.weekdays) == (9, 17, 12, [5, 9], [0, 2])
    page.press("/do/account", address="New@example.com", limit="7")
    page.press("/do/account", address="new@example.com", limit="8")
    assert [(a.address, a.daily_limit) for a in profile.load().accounts][-1] == ("new@example.com", 8)
    assert "whole number" in page.press("/do/account", address="new@example.com", limit="900").text
    page.press("/do/account/remove", address="new@example.com")
    assert len(profile.load().accounts) == 2


def test_the_account_password_and_test(page, monkeypatch):
    got = page.press("/do/account/password", referer="/setup", address="robin@example.com", password=PASSWORD)
    assert "saved in the Keychain" in got.text and PASSWORD not in got.text
    got = page.press("/do/account/password", referer="/setup", address="robin@example.com", password="normal-password")
    assert "not an app password" in got.text and "normal-password" not in got.text
    asked = []
    monkeypatch.setattr(sender, "test_account", lambda a, conn=None: asked.append(a) or {"ok": len(asked) == 1, "say": "Said."})
    assert "robin@example.com works" in page.press("/do/account/test", address="robin@example.com").text
    assert "does not work now" in page.press("/do/account/test", address="robin@example.com").text


def test_an_ai_key_goes_to_the_keychain_and_never_to_the_page(page, monkeypatch):
    key = "fake-key-for-tests-0001"
    got = page.press("/do/ai-key", referer="/setup", name="groq", key=key)
    assert "key saved" in got.text and key not in got.text and keys.saved(lanes.plan()["providers"]["groq"])
    assert key not in page.get("/welcome/ai").text + page.get("/welcome/ready").text
    assert key not in page.press("/do/ai-key", referer="/setup", name="groq", key=key + " \"x").text
    assert "not on the list" in page.press("/do/ai-key", name="nope", key=key).text
    monkeypatch.setattr(lanes, "test", lambda name, n: {"ok": True, "say": "It works.", "busy": False})
    assert "Groq works" in page.press("/do/ai-test", name="groq").text
    assert "no key yet" in page.press("/do/ai-test", name="gemini").text
    assert "Remove key" in page.get("/connect").text
    assert "The Groq key is gone from the Keychain" in page.press("/do/ai-key/remove", referer="/connect", name="groq").text
    assert not keys.saved(lanes.plan()["providers"]["groq"]) and "Remove key" not in page.get("/connect").text


def test_the_do_not_contact_list_grows_and_shrinks(page, conn, draft):
    assert "1 waiting text was stopped" in page.press("/do/never", referer="/setup", brand="Clay & Moon", reason="Asked us").text
    assert one(conn, "SELECT status FROM drafts") == "blocked"
    row = exclusions.read()[0]
    assert "Off the list" in page.press("/do/never/remove", referer="/setup", **row).text and exclusions.read() == []
    assert one(conn, "SELECT status FROM drafts") == "blocked"
    assert "Write a brand" in page.press("/do/never", referer="/setup").text


def test_a_broken_list_is_said_on_the_page_and_stops_the_yes(page, conn, draft):
    mark = approval.mark(db.one(conn, "SELECT * FROM drafts"))
    paths.exclusions().write_text("wrong\n")
    assert "Until then no email gets a yes" in page.get("/").text
    page.press("/do/approve", item=f"{draft}:{mark}")
    assert one(conn, "SELECT status FROM drafts") == "ready"


# Scout


def test_brands_and_facts(page, conn):
    assert "is on your list" in page.press("/do/brand", referer="/scout", name="Clay & Moon", website="https://claymoon.example.com").text
    b = one(conn, "SELECT id FROM brands")
    assert "1 brands added" in page.press("/do/import", referer="/scout", text="brand\nOak Table Shop\n").text
    page.press(f"/do/brands/{b}/contact", contact_name="Mira", contact_email="mira@claymoon.example.com")
    assert one(conn, "SELECT contact_email FROM brands WHERE id=?", b) == "mira@claymoon.example.com"
    assert "not written like" in page.press(f"/do/brands/{b}/contact", contact_email="mira").text
    page.press(f"/do/brands/{b}/fact", text="The lamp is made by hand.")
    f = one(conn, "SELECT id FROM facts")
    page.press(f"/do/facts/{f}/remove")
    assert one(conn, "SELECT active FROM facts") == 0
    page.press(f"/do/brands/{b}/decide", status="good")
    assert one(conn, "SELECT status FROM brands WHERE id=?", b) == "good"
    assert page.press("/do/brands/999/decide", status="good").status_code == 404


def test_a_person_on_the_list_is_not_saved(page, conn, brand):
    exclusions.add(email="no@claymoon.example.com")
    conn.execute("UPDATE brands SET contact_email=''")
    page.press(f"/do/brands/{brand}/contact", contact_email="no@claymoon.example.com")
    assert one(conn, "SELECT contact_email FROM brands") == ""


def test_a_follow_up_to_the_old_address_loses_its_yes_and_the_page_says_so(page, conn, draft, brand):
    later = conn.execute(
        "INSERT INTO drafts(brand_id,kind,parent_id,to_email,subject,body,created_at) SELECT brand_id,'followup',id,to_email,'Re: '||subject,body,created_at FROM drafts WHERE id=?",
        (draft,)).lastrowid  # fmt: skip
    get = lambda: db.one(conn, "SELECT * FROM drafts WHERE id=?", later)
    conn.execute("UPDATE drafts SET status='rejected' WHERE id=?", (draft,))
    approval.approve(conn, later, approval.mark(get()))
    to, old = f"/do/brands/{brand}/contact", "A follow-up still has the old address. Say no to it, or save the old address again."
    assert old not in page.press(to, contact_name="Mira", contact_email="Mira@claymoon.example.com").text and get()["status"] == "approved"
    assert old in page.press(to, contact_name="Mira", contact_email="new@claymoon.example.com").text
    assert (get()["status"], get()["to_email"], get()["approved_mark"]) == ("ready", "mira@claymoon.example.com", None)
    assert old in page.press(to, contact_name="Mira S", contact_email="new@claymoon.example.com").text, "it stays true until you say no"
    approval.move(conn, later, "rejected")
    assert old not in page.press(to, contact_name="Mira", contact_email="new@claymoon.example.com").text


@pytest.mark.parametrize("row", [{"brand": "Clay & Moon"}, {"domain": "claymoon.example.com"}, {"email": "mira@claymoon.example.com"}, {"person": "Mira Sample"}])
def test_the_data_of_a_listed_person_can_be_emptied(page, conn, brand, row):
    exclusions.add(**row)
    to = f"/do/brands/{brand}/contact"
    kept = lambda: tuple(db.one(conn, "SELECT contact_name, contact_role, contact_email FROM brands"))
    assert "Nothing was saved" in page.press(to, contact_name="Mira Sample", contact_role="Boss", contact_email="mira@claymoon.example.com").text
    assert kept() == ("Mira Sample", "", "mira@claymoon.example.com")  # nobody new is added to a listed brand
    page.press(to, contact_name="", contact_email="mira@claymoon.example.com")
    assert kept() == ("", "", "mira@claymoon.example.com")
    assert "Saved" in page.press(to, contact_name="", contact_role="", contact_email="").text and kept() == ("", "", "")


def test_the_data_of_a_person_is_deleted_after_a_question(page, conn, brand, monkeypatch):
    html = page.get(f"/brands/{brand}").text
    form = re.search(rf'<form[^>]*action="/do/brands/{brand}/forget"[^>]*>', html)
    assert form and "data-ask=" in form[0] and "Delete this person&#39;s data" in html
    gone = []
    monkeypatch.setattr(scout, "forget_person", lambda c, b: gone.append(b), raising=False)
    dropped, copied = [], False
    monkeypatch.setattr(share, "forget", lambda b: dropped.append(b) or copied)
    got = page.press(f"/do/brands/{brand}/forget", referer=f"/brands/{brand}").text
    assert "are deleted" in got and "Perimystic has or may have a copy" not in got and gone == dropped == [brand]
    copied = True
    got = page.press(f"/do/brands/{brand}/forget", referer=f"/brands/{brand}").text
    assert "are deleted" in got and "Perimystic has or may have a copy" in got and "Ask Perimystic to delete that too." in got

    def refuse(c, b):
        raise ValueError("An email is on its way.")

    monkeypatch.setattr(scout, "forget_person", refuse, raising=False)
    got = page.press(f"/do/brands/{brand}/forget", referer=f"/brands/{brand}").text
    assert "An email is on its way." in got and "are deleted" not in got and len(dropped) == 2
    assert page.press("/do/brands/999/forget").status_code == 404


def test_after_the_button_the_person_is_gone_from_the_app(page, conn, brand, draft):
    conn.execute("INSERT INTO replies(brand_id,text,created_at) VALUES (?,'Delete my data','2030')", (brand,))
    exclusions.add(email="mira@claymoon.example.com")  # somebody on the list can be deleted too, and stays on the list
    assert "Mira" in page.get(f"/brands/{brand}").text
    assert "are deleted" in page.press(f"/do/brands/{brand}/forget", referer=f"/brands/{brand}").text
    for path in (f"/brands/{brand}", "/writer", "/writer?show=blocked", "/sender", "/auditor", f"/meet?brand={brand}"):
        assert "Mira" not in (html := page.get(path).text) and "Delete my data" not in html, path
    assert exclusions.read()[0]["email"] == "mira@claymoon.example.com"


def test_scout_reads_in_the_background_and_the_page_says_how_it_ended(page, brand, monkeypatch):
    monkeypatch.setattr(scout, "look", lambda c, b: {"facts": 2, "say": "2 facts found."})
    assert "2 facts found." in page.work(f"/do/brands/{brand}/look", referer="/scout")
    assert "2 facts found." not in page.get("/scout").text  # it is said one time


def test_only_one_slow_work_at_a_time(page, brand, monkeypatch):
    hold = threading.Event()
    monkeypatch.setattr(scout, "look", lambda c, b: hold.wait(5) and {"facts": 0, "say": "Read."})
    page.press(f"/do/brands/{brand}/look")
    try:
        assert "still busy" in page.press(f"/do/brands/{brand}/look").text and 'id="working"' in page.get("/scout").text
    finally:
        hold.set()
        page.rest()


# Writer, Auditor and Sender


def test_the_writer_makes_a_text_that_still_waits_for_you(page, conn, brand, monkeypatch):
    with monkeypatch.context() as m:
        m.setattr(scout, "standing", lambda c, b, me=None: ["Mark it as a good fit first."])
        assert "good fit first" in page.press(f"/do/brands/{brand}/write").text
    scout.add_fact(conn, brand, "The clay lamp is made by hand.")
    page.press(f"/do/brands/{brand}/write")
    page.rest()
    d = db.one(conn, "SELECT * FROM drafts")
    assert d["status"] == "ready" and d["approved_at"] is None and "made by hand" in d["body"]


def test_edit_move_and_audit(page, conn, draft):
    page.press("/do/approve", item=f"{draft}:{approval.mark(db.one(conn, 'SELECT * FROM drafts'))}")
    assert one(conn, "SELECT status FROM drafts") == "approved"
    page.press(f"/do/drafts/{draft}/edit", subject="New", body="New words")
    assert tuple(db.one(conn, "SELECT status, approved_mark, body FROM drafts")) == ("ready", None, "New words")
    page.rest()
    for to in ("parked", "rejected", "ready"):
        page.press(f"/do/drafts/{draft}/move", to=to)
        assert one(conn, "SELECT status FROM drafts") == to
    assert "not possible" in page.press(f"/do/drafts/{draft}/move", to="sent").text
    assert "Auditor found something" in page.work(f"/do/drafts/{draft}/audit", referer="/writer") and one(conn, "SELECT status FROM drafts") == "ready"


def test_new_words_are_read_again_and_marked_until_then(page, conn, draft, monkeypatch):
    ready()
    flagged = {**GOOD_AUDIT, "unsupported": [{"text": "We tripled their sales.", "why": "No proof."}]}
    http, seen = fake(audit=flagged)
    real, hold = auditor.audit, threading.Event()
    monkeypatch.setattr(auditor, "audit", lambda c, d: hold.wait(5) and real(c, d, http=http))
    old = db.one(conn, "SELECT * FROM drafts")
    words = old["body"].replace("Can we", "We tripled their sales.\n\nCan we")
    try:
        got = page.press(f"/do/drafts/{draft}/edit", referer="/writer", subject=old["subject"], body=words).text
        assert "Saved." in got and 'id="working"' in got and seen == []
        for path in ("/writer", "/sender"):
            assert "has not read these words yet" in page.get(path).text
    finally:
        hold.set()
        page.rest()
    assert len(seen) == 1 and one(conn, "SELECT status FROM drafts") == "ready"
    for path in ("/writer", "/sender"):
        html = page.get(path).text
        assert "has not read these words yet" not in html and "Not proven: " in html and "We tripled their sales." in html


def test_new_words_stay_marked_when_the_auditor_is_busy(page, conn, draft, monkeypatch):
    hold = threading.Event()
    monkeypatch.setattr(scout, "look", lambda c, b: hold.wait(5) and {"facts": 0, "say": "Read."})
    page.press("/do/brands/1/look")
    try:
        got = page.press(f"/do/drafts/{draft}/edit", referer="/writer", subject="New", body="New words").text
        assert "Saved." in got and "Press Ask the Auditor" in got and one(conn, "SELECT body FROM drafts") == "New words"
    finally:
        hold.set()
        page.rest()
    assert one(conn, "SELECT audit_json FROM drafts") == "" and "has not read these words yet" in page.get("/writer").text


def test_words_that_were_not_saved_start_no_audit(page, conn, draft, monkeypatch):
    monkeypatch.setattr(auditor, "audit", lambda c, d: pytest.fail("Nothing new to read."))
    assert "Write a subject" in page.press(f"/do/drafts/{draft}/edit", referer="/writer", subject="", body="x").text
    assert page.app.state.jobs.label == ""


def test_check_words_and_save_a_reply(page, conn, draft, brand):
    assert "looks like a price" in page.press("/do/check-text", text="It costs $500.").text
    assert page.get("/do/check-text").url.path == "/auditor"
    page.press("/do/reply", brand=str(brand), text="Please tell me more.")
    assert one(conn, "SELECT count(*) FROM replies") == 1 and one(conn, "SELECT status FROM drafts") == "blocked"
    assert "Pick the brand" in page.press("/do/reply", text="x").text
    page.press("/do/replies/1/answer")
    page.rest()
    assert one(conn, "SELECT status FROM drafts WHERE kind='reply'") == "ready"
    answer = db.one(conn, "SELECT * FROM drafts WHERE kind='reply'")
    page.press("/do/approve", item=f"{answer['id']}:{approval.mark(answer)}")
    assert one(conn, "SELECT status FROM drafts WHERE kind='reply'") == "ready"


def test_a_yes_counts_only_for_the_text_on_the_page(page, conn, draft):
    mark = approval.mark(db.one(conn, "SELECT * FROM drafts"))
    assert f"{draft}:{mark}" in page.get("/sender").text
    for item in ("", str(draft), f"{draft}:{'0' * 64}", f"999:{mark}"):
        page.press("/do/approve", item=item)
        assert one(conn, "SELECT status FROM drafts") == "ready"
    page.press("/do/approve")
    assert one(conn, "SELECT status FROM drafts") == "ready"
    assert "Nothing leaves until you press Start" in page.press("/do/approve", referer="/sender", item=f"{draft}:{mark}").text
    assert one(conn, "SELECT status FROM drafts") == "approved"


def test_nothing_is_sent_without_a_yes(page, conn, draft, monkeypatch):
    """The Sender starts only when an email with a yes waits, and opening pages or pressing other buttons starts nothing."""
    started = []
    monkeypatch.setattr(sender, "missing", lambda c: "")
    monkeypatch.setattr(sender, "open_box", lambda *a: pytest.fail("A mailbox was opened."))
    monkeypatch.setattr(sender.start, "__kwdefaults__", {"runner": lambda *a, **k: started.append(a)})
    for path in ("/", "/writer", "/sender", "/welcome/ready", "/setup"):
        page.get(path)
    assert "no email waits" in page.press("/do/sender/start").text and started == []
    assert sender.waiting(conn) == []
    page.press("/do/approve", item=f"{draft}:{approval.mark(db.one(conn, 'SELECT * FROM drafts'))}")
    assert started == []  # a yes alone does not start it
    page.press("/do/sender/start")
    assert len(started) == 1 and one(conn, "SELECT sent_at FROM drafts") is None


def test_a_yes_after_the_sender_ended_waits_for_your_press(page, conn, draft, monkeypatch):
    """What the page says after a yes is also true after the app was closed and opened again, also on a later day."""
    import uvicorn

    started = []
    monkeypatch.setattr(sender, "missing", lambda c: "")
    monkeypatch.setattr(sender.start, "__kwdefaults__", {"runner": lambda *a, **k: started.append(a)})
    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: None)
    item = lambda: f"{draft}:{approval.mark(db.one(conn, 'SELECT * FROM drafts'))}"
    assert "no email waits" in page.press("/do/sender/start").text
    assert db.note(conn, "sending_on") == ""  # nothing started, so nothing goes on
    page.press("/do/approve", item=item())
    page.press("/do/sender/start")
    with monkeypatch.context() as later:
        later.setattr(clock, "today", lambda: "2031-02-03")
        web_app.serve()
    assert len(started) == 2  # this yes was there when you pressed Start, so it goes on after a restart, also on another day
    page.press(f"/do/drafts/{draft}/move", to="ready")
    assert "Nothing leaves until you press Start" in page.press("/do/approve", item=item()).text
    web_app.serve()
    assert len(started) == 2
    page.press("/do/sender/start")
    approval.pause(conn, "Gmail sent a warning.")  # the Sender stopped by itself
    page.press("/do/sender/resume")
    web_app.serve()
    assert len(started) == 3
    page.press("/do/sender/start")

    def broken(c):
        raise OSError("no room on the disk")

    monkeypatch.setattr(sender, "go_on", broken)
    assert web_app.serve() == 0  # the app opens anyway


def test_open_again_goes_on_with_the_emails_that_the_page_named(page, conn, draft, monkeypatch):
    """One press after a stop, when the page said how many emails go out then. Any other number starts nothing."""
    started = []
    monkeypatch.setattr(sender, "missing", lambda c: "")
    monkeypatch.setattr(sender.start, "__kwdefaults__", {"runner": lambda *a, **k: started.append(a)})
    approval.approve(conn, draft, approval.mark(db.one(conn, "SELECT * FROM drafts")))
    approval.pause(conn, "Gmail sent a warning.")
    html = page.get("/sender").text
    assert "Then 1 email with your yes goes out, slowly." in html and re.search(r'name="others" value="1"', html)
    for wrong in ("", "0", "7"):
        assert "Press Start sending when you are ready" in page.press("/do/sender/resume", others=wrong).text and started == []
        approval.pause(conn, "Gmail sent a warning.")
    assert "Email is open again. Sending goes on with 1 email." in page.press("/do/sender/resume", others="1").text
    assert len(started) == 1 and db.note(conn, "sending_on") and not approval.paused(conn)
    approval.pause(conn, "Gmail sent a warning.")
    monkeypatch.setattr(sender, "missing", lambda c: "Test your Gmail first.")
    assert "But sending cannot start yet. Test your Gmail first." in page.press("/do/sender/resume", others="1").text and len(started) == 1


def test_the_sender_page_lists_what_went_out_day_by_day(page, conn, draft):
    assert "Day by day" not in page.get("/sender").text
    sender.setup(conn)
    for n, (day, state) in enumerate([("2030-01-02", "proven"), ("2030-01-02", "bounced"), ("2030-01-03", "unproven"), ("2030-01-04", "refused")]):
        conn.execute("INSERT INTO mail(draft_id,approved_at,brand,recipient,account,message_id,subject,state,day,at) VALUES (?,'x','b','m','robin@example.com',?,'s',?,?,'x')",
                     (n + 50, f"<{n}>", state, day))  # fmt: skip
    assert [tuple(d.values()) for d in sender.overview(conn)["history"]] == [("2030-01-03", 0, 1, 0), ("2030-01-02", 1, 0, 1)]
    html = page.get("/sender").text
    assert "1 sent and found in Sent, 1 came back" in html and "2030-01-04" not in html.split("Day by day")[1]


def test_the_sender_page_shows_today_against_both_limits(page, conn, draft):
    show = lambda: re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", page.get("/sender").text.split("Today against your limits")[1].split("</ul>")[0]))
    assert "All accounts 0 of 30" in show() and "robin@example.com 0 of 5" in show() and "studio@example.com 0 of 5" in show()
    sender.setup(conn)
    for n in range(5):  # one of them only maybe left
        conn.execute("INSERT INTO mail(draft_id,approved_at,brand,recipient,account,message_id,subject,state,day,at) VALUES (?,'x','b','m','robin@example.com',?,'s',?,?,'x')",
                     (n + 50, f"<{n}>", "unproven" if n else "proven", web_app.clock.today()))  # fmt: skip
    assert "All accounts 5 of 30" in show() and "robin@example.com 5 of 5 Full for today" in show() and "studio@example.com 0 of 5" in show()
    onboard.change(daily_total=5, accounts=[{"address": "robin@example.com", "daily_limit": 9}, {"address": "studio@example.com", "daily_limit": 0}])
    assert "All accounts 5 of 5 Full for today" in show() and "robin@example.com 5 of 9 " in show() and "studio@example.com 0 of 0 Off" in show()


def test_stop_and_open_again(page, conn, draft):
    page.press("/do/sender/stop")
    assert approval.paused(conn) and "Email is stopped" in page.press("/do/sender/start", referer="/sender").text
    page.press("/do/sender/resume")
    assert approval.paused(conn) == ""


# Notes


def test_notes_and_answers(page, monkeypatch):
    page.press("/do/note", title="../../Tea Shop", text="They like green tea.", private="1")
    page.press("/do/note", title="../../Tea Shop", text="Second note.", private="1")
    made = sorted(p.name for p in paths.knowledge().glob("private-note-*"))
    assert len(made) == 2 and all(n.endswith(".md") and "/" not in n for n in made)
    assert "green tea" in page.get("/ask?q=green+tea").text
    assert "Give the note a name" in page.press("/do/note", title="x").text

    def off(q, found):
        raise lanes.LanesOff("off")

    monkeypatch.setattr(memory, "answer", off)
    assert "No AI model is ready" in page.press("/do/answer", q="green tea").text
    monkeypatch.setattr(memory, "answer", lambda q, found: [{"text": BAD}])
    assert BAD not in page.press("/do/answer", q="green tea").text
    assert "Write a question first" in page.press("/do/answer", q=" ").text


# Escaping


def test_all_data_is_escaped_on_every_page(page, conn, brand, draft):
    conn.execute("UPDATE brands SET name=?, category=?, notes=?, scout_say=?, website='javascript:alert(1)'", (BAD,) * 4)
    conn.execute("UPDATE drafts SET subject=?, body=?, why=?, made_by=?", (BAD,) * 4)
    conn.execute("INSERT INTO facts(brand_id,kind,text,source,created_at) VALUES (?,?,?,'javascript:alert(1)','2030')", (brand, BAD, BAD))
    conn.execute("INSERT INTO replies(brand_id,text,created_at) VALUES (?,?,'2030')", (brand, BAD))
    db.step(conn, "Scout", BAD)
    exclusions.add(person=f"X {BAD}", reason=BAD)
    profile.save(profile.make({**__import__("conftest").ME, "offer": BAD, "sells": BAD, "voice": BAD, "proof": [BAD]}))
    paths.knowledge().joinpath("note-x.md").write_text(f"# {BAD}\n\nzebra {BAD}\n")
    paths_ = ["/", "/scout", f"/scout?q={BAD}", "/writer", "/sender", "/auditor", f"/meet?brand={brand}", "/ask?q=zebra", "/setup", f"/brands/{brand}",
              "/welcome/ready", "/ask/start/sells", "/ask/start/proof", "/ask/start/never", "/connect", "/welcome/ai"]  # fmt: skip
    for path in paths_:
        html = page.get(path)
        assert html.status_code == 200 and BAD not in html.text and 'href="javascript:' not in html.text, path
    assert BAD not in page.press("/do/check-text", text=f"</textarea>{BAD}").text


def test_the_real_modules_have_the_names_that_the_pages_call():
    for module, names in ((writer, "write_first write_followups draft_reply sample"), (auditor, "audit add_reply"), (memory, "learn find answer"),
                          (scout, "add_brand import_csv add_fact remove_fact look decide standing")):  # fmt: skip
        assert all(callable(getattr(module, n, None)) for n in names.split())


def test_the_writer_page_offers_only_brands_it_may_write_to(page, conn, brand, draft):
    offered = lambda: f"/do/brands/{brand}/write" in page.get("/writer").text
    assert not offered()
    page.press(f"/do/drafts/{draft}/move", to="parked")
    assert not offered()
    page.press(f"/do/drafts/{draft}/move", to="rejected")
    assert offered()
    conn.execute("INSERT INTO replies(brand_id,text,created_at) VALUES (?,'Hello','2030')", (brand,))
    assert not offered()


def test_orders_for_an_ai_are_shown_and_not_called_fine(page, conn, draft):
    said = '{"ai": {"unsupported": [], "too_generic": [], "real_reason": true, "injection_suspected": %s}}'
    conn.execute("UPDATE drafts SET audit_json=?", (said % "true",))
    html = page.get("/writer").text
    assert "may hold orders for an AI" in html and "Nothing wrong found" not in html
    conn.execute("UPDATE drafts SET audit_json=?", (said % "false",))
    assert "Nothing wrong found" in page.get("/writer").text


def test_your_own_rules_are_shown_and_the_page_says_when_nobody_read_them(page, conn, draft):
    save = lambda **ai: conn.execute("UPDATE drafts SET audit_json=?", (json.dumps({"ai": {**GOOD_AUDIT, **ai} if ai else None}),))
    save(broken_rules=[f"Never say that we used the product. {BAD}"])
    for path in ("/writer", "/sender"):
        html = page.get(path).text
        assert "Breaks your rule: " in html and "Never say that we used the product." in html and "Nothing wrong found" not in html and BAD not in html
    assert "<details open><summary>Checks" in page.get("/writer").text
    save(broken_rules=[])
    assert "Nothing wrong found" in page.get("/writer").text
    save(model="x")  # an audit from before the rules were read
    assert "Your own rules were not checked" in page.get("/writer").text
    save()
    html = page.get("/writer").text
    assert "No AI read this text" in html and "has not read these words yet" not in html
    lead = page.get("/auditor").text
    assert "against your rules" not in lead and "own rules only with an AI." in lead


def test_a_pasted_key_that_is_not_saved_is_never_lost_in_silence():
    """The real script of the pages, run by macOS with a small stand-in for the page."""
    if not Path("/usr/bin/osascript").exists():
        pytest.skip("Only on a Mac.")
    stand_in = """
    let handlers = {}, asked = [], answer = false, stopped = 0;
    const own = {dataset: {}, method: "post", querySelectorAll: () => []}, other = {dataset: {}, method: "post", querySelectorAll: () => []};
    const key = {value: "", form: own, focus() {}};
    const document = {addEventListener: (n, f) => { handlers[n] = f; }, getElementById: () => null,
      querySelectorAll: (q) => q === 'input[name="key"]' ? [key] : []};
    const window = {addEventListener() {}, confirm: (t) => { asked.push(t); return answer; }}, setTimeout = () => 0;
    """
    tries = """
    const press = (form) => { stopped = 0; handlers.submit({target: form, preventDefault() { stopped = 1; }}); return stopped; };
    const out = [press(other)]; key.value = " fake-key ";
    out.push(press(other), press(own)); answer = true; out.push(press(other), asked.length, asked[0]); JSON.stringify(out);
    """
    script = Path(web_app.__file__).with_name("static").joinpath("brain.js").read_text()
    run = REAL_POPEN(["/usr/bin/osascript", "-l", "JavaScript", "-e", stand_in + script + tries], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    out, wrong = run.communicate(timeout=20)
    assert run.returncode == 0, wrong
    *said, words = json.loads(out)
    assert said == [0, 1, 0, 0, 2] and "Save key" in words


UNSAVED = """
const window = {addEventListener() {}}, setTimeout = () => 0, location = {reload() {}}, fetch = async () => { throw 1; };
const banner = {dataset: {}}, box = {type: "checkbox", checked: true, defaultChecked: true}, text = {type: "text", value: "a", defaultValue: "a"};
const pick = {type: "select-one", value: "", options: [{value: ""}, {value: "3"}]};
const document = {addEventListener() {}, getElementById: (x) => x === "working" ? banner : null,
  querySelectorAll: (q) => q.startsWith("textarea") ? [box, text, pick] : []};
"""
UNSAVED_TRIES = """
const out = [unsaved()];
box.checked = false; out.push(unsaved()); box.checked = true;
text.value = "b"; out.push(unsaved()); text.value = "a";
pick.value = "3"; out.push(unsaved()); pick.value = "";
banner.dataset.kept = "1"; out.push(unsaved()); JSON.stringify(out);
"""


def test_the_page_never_renews_itself_over_a_tick_or_words_that_are_not_saved(page, brand, draft, monkeypatch):
    """A renewed page would tick again what you took off, just before "Yes to the ticked emails"."""
    hold = threading.Event()
    monkeypatch.setattr(scout, "look", lambda c, b: hold.wait(5) and {"facts": 0, "say": "Read."})
    page.press(f"/do/brands/{brand}/look")
    try:
        assert "data-kept" not in page.get("/writer").text
        got = page.press(f"/do/drafts/{draft}/edit", referer="/writer", subject="", body="My new words").text
        assert "My new words" in got and re.search(r'id="working"[^>]* data-kept="1"', got)
    finally:
        hold.set()
        page.rest()
    if not Path("/usr/bin/osascript").exists():
        pytest.skip("Only on a Mac.")
    script = Path(web_app.__file__).with_name("static").joinpath("brain.js").read_text()
    run = REAL_POPEN(["/usr/bin/osascript", "-l", "JavaScript", "-e", UNSAVED + script + UNSAVED_TRIES], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    out, wrong = run.communicate(timeout=20)
    assert run.returncode == 0, wrong
    assert json.loads(out) == [False, True, True, True, True]


def test_a_very_long_text_is_refused_and_kept_and_never_checked(page, conn, draft, monkeypatch):
    old = one(conn, "SELECT body FROM drafts")
    long = "one " * 5000
    monkeypatch.setattr(web_app.rules, "check_text", lambda *a: pytest.fail("This can freeze the app."))
    assert "too long" in page.press("/do/check-text", referer="/auditor", text=long).text
    got = page.press(f"/do/drafts/{draft}/edit", referer="/writer", subject="Hi", body=long).text
    assert "too long" in got and long.strip() in got and one(conn, "SELECT body FROM drafts") == old


SETTINGS = {"brand_name": "Paper Kite", "owner_name": "Robin Sample", "offer": "We film one short clip.", "target_client": "Shops", "voice": "Calm",
            "call_to_action": "Shall we talk?"}  # fmt: skip


def test_set_up_refuses_what_it_cannot_keep_and_loses_no_words(page):
    for name in ("rules_text", "proof", "banned_words", "price_words"):
        got = page.press("/do/profile", referer="/setup", **SETTINGS, **{name: "\n".join(f"line {n}" for n in range(51))})
        assert "50 short lines" in got.text and "line 50" in got.text, name
    got = page.press("/do/profile", referer="/setup", **SETTINGS | {"sells": "x" * 2100})
    assert got.status_code == 200 and "too long" in got.text and "x" * 2100 in got.text
    assert profile.load().brand_name == "Paper Boat Films"


def test_set_up_says_when_an_offer_can_never_get_a_yes(page):
    got = page.press("/do/profile", referer="/setup", **SETTINGS | {"offer": "A free audit of your website."}).text
    assert "cannot get a yes" in got and "free audit" in got and profile.load().offer == "A free audit of your website."
    assert "cannot get a yes" not in page.press("/do/profile", referer="/setup", **SETTINGS).text


def test_an_audit_from_before_your_new_rules_is_not_called_fine(page, conn, draft, monkeypatch):
    audit = json.dumps({"at": "2030-01-01T10:00:00+00:00", "ai": {**GOOD_AUDIT, "broken_rules": []}})
    conn.execute("UPDATE drafts SET audit_json=?", (audit,))
    assert "Nothing wrong found" in page.get("/writer").text
    now = "2030-01-01T11:00:00+00:00"
    monkeypatch.setattr(web_app.clock, "iso", lambda at=None: now)
    page.press("/do/welcome/voice", referer="/welcome/voice", voice="Very calm.")  # the Auditor does not look at the voice
    assert "Nothing wrong found" in page.get("/writer").text
    page.press("/do/welcome/rules", referer="/welcome/rules", rules="Never ask for a call.")
    for path in ("/writer", "/sender"):
        html = page.get(path).text
        assert "Nothing wrong found" not in html and "You changed your answers after" in html, path
    conn.execute("UPDATE drafts SET audit_json=?", (audit.replace("T10", "T12"),))
    assert "Nothing wrong found" in page.get("/writer").text


def test_new_follow_ups_are_read_by_the_auditor(page, conn, draft, monkeypatch):
    def made(c):
        c.execute("INSERT INTO drafts(brand_id,kind,parent_id,to_email,subject,body,created_at) SELECT brand_id,'followup',id,to_email,subject,body,'2030' FROM drafts")
        return 1

    monkeypatch.setattr(writer, "write_followups", made)
    said = page.get("/").text  # it is said one time, and quick work can be done before this first page is
    page.rest()
    assert json.loads(one(conn, "SELECT audit_json FROM drafts WHERE kind='followup'"))["rules"] and not one(conn, "SELECT audit_json FROM drafts WHERE kind='first'")
    assert "The app read 1 follow-up" in said + page.get("/").text and "has not read these words yet" in page.get("/writer").text  # the first email was not touched
