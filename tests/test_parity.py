"""What the app promises, from one end to the other, each test named after its promise: the real pages and the real programs against an
invented mailbox, an invented Keychain and an invented internet. The small cases stand in the tests of each part."""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import httpx
import pytest
from ai import fake, ready
from test_app import Page, alone, jobs_end  # noqa: F401
from test_messages import FACT, GOOD, SAID, get, put, shop, yes
from test_scout import PAGES, site
from test_sender import (  # noqa: F401
    ALERT,
    MONDAY,
    ONE,
    SECRET,
    TWO,
    Imap,
    Smtp,
    accounts,
    bounce,
    follow,
    go,
    now,
    opener,
    post,
    rows,
    run,
    status,
    to,
    turns,
    write,
)

from brain import anytext, approval, db, exclusions, lanes, messages, paths, profile, scout, sender, size, web, writer

SRC = Path(sender.__file__).parent
HELD = "UPDATE drafts SET {}=? WHERE id=?"


def again(conn, opener, **more):  # noqa: F811
    """The Sender as a new program, as after a crash or a restart of the Mac."""
    return sender.Run(conn, opener=opener, sleep=lambda s: None, gap=lambda: 300, **more)


# Sender ----------------------------------------------------------------------------------------------------------------


@pytest.fixture
def program(conn, me, post, now, monkeypatch):  # noqa: F811
    """The real sending program with the real rules. Only Gmail, the clock and the start of a new process are invented."""
    def wait(seconds):
        now[0] += timedelta(seconds=seconds)

    class Awake:
        def __init__(self, *a, **k): ...
        def terminate(self): ...
        wait = terminate

    monkeypatch.setattr(sender.Gmail, "_smtp", lambda self: Smtp(post, self.address))
    monkeypatch.setattr(sender.Gmail, "_reader", lambda self: Imap(post, self.address))
    monkeypatch.setitem(sender.Run.__init__.__kwdefaults__, "sleep", wait)
    monkeypatch.setattr(sender.time, "sleep", wait)
    monkeypatch.setattr(sender.subprocess, "Popen", Awake)
    monkeypatch.setitem(sender.start.__kwdefaults__, "runner", lambda *a, **k: sender.main())
    for a in (ONE, TWO):
        sender.save_password(a, SECRET)
        assert sender.test_account(a, conn=conn, sleep=lambda s: None)["ok"] and post.sent[a].pop()


def test_sender_sends_by_itself_after_one_yes_to_the_ticked_emails(program, conn, post):  # noqa: F811
    page, ids = Page(), [write(conn, n, yes=False, subject=f"Mira, the clay lamp {'at night ' * n}") for n in (1, 2, 3)]
    assert not post.all()
    html = page.get("/sender").text
    items = re.findall(r'name="item" value="([^"]+)"', html)
    assert "Then the Sender sends them by itself, slowly." in html and len(items) == 3
    more = {k: re.search(rf'name="{k}" value="([^"]*)"', html)[1] for k in ("start", "others")}
    said = page.press("/do/approve", item=items, **more).text  # the last press of all
    assert "You said yes to 3 emails. Sending has started." in said
    assert sorted(m["To"] for m in post.all()) == [to(1), to(2), to(3)] and {status(conn, i) for i in ids} == {"sent"}
    for m in post.all():
        d = db.one(conn, "SELECT * FROM drafts WHERE to_email=?", m["To"])
        assert m["Subject"] == d["subject"] and m.get_content().replace("\r\n", "\n").strip() == d["body"], "exactly the words with the yes"
    at = [datetime.fromisoformat(r["at"]) for r in rows(conn)]
    assert all(200 <= (b - a).total_seconds() <= 470 for a, b in zip(at, at[1:], strict=False)), "3 to 7 minutes between two, and at most a minute to wake up"
    html = page.get("/sender").text
    assert [r["state"] for r in rows(conn)] == ["proven"] * 3 and html.count("Found in Sent.") == 3 and "3 sent and found in Sent" in html


