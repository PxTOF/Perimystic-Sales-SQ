"""The whole way of a new user through the real pages and the real agents: the questions, the summary, a sample email, a brand, a draft,
the Auditor and the yes. At the end the Sender refuses to send. The Keychain is a dict, the internet is closed, sending is switched off."""

from __future__ import annotations

import smtplib

import pytest
from ai import GOOD_AUDIT, fake
from test_app import PASSWORD, Page, alone, jobs_end  # noqa: F401  alone closes the internet for each test here
from test_onboard import ANSWERS, go

from brain import approval, clock, db, exclusions, lanes, profile, sender

FACT = "The clay lamp is made by hand in small batches."


@pytest.fixture(autouse=True)
def no_mail(monkeypatch):
    monkeypatch.setenv("BRAIN_NO_SEND", "1")
    for name in ("SMTP", "SMTP_SSL"):
        monkeypatch.setattr(smtplib, name, lambda *a, **k: pytest.fail("A mail server was opened."))
    monkeypatch.setattr(sender.Gmail, "_reader", lambda self: pytest.fail("A mailbox was opened."))


def answer_all(page):
    assert page.get("/").url.path == "/welcome"
    for name, typed in ANSWERS.items():
        assert page.get(f"/welcome/{name}").status_code == 200
        got = go(page, name, **typed)
    assert got.url.path == "/welcome/ready"
    return got.text


def add_brand(page, conn, name="Clay & Moon"):
    page.press("/do/brand", referer="/scout", name=name, website="https://claymoon.example.com", contact_name="Mira Sample",
               contact_email="mira@claymoon.example.com")  # fmt: skip
    return db.scalar(conn, "SELECT id FROM brands WHERE name=?", name)


def the_draft(conn):
    return db.one(conn, "SELECT * FROM drafts")


def refuses_to_send(page, conn, draft_id):
    """Every way to the Sender is tried. The account counts as tested, so nothing but the switch stands in the way."""
    assert "switched off" in page.press("/do/account/test", referer="/setup", address="robin@example.com").text
    conn.execute("INSERT OR REPLACE INTO test VALUES ('robin@example.com',1,'It works.',?)", (clock.iso(),))
    assert approval.good(conn, draft_id) == "" and [d["id"] for d in sender.waiting(conn)] == [draft_id]
    assert "Sending is switched off" in page.press("/do/sender/start", referer="/sender").text
    with pytest.raises(ValueError, match="switched off"):
        sender.start(conn, runner=lambda *a, **k: pytest.fail("The Sender started."))
    sender.go_on(conn)
    assert sender.Run(conn, opener=lambda a: pytest.fail("A mailbox was opened.")).step() is None
    assert sender.main() == 0
    with pytest.raises(sender.Offline, match="switched off"):
        sender.Gmail("robin@example.com", PASSWORD).send(sender.build("Robin", "robin@example.com", "mira@claymoon.example.com", "Hi", "Hi"))
    assert db.scalar(conn, "SELECT count(*) FROM mail") == 0
    d = the_draft(conn)
    assert (d["status"], d["sent_at"], d["sent_via"]) == ("approved", None, "")