def test_the_page_of_an_email_with_a_yes_says_that_the_owner_does_not_send_it(conn, run):  # noqa: F811
    write(conn, 1)
    html = Page().get("/writer?show=approved").text
    assert "You do not send this one. The Sender sends it by itself" in html and "Copy" not in html


def test_the_cap_of_the_day_and_of_each_account_hold(conn, run, post, now):  # noqa: F811
    accounts(3, 1, daily_total=9)
    for n in range(9):
        write(conn, n)
    turns(run, now, 40)
    assert [len(post.sent[a]) for a in (ONE, TWO)] == [3, 1]
    accounts(50, 50, daily_total=6)  # the owner changes both, and it counts at once
    turns(run, now, 40)
    assert len(post.all()) == 6


def test_never_list_hit_after_the_yes_and_a_lost_list_stops_all_accounts(conn, run, post, now):  # noqa: F811
    listed, left = write(conn, 1), write(conn, 2)
    exclusions.add(brand="Clay Shop 1")
    paths.exclusions().rename(paths.home() / "lost.csv")
    turns(run, now, 20)
    assert not post.all() and not rows(conn) and {status(conn, listed), status(conn, left)} == {"approved"}
    assert "The do-not-contact list is missing." in Page().get("/sender").text
    (paths.home() / "lost.csv").rename(paths.exclusions())
    go(run, now)
    assert [m["To"] for m in post.all()] == [to(2)] and status(conn, listed) == "blocked"


@pytest.mark.parametrize("what, new", [("body", "Other words"), ("subject", "Other"), ("to_email", "other@shop1.example.com")])
def test_changed_text_or_address_after_the_yes_is_not_sent(conn, run, post, now, what, new):  # noqa: F811
    i = write(conn, 1)
    conn.execute("DROP TRIGGER locked_text")  # as if somebody went around the lock of the database
    conn.execute(HELD.format(what), (new, i))
    turns(run, now, 5)
    assert not post.all() and "not the one you said yes to" in sender.overview(conn)["recent"][0]["say"]


def test_a_new_address_on_the_page_of_the_brand_takes_the_yes_back(conn, run, post, now):  # noqa: F811
    i, page = write(conn, 1), Page()
    brand = db.scalar(conn, "SELECT id FROM brands")
    said = page.press(f"/do/brands/{brand}/contact", contact_name="Kim Sample", contact_email="kim@shop1.example.com").text
    assert "1 email that waits has the new address now." in said and status(conn, i) == "ready"
    turns(run, now, 5)
    assert not post.all()
    page.press("/do/approve", item=f"{i}:{approval.mark(db.one(conn, 'SELECT * FROM drafts'))}")
    go(run, now)
    assert [m["To"] for m in post.all()] == ["kim@shop1.example.com"]


@pytest.mark.parametrize("mail", [ALERT, "bounce"])
def test_a_warning_or_one_bounce_stops_both_accounts_until_the_owner_opens_it(conn, run, post, now, opener, mail):  # noqa: F811
    for n in (1, 2, 3):
        write(conn, n)
    run.step()
    first = rows(conn)[0]
    post.inbox[first["account"]].append(bounce(first["recipient"]) if mail == "bounce" else mail)
    now[0] += timedelta(minutes=6)
    turns(run, now, 5), turns(again(conn, opener), now, 5)
    assert len(post.all()) == 1
    page = Page()
    html = page.get("/sender").text
    assert ("Google wrote to" if mail == ALERT else f"The email to {first['recipient']} came back.") in html and "Then press Open email again" in html
    assert "Email is stopped" in page.press("/do/sender/start", referer="/sender").text
    page.press("/do/sender/resume")
    go(again(conn, opener), now)
    assert len(post.all()) == 3 and not approval.paused(conn)


@pytest.mark.parametrize("left", [True, False])
def test_no_double_send_after_a_crash_or_a_restart(conn, run, post, now, opener, monkeypatch, left):  # noqa: F811
    write(conn, 1), write(conn, 2)
    real = sender.Gmail.send

    def crash(self, message):
        if left:
            real(self, message)
        raise KeyboardInterrupt

    with monkeypatch.context() as broken, pytest.raises(KeyboardInterrupt):
        broken.setattr(sender.Gmail, "send", crash)
        run.step()
    for _ in range(6):  # the owner opens it again each time, and the program is a new one each time
        approval.resume(conn)
        turns(again(conn, opener), now, 6)
    gone = [m["To"] for m in post.all()]
    assert gone.count(to(1)) == int(left) and gone.count(to(2)) == 1
    assert [r["state"] for r in rows(conn)] == ["proven" if left else "unproven", "proven"]


def test_every_empty_page_names_the_next_action(me):
    page = Page()
    for path, words, to_ in (("/sender", "No email is ready for a yes.", "/writer"), ("/writer", "The Writer needs a brand", "/scout"), ("/writer?show=sent", "No email went out yet.", "/writer"),
                             ("/writer?show=messages", "No message waits.", "/scout"), ("/auditor", "No brand here yet.", "/scout"), ("/scout?q=x", "No brand yet.", "")):  # fmt: skip
        empty = next(x for x in re.findall(r'<div class="empty">.*?</div>', page.get(path).text, re.S) if words in x)
        assert f'class="button" href="{to_}"' in empty if to_ else 'href="#find">Start finding clients</a>' in empty, path


# Writer ----------------------------------------------------------------------------------------------------------------


@pytest.fixture
def ig(conn, me, brand):
    scout.add_fact(conn, brand, FACT, "https://claymoon.example.com")
    messages.save_names(conn, brand, "@claymoon", "Mira Sample")
    return brand


def test_an_instagram_message_is_copied_only_after_the_exact_yes_and_the_owner_marks_it_sent(conn, ig):
    page, here = Page(), "/writer?show=messages"
    m = get(conn, messages.write(conn, ig, "instagram"))
    assert "data-copy" not in page.get(here).text
    page.press(f"/do/messages/{m['id']}/sent", referer=here, mark=messages.mark(m))
    page.press(f"/do/messages/{m['id']}/yes", referer=here, mark="0" * 64)
    assert get(conn, m["id"])["status"] == "ready", "no yes, so nothing can be marked as sent"
    page.press(f"/do/messages/{m['id']}/yes", referer=here, mark=messages.mark(m))
    html = page.get(here).text
    assert f'data-copy="message-body-{m["id"]}">Copy the message' in html and get(conn, m["id"])["status"] == "approved"
    page.press(f"/do/messages/{m['id']}/sent", referer=here, mark=messages.mark(m))
    assert get(conn, m["id"])["status"] == "sent" and "data-copy" not in page.get(here).text


def test_no_code_opens_instagram_or_sends_a_message():
    files = {f.name: f.read_text(encoding="utf-8") for f in SRC.glob("*.py")}
    assert [n for n, text in files.items() if "smtplib" in text] == ["sender.py"], "one file talks to a mail server"
    assert "messages" not in dir(sender) and "FROM messages" not in files["sender.py"], "and it knows no message"
    for name, text in files.items():
        assert not re.search(r"https?://[^\s\"']*(?:instagram|linkedin)|instagram://|graph\.facebook", text), name
    assert not re.search(r"instagram|linkedin", "".join(f.read_text(encoding="utf-8") for f in (SRC / "static").glob("*.js")), re.I)
    for url in ("https://www.instagram.com/claymoon", "https://instagram.com/p/1", "https://www.linkedin.com/in/mira"):
        with web.Reader(httpx.MockTransport(lambda r: pytest.fail("It was opened."))) as reader, pytest.raises(web.WebError, match="never opens"):
            reader.get(url)