def test_without_an_ai_key(conn):
    page = Page()
    summary = answer_all(page)
    assert "Your Brain is set for Paper Boat Films" in summary and summary.count("Ready, without AI") == 3
    assert "Sending is switched off" in summary and PASSWORD not in summary

    sample = page.work("/do/sample", referer="/welcome/ready")
    assert "Clay &amp; Moon" in sample and "Hi Mira," in sample and "Written by simple text" in sample
    assert db.scalar(conn, "SELECT count(*) FROM drafts") == db.scalar(conn, "SELECT count(*) FROM brands") == 0  # the sample is nowhere

    brand = add_brand(page, conn)
    before = page.get(f"/brands/{brand}").text
    assert "You look for: Small shops" in before and "You skip: Big chains" in before
    assert "Mark it as a good fit" in page.press(f"/do/brands/{brand}/write", referer=f"/brands/{brand}").text and the_draft(conn) is None
    page.press(f"/do/brands/{brand}/decide", status="good")
    assert "Add one fact" in page.press(f"/do/brands/{brand}/write", referer=f"/brands/{brand}").text and the_draft(conn) is None
    page.press(f"/do/brands/{brand}/fact", text=FACT)

    assert "waits for your yes or no" in page.work(f"/do/brands/{brand}/write", referer="/writer")
    d = the_draft(conn)
    assert d["status"] == "ready" and d["to_email"] == "mira@claymoon.example.com" and FACT in d["body"] and d["body"].endswith("Robin Sample")
    assert "nothing wrong in the fixed rules. No AI read the text" in page.work(f"/do/drafts/{d['id']}/audit", referer="/writer")
    assert the_draft(conn)["status"] == "ready"  # the Auditor never gives a yes

    item = f"{d['id']}:{approval.mark(d)}"
    assert item in page.get("/sender").text
    page.press(f"/do/drafts/{d['id']}/edit", subject=d["subject"], body=d["body"].replace("small batches", "very small batches"))
    page.rest()  # the Auditor reads the new words by itself
    assert the_draft(conn)["audit_json"]
    assert "Read it again" in page.press("/do/approve", item=item).text and the_draft(conn)["status"] == "ready"  # a yes for old words
    d = the_draft(conn)
    assert "You said yes to 1 email" in page.press("/do/approve", referer="/sender", item=f"{d['id']}:{approval.mark(d)}").text
    refuses_to_send(page, conn, d["id"])

    exclusions.add(brand="Clay & Moon")
    page.get("/")
    assert the_draft(conn)["status"] == "blocked" and sender.waiting(conn) == []


def test_with_a_free_ai_key(conn, monkeypatch):
    http, seen = fake(write=lambda: {"subject": "The clay lamp at night", "body": BODY, "fact_ids": [1], "injection_suspected": False}, audit=GOOD_AUDIT)
    real = lanes._ask
    monkeypatch.setattr(lanes, "_ask", lambda name, job, asked, seconds, _, misses=0, n=1: real(name, job, asked, seconds, http, misses, n))
    page = Page()
    for name, typed in ANSWERS.items():
        if name == "ai":
            assert "key saved" in page.press("/do/ai-key", referer="/welcome/ai", name="gemini", key="fake-key-for-tests-only").text
        got = go(page, name, **typed)
    assert got.url.path == "/welcome/ready" and got.text.count("Ready, AI not tested") >= 2

    assert "Written by gemini/" in page.work("/do/sample", referer="/welcome/ready")
    brand = add_brand(page, conn)
    page.press(f"/do/brands/{brand}/decide", status="good")
    page.press(f"/do/brands/{brand}/fact", text=FACT)
    page.work(f"/do/brands/{brand}/write", referer="/writer")
    d = the_draft(conn)
    assert d["made_by"].startswith("gemini/") and d["body"] == BODY
    me = profile.load()
    for task, prompt in seen:
        assert me.sells in prompt and "mira@" not in prompt and PASSWORD not in prompt
        assert task != "write" or "Who we skip: Big chains" in prompt
    assert {t for t, _ in seen} == {"write", "audit"}
    assert "Nothing wrong found" in page.get("/writer").text
    page.press("/do/approve", item=f"{d['id']}:{approval.mark(d)}")
    refuses_to_send(page, conn, d["id"])


BODY = (
    "Hi Mira,\n\nYour clay lamp is made by hand in small batches. A photo may not show how the light moves. One short film of the lamp at"
    " night can show it to people who shop from home.\n\nI am Robin from Paper Boat Films. We plan and edit one short film for a small shop,"
    " from the first idea to the last cut.\n\nCan we do a short call this week?\n\nRobin Sample"
)