def test_two_brands_get_different_messages_and_a_near_copy_is_done_again(conn, ig):
    ready()
    first = get(conn, messages.write(conn, ig, "instagram", http=fake(message=SAID)[0]))
    other = shop(conn, "Tin Lamps", "The tin lamp is made by hand in small batches.", "Old river maps give each shade its lines.")
    copy = SAID | {"body": GOOD.replace("clay", "tin").replace("Mira", "Kim")}
    http, seen = fake(message=copy)
    second = get(conn, messages.write(conn, other, "instagram", http=http))
    assert first["body"] == GOOD and "Old river maps" in second["body"] and "small batches" not in second["body"]
    assert len(seen) == 4 and messages.LIKE_ANOTHER in seen[1][1], "the AI had two more tries, then the other fact was used, and the Auditor read it"
    n = put(conn, shop(conn, "Wood Lamps", "The wood lamp is made by hand in small batches."), GOOD.replace("clay", "wood"), to="woodlamps")
    with pytest.raises(approval.Refused, match="nearly the same as another message"):
        yes(conn, n)


def test_a_message_has_one_short_call_ask_and_no_price(conn, ig, me):
    body = get(conn, messages.write(conn, ig, "instagram"))["body"]
    assert body.count("?") == 1 and body.endswith(me.call_to_action) and "call" in me.call_to_action
    for bad in (body.replace(me.call_to_action, "It costs 90 dollars. " + me.call_to_action), body + " Shall we?", body.replace(me.call_to_action, "")):
        with pytest.raises(approval.Refused):
            yes(conn, put(conn, ig, bad))


@pytest.mark.parametrize("way", ["wait", "tell"])
def test_writer_waits_or_only_warns_as_the_owner_set_it(conn, ig, me, way):
    profile.save(replace(me, size_min=1_000_000, size_max=5_000_000, size_currency="USD", size_unknown=way, look_first=way == "wait"))
    scout.add_fact(conn, ig, "Two sisters run the shop near the old harbour.", "you")  # the message may not repeat the email
    makers = (lambda: writer.write_first(conn, ig), lambda: messages.write(conn, ig, "linkedin"))
    if way == "tell":
        assert all(make() for make in makers)
        assert all("The size of this brand is not known." in Page().get(path).text for path in ("/writer", "/writer?show=messages"))
        return
    for make in makers:
        with pytest.raises(ValueError, match="size of this brand is not known"):
            make()
    size.look_done(conn, ig, size.view(conn, ig, profile.load())["mark"])
    for make in makers:
        with pytest.raises(ValueError, match="Look at Instagram by hand"):
            make()
    size.save_followers(conn, ig, "12,300", "Their profile, on my phone")
    assert all(make() for make in makers)


# Auditor ---------------------------------------------------------------------------------------------------------------


def test_a_pasted_reply_stops_first_emails_follow_ups_and_messages_at_once(conn, run, post, now):  # noqa: F811
    page, first = Page(), write(conn, 1)
    go(run, now)
    brand = db.scalar(conn, "SELECT brand_id FROM drafts WHERE id=?", first)
    late = [follow(conn, first), write(conn, 1, yes=False), follow(conn, first, yes=False)]
    n = put(conn, brand, to="")
    conn.execute("UPDATE messages SET status='approved', approved_mark=?, approved_at='x' WHERE id=?", (messages.mark(get(conn, n)), n))
    page.press("/do/reply", brand=str(brand), text="Hi Robin, nice idea. Tell me more?")
    assert {status(conn, i) for i in late} == {"blocked"} and get(conn, n)["status"] == "blocked" and not messages.may_copy(conn, get(conn, n))
    now[0] = MONDAY + timedelta(days=8)
    turns(run, now, 10)
    assert len(post.all()) == 1


def test_a_warm_reply_gets_answers_to_pick_and_a_stop_takes_the_copy_button_away(conn, me, brand):
    page = Page()
    page.press("/do/reply", brand=str(brand), text="Hi Robin, nice idea. Can you tell me more?")
    html = page.work("/do/replies/1/answer", referer="/auditor")
    assert html.count("Copy the answer") >= 2 and "answers to pick from" in html and "One page about this brand" in html
    assert "What we know, and from where" in page.get(f"/brands/{brand}/page").text
    page.press("/do/reply", brand=str(brand), text="Please stop writing to me.")
    html = page.get("/auditor").text
    assert "Copy the answer" not in html and "Do not send now" in html and "on your do-not-contact list now" in html


@pytest.mark.parametrize("kind", ["caption", "message", "email"])
def test_paste_check_for_a_caption_a_message_and_an_email(me, kind):
    page = Page()
    html = page.press("/do/check-text", kind=kind, text="Amazing lamp! It costs 500 dollars.", subject="Lamp").text
    assert "<strong>Do not send</strong>" in html and "This looks like a price" in html and f"Each rule for: {anytext.KINDS[kind]}" in html


# Scout -----------------------------------------------------------------------------------------------------------------


def test_scout_keeps_size_evidence_and_source_and_never_fetches_instagram(conn, me, brand):
    web._last.clear()
    assert (profile.Profile().size_min, profile.Profile().size_max, size.limits(profile.Profile())) == (0, 0, ""), "no built in numbers"
    asked, said = [], "Our annual revenue is $2 million in 2024."
    scout.look(conn, brand, http=site(PAGES | {"/": f"{PAGES['/']}<p>{said}</p>"}, asked=asked), resolver=lambda *_: ["93.184.216.34"])
    found = size.row(conn, brand)
    assert (found["evidence"], found["amount"], found["currency"], found["source"]) == (said, 2_000_000, "usd", "https://claymoon.example.com")
    assert asked and not [r for r in asked if "instagram" in f"{r.url}{r.headers.get('host')}"], "the page has a link to Instagram"
    results = [size.judge(found, replace(me, size_currency="USD", size_min=a, size_max=b))["result"] for a, b in ((1, 0), (3_000_000, 0), (1, 1_000_000))]
    assert results == ["ok", "too small", "too big"] and size.judge(None, replace(me, size_currency="USD", size_min=1))["result"] == "unknown"
    page = Page()
    page.press(f"/do/brands/{brand}/followers", number="12,300", where="Their profile, on my phone", day="2024-01-02")
    assert "seen on 2024-01-02. Where: Their profile, on my phone" in page.get(f"/brands/{brand}").text


# Connect ---------------------------------------------------------------------------------------------------------------


def test_the_next_key_then_the_next_service_and_smart_and_simple_work_apart(home):
    plan, used = lanes.plan(), []
    for name in ("gemini", "zai", "groq"):
        for n in (1, 2):
            lanes.keys.save(plan["providers"][name], f"fake-key-{name}-{n}")

    def answer(request):
        used.append(request.headers["authorization"].removeprefix("Bearer fake-key-"))
        full = used[-1].startswith(("gemini", "groq"))
        return httpx.Response(429, headers={"retry-after": "900"}) if full else httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})

    asks = {"messages": [{"role": "user", "content": "Hi"}]}
    http = httpx.MockTransport(answer)
    assert lanes.send(*plan["tasks"]["write_email"], asks, http=http)["model"].startswith("zai/")
    assert used == ["gemini-1", "gemini-2", "zai-1"], "smart work: the next key, then the next service"
    lanes.send(*plan["tasks"]["read_site"], asks, http=http)
    assert used[3:] == ["groq-1", "groq-2", "zai-1"] and plan["tasks"]["read_site"][0] == "fast", "simple work has its own order"
    kept = b"".join(f.read_bytes() for f in home.rglob("*") if f.is_file())
    assert b"fake-key" not in kept, "the keys stand only in the Keychain"
