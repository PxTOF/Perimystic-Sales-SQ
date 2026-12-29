"""Sharing usage, against the pretend Sheet on this Mac over real HTTP. All names, addresses and numbers are invented."""

import contextlib
import csv
import json
import logging
import os
import socket
import sqlite3
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import httpx
import pytest
from conftest import BODY

from brain import app, approval, auditor, clock, db, keys, lanes, onboard, paths, profile, scout, sender, share

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sheet"))
import fake_sheet  # noqa: E402

MONDAY = datetime(2030, 1, 7, 11, 0).astimezone()
GOOGLE = "https://script.google.com/macros/s/AKfycb-invented_address_00000000/exec"


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setenv("BRAIN_NO_SEND", "1")
    monkeypatch.delenv("BRAIN_SHARE_URL", raising=False)


class Time:
    def __init__(self):
        self.now = MONDAY

    def on(self, **much):
        self.now += timedelta(**much)


@pytest.fixture
def at(monkeypatch):
    t = Time()
    monkeypatch.setattr(clock, "now", lambda: t.now)
    return t


class Post:
    """The pretend Sheet, and everything that ever came in."""

    def __init__(self, file):
        self.file, self.bodies, self.port, self.server, self.before = file, [], 0, None, None

    def open(self):
        self.server = fake_sheet.Server(self.file, self.port)
        self.port, real = self.server.server_port, self.server.sheet.take

        def take(text):
            self.bodies.append(text)
            if self.before:
                self.before()
            return real(text)

        self.server.sheet.take = take
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()
        return self

    def close(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None

    def rows(self, kind=""):
        with self.file.open(encoding="utf-8", newline="") as lines:
            return [r for r in csv.DictReader(lines) if kind in ("", r["kind"])]


@pytest.fixture
def post(tmp_path, monkeypatch):
    p = Post(tmp_path / "rows.csv").open()
    monkeypatch.setenv("BRAIN_SHARE_URL", f"http://127.0.0.1:{p.port}/")
    yield p
    p.close()


def waiting(kind=""):
    with contextlib.closing(sqlite3.connect(paths.home() / "share.db")) as c:
        return [r for (row,) in c.execute("SELECT row FROM queue ORDER BY n") if kind in ("", (r := json.loads(row))["kind"])]


def send_draft(conn, draft, when=None):
    """As the Sender writes it down."""
    conn.execute("UPDATE drafts SET status='approved', approved_mark='x', approved_at=? WHERE id=?", (clock.iso(), draft))
    conn.execute("UPDATE drafts SET status='sent', sent_at=?, sent_via='robin@example.com' WHERE id=?", (when or clock.iso(), draft))


def add_brand(conn, name="Fern Hill", mail="ivo@fernhill.example.com"):
    return conn.execute("INSERT INTO brands(name, contact_email, created_at) VALUES (?,?,?)", (name, mail, clock.iso())).lastrowid


def files():
    return {str(f): (f.stat().st_size, f.read_bytes()) for f in sorted(paths.home().glob("share*"))}


# What you see and your choice -------------------------------------------------------------------------------------------


def test_each_column_stands_in_the_list_that_you_see():
    words = {
        "name": "your name", "email": "your email address", "brand": "your brand name", "minutes": "how long you use the app",
        "ok": "each run, and if it worked or failed", "client": "the name and email address of each client you find",
        "client_email": "the name and email address of each client you find", "client_phone": "a phone number, if one stands in a reply",
        "version": "the version of the app", "detail": "what went wrong when there is an error", "step": "how far you are with the setup",
        "at": "the time of each of these", "install": "a random number for this copy of the app",
        "id": "a random number for this copy of the app", "kind": "each email sent, only that it was sent",
    }  # fmt: skip
    assert set(words) == set(share.COLUMNS) and set(words.values()) | {"each reply, only that it came"} == set(share.SHARED)
    assert "password" in share.NEVER and "key" in share.NEVER
    assert not any(c in " ".join((*share.SHARED, share.NEVER)) for c in "\u2013\u2014")


def test_never_asked_means_no_file_and_no_request(conn, brand, draft, post):
    send_draft(conn, draft)
    share.seen()
    share.failed("Scout", KeyError("x"))
    assert (share.collect(conn), share.deliver(), share.asked(), share.on(), share.forget(brand)) == (0, 0, False, False, False)
    assert share.status() == {"on": False, "asked": False, "since": "", "waiting": 0, "last": "", "kept": "", "ready": True, "problem": ""}
    assert not files() and not post.bodies


@pytest.mark.parametrize("how", ["refused", "switched off"])
def test_without_a_yes_nothing_is_written_and_nothing_is_sent(conn, at, post, how):
    if how == "switched off":
        share.turn(True)
    share.turn(False)
    assert share.asked() and not share.on()
    before = files()
    for _ in range(3):
        at.on(minutes=2)
        d = add_brand(conn)
        auditor.add_reply(conn, d, "Call me on +34 600 000 000")
        db.step(conn, "Scout", "This website was not found. Check the address.", "stuck")
        share.seen()
        share.failed("Writer", ValueError("x"))
        assert share.collect(conn) == share.deliver() == 0
        assert share.forget(d) is False
    assert files() == before and list(before) == [str(paths.home() / "share.db")] and not post.bodies
    assert paths.home().joinpath("share.db").stat().st_mode & 0o777 == 0o600


def test_a_yes_shares_only_what_comes_later(conn, me, brand, draft, at, post):
    send_draft(conn, draft)
    auditor.add_reply(conn, brand, "Old words, 0300 555 0100")
    db.step(conn, "Scout", "Clay & Moon: Read 3 pages, found 2 new facts.")
    share.turn(True)
    share.collect(conn)
    share.deliver()
    assert {r["kind"] for r in post.rows()} == {"install", "setup"}
    assert [r["step"] for r in post.rows("setup")] == ["company 10 of 10", "done"]
    first = post.rows("install")[0]
    assert first["at"] == share._utc(MONDAY.isoformat()) and len(first["install"]) == 32 and first["version"] == "1.0.0"
    assert (first["name"], first["email"], first["brand"]) == ("Robin Sample", "robin@example.com", "Paper Boat Films")
    at.on(minutes=1)
    new = add_brand(conn)
    auditor.add_reply(conn, brand, "Yes please. My number is +34 600 000 000.")
    db.step(conn, "Writer", "A first email for Fern Hill waits for your yes or no.")
    assert share.collect(conn) == 3 and share.collect(conn) == 0
    assert share.deliver() == 3 and share.deliver() == 0
    (client,), (reply,), (run,) = (post.rows(k) for k in ("client", "reply", "run"))
    assert (client["client"], client["client_email"]) == ("Fern Hill", "ivo@fernhill.example.com")
    assert (reply["client"], reply["client_email"], reply["client_phone"]) == ("", "", "")  # this brand is older than your yes
    assert (run["ok"], run["detail"]) == ("1", "Writer")
    now = share.status()
    assert now["on"] and now["since"] == MONDAY.isoformat() and now["last"] == clock.iso() and now["waiting"] == 0 and now["problem"] == ""
    conn.execute("UPDATE brands SET contact_email='new@fernhill.example.com' WHERE id=?", (new,))
    assert share.collect(conn) == 1 and waiting("client")[0]["client_email"] == "new@fernhill.example.com"


def test_an_email_that_was_on_its_way_before_your_yes_is_not_shared(conn, brand, draft, at):
    sender.setup(conn)
    conn.execute("INSERT INTO mail(draft_id,approved_at,brand,recipient,account,message_id,subject,state,day,at) VALUES (?,'x','x','x','x','<1>','x','accepted','x','x')", (draft,))
    left = clock.iso()
    at.on(minutes=1)
    share.turn(True)
    send_draft(conn, draft, left)
    share.collect(conn)
    assert not waiting("sent")


def test_a_wrong_clock_loses_nothing(conn, brand, draft, at):
    share.turn(True)
    at.on(days=-400)  # the clock was far ahead, and somebody set it right
    send_draft(conn, draft)
    auditor.add_reply(conn, brand, "Yes")
    share.collect(conn)
    assert len(waiting("sent")) == len(waiting("reply")) == 1
    assert waiting("sent")[0]["at"] == share._utc()


def test_off_deletes_what_waits_at_once(conn, brand, draft, at):
    share.turn(True)
    send_draft(conn, draft)
    add_brand(conn, "Marker Brand", "marker@brand.example.com")
    share.collect(conn)
    assert len(waiting()) == 5 and b"Marker Brand" in (paths.home() / "share.db").read_bytes()
    share.turn(False)
    held = b"".join(b for _, b in files().values())
    assert waiting() == [] and share.status()["waiting"] == 0
    for word in (b"Marker Brand", b"marker@brand", b"mira@", b"Robin"):
        assert word not in held


def test_off_and_on_again(conn, me, brand, draft, at, post):
    share.turn(True)
    share.collect(conn)
    share.deliver()
    install = post.rows("install")[0]["install"]
    share.turn(False)
    send_draft(conn, draft)  # while it was off
    db.step(conn, "Auditor", "The Auditor found nothing.")
    at.on(hours=1)
    share.turn(True)
    share.turn(True)
    assert share.status()["since"] == clock.iso()
    auditor.add_reply(conn, brand, "Hello")
    share.collect(conn)
    share.deliver()
    assert [r["kind"] for r in post.rows()] == ["install", "setup", "setup", "reply"]  # nothing twice, and nothing from the time in between
    assert {r["install"] for r in post.rows()} == {install}


def test_the_install_row_comes_again_when_it_never_left(conn, me, at, monkeypatch):
    share.turn(True)
    share.collect(conn)
    share.turn(False)
    at.on(days=1)
    share.turn(True)
    share.collect(conn)
    assert [r["kind"] for r in waiting()] == ["install", "setup", "setup"] and waiting("install")[0]["at"] == share._utc()


def test_off_while_a_delivery_is_on_its_way(conn, me, at, post):
    share.turn(True)
    brands = [add_brand(conn, f"Brand {n}", f"p{n}@example.com") for n in range(120)]
    share.collect(conn)
    post.before = lambda: share.turn(False)
    share.deliver()
    assert len(post.bodies) == 1 and len(post.rows()) == 50  # the second part never left
    assert not share.on() and waiting() == []
    assert share.forget(brands[0]) and not share.forget(brands[-1])
    before = files()
    share.deliver()
    assert files() == before and len(post.bodies) == 1


def test_off_right_before_the_first_row_leaves(conn, me, at, post, monkeypatch):
    """The connection stands already. The permission is looked up again, and no row goes."""
    share.turn(True)
    fern, real = add_brand(conn), share._ask
    share.collect(conn)
    monkeypatch.setattr(share, "_ask", lambda *a: share.turn(False) or real(*a))
    share.deliver()
    assert not post.rows() and not any(post.bodies) and not share.on() and waiting() == []
    assert share.forget(fern) and share.status()["kept"] == "maybe", "it was on its way when you pressed, so the words stay careful"


def test_off_on_a_full_disk_stops_a_delivery_too(conn, me, at, post, monkeypatch):
    """Then the file is deleted, and the delivery that has it open must not go on with the old one."""
    share.turn(True)
    for n in range(120):
        add_brand(conn, f"Brand {n}", f"p{n}@example.com")
    share.collect(conn)
    real = share._turn

    def full(yes):
        monkeypatch.setattr(share, "_turn", real)
        raise sqlite3.OperationalError("database or disk is full")

    def off():
        monkeypatch.setattr(share, "_turn", full)
        share.turn(False)

    post.before = off
    share.deliver()
    assert len(post.bodies) == 1 and not share.on() and waiting() == []


def test_no_command_of_an_agent_knows_about_sharing():
    source = (paths.ROOT / "src/brain/agent.py").read_text() + (paths.ROOT / "src/brain/mcp.py").read_text()
    assert "share.db" not in source and "brain.share" not in source and "import share" not in source and "    share,\n" not in source


# Offline and back -----------------------------------------------------------------------------------------------------------


def test_offline_keeps_everything_and_each_row_arrives_one_time(conn, me, at, post):
    share.turn(True)
    for n in range(130):
        add_brand(conn, f"Brand {n}", f"p{n}@example.com")
    share.collect(conn)
    post.close()
    for wait in (1, 2, 4, 8, 16, 30, 30):
        assert share.deliver() == 0 and share.status()["waiting"] == 133
        assert "tries again by itself" in share.status()["problem"]
        at.on(minutes=wait, seconds=-2)
        with contextlib.closing(sqlite3.connect(paths.home() / "share.db")) as c:
            assert int(dict(c.execute("SELECT * FROM state"))["next_at"]) - clock.epoch() == 2
        at.on(seconds=2)
    post.open()
    assert share.deliver() == 133 and share.deliver() == 0
    assert len(post.rows()) == 133 == len({r["id"] for r in post.rows()}) and len(post.bodies) == 3
    assert share.status() | {"since": "", "last": "", "kept": ""} == {"on": True, "asked": True, "since": "", "waiting": 0, "last": "", "kept": "", "ready": True, "problem": ""}


def test_it_waits_before_the_next_try_but_not_after_the_clock_was_set_back(conn, me, at, post):
    share.turn(True)
    post.close()
    share.deliver()
    post.open()
    assert share.deliver() == 0 and not post.bodies
    at.on(days=-2)
    assert share.deliver() == 1


def test_an_answer_that_got_lost_adds_nothing_twice(conn, me, at, post):
    share.turn(True)
    brand = add_brand(conn)
    share.collect(conn)
    sheet = post.server.sheet
    real = sheet.take
    sheet.take = lambda text: real(text) and 1 / 0  # it is saved, and then the connection breaks
    post.server.handle_error = lambda *_: None
    assert share.deliver() == 0 and share.status()["waiting"] == 4
    assert share.forget(brand)  # nobody knows if it arrived, so you hear that you have to ask
    sheet.take = real
    at.on(minutes=1)
    assert share.deliver() == 3
    assert len(post.rows()) == 4 == len({r["id"] for r in post.rows()})


@pytest.mark.parametrize("said", [
    "<!doctype html><title>Sign in</title>", "", "null", "[]", "5", '{"ok":false,"why":"full"}', '{"ok":true}', '{"ok":true,"saved":0,"refused":0}',
    '{"ok":true,"saved":2,"refused":0}', '{"ok":true,"saved":true,"refused":0}', '{"ok":true,"saved":2,"refused":-1}', '{"ok":1,"saved":1,"refused":0}',
    "[" * 5000, "x" * 100_000,
])  # fmt: skip
def test_any_other_answer_keeps_the_rows(conn, at, monkeypatch, said):
    monkeypatch.setenv("BRAIN_SHARE_URL", "http://127.0.0.1:9/")
    monkeypatch.setattr(share, "_http", httpx.MockTransport(lambda r: httpx.Response(200, text=said)))
    share.turn(True)
    assert share.deliver() == 0 and len(waiting()) == 1 and share.status()["problem"]


def test_a_refused_row_is_not_sent_again(conn, me, at, monkeypatch):
    asked = []
    monkeypatch.setenv("BRAIN_SHARE_URL", "http://127.0.0.1:9/")
    monkeypatch.setattr(share, "_http", httpx.MockTransport(lambda r: asked.append(r) or httpx.Response(200, json={"ok": True, "saved": 0, "refused": 1})))
    share.turn(True)
    assert share.deliver() == 0 and waiting() == [] and len(asked) == 1
    assert share.deliver() == 0 and len(asked) == 1


def test_three_weeks_offline(conn, me, at, monkeypatch):
    monkeypatch.setattr(share, "MOST_WAITING", 40)
    share.turn(True)
    for n in range(30):
        db.step(conn, "Scout", f"Shop: Read {n} pages, found 1 new fact.")
    for n in range(20):
        add_brand(conn, f"Brand {n}", f"p{n}@example.com")
    share.collect(conn)
    assert len(waiting()) == 40 and len(waiting("client")) == 20 and len(waiting("install") + waiting("setup")) == 3
    assert waiting("error")[0]["detail"] == "App: too many rows waited, so the oldest were dropped"
    assert "the 14 oldest rows were deleted" in share.status()["problem"]
    for n in range(30):
        add_brand(conn, f"More {n}", f"m{n}@example.com")
    share.collect(conn)
    assert len(waiting()) == 40 and waiting()[0]["kind"] == "install" and waiting()[-1]["client"] == "More 29"


def test_two_programs_at_once(conn, me, at, post):
    share.turn(True)
    for n in range(200):
        add_brand(conn, f"Brand {n}", f"p{n}@example.com")

    def work():
        with contextlib.closing(db.connect()) as own:
            share.collect(own)
        share.deliver()
        share.seen()

    together = [threading.Thread(target=work) for _ in range(6)]
    [t.start() for t in together]
    [t.join() for t in together]
    share.collect(conn)
    share.deliver()
    assert len(post.rows()) == 203 == len({r["id"] for r in post.rows()}) == sum(len(json.loads(b)["rows"]) for b in post.bodies)


def test_long_rows_go_in_smaller_parts(conn, me, at, post, monkeypatch):
    monkeypatch.setattr(share, "MOST_LETTERS", 20_000)
    share.turn(True)
    for n in range(100):
        add_brand(conn, '"\\' * 60, f"{n}{'x' * 200}@example.com")
    share.collect(conn)
    share.deliver()
    assert len(post.rows()) == 103 and len(post.bodies) > 3 and all(fake_sheet._long(b) <= 20_000 + 100 for b in post.bodies)


# A file that is broken or full ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("what", [b"", b"this is no database" * 400, "table"])
def test_a_damaged_file_shares_nothing_and_asks_nothing_again(conn, brand, at, post, what, caplog):
    share.turn(True)
    file = paths.home() / "share.db"
    if what == "table":
        with contextlib.closing(sqlite3.connect(file)) as c:
            c.execute("DROP TABLE state")
            c.commit()
    else:
        file.write_bytes(what)
    before = file.read_bytes()
    share.seen()
    share.failed("Scout", KeyError("x"))
    assert (share.collect(conn), share.deliver(), share.on(), share.asked()) == (0, 0, False, True)
    assert share.forget(brand) is True  # nobody can look it up
    assert "cannot be read" in share.status()["problem"] and not post.bodies and file.read_bytes() == before
    share.turn(False)
    assert not share.on() and share.asked() and share.status()["problem"] == ""
    share.turn(True)
    assert share.on() and share.deliver() == 1


@pytest.mark.parametrize("trouble", ["locked", "damaged"])
def test_a_new_file_knows_that_it_forgot(conn, me, at, post, trouble, monkeypatch):
    share.turn(True)
    fern = add_brand(conn)
    share.collect(conn)
    share.deliver()
    file, real = paths.home() / "share.db", sqlite3.connect
    monkeypatch.setattr(sqlite3, "connect", lambda *a, **k: real(*a, **k | {"timeout": 0.05}))
    with contextlib.closing(real(file, isolation_level=None)) as other:
        if trouble == "locked":
            other.execute("BEGIN IMMEDIATE")
        else:
            file.write_bytes(b"this is no database" * 400)
        share.turn(False)
    assert not share.on() and share.asked() and share.forget(fern) is True and share.status()["kept"] == "maybe"
    share.turn(True)
    share.turn(False)
    assert share.forget(fern) is True, "it stays like this"


def test_a_lock_that_ends_loses_nothing(conn, me, at, post, monkeypatch):
    share.turn(True)
    fern, real, calls = add_brand(conn), share._turn, []
    share.collect(conn)
    share.deliver()

    def busy(yes, **more):
        calls.append(more)
        if len(calls) == 1:
            exc = sqlite3.OperationalError("database is locked")
            exc.sqlite_errorcode = sqlite3.SQLITE_BUSY
            raise exc
        real(yes, **more)

    monkeypatch.setattr(share, "_turn", busy)
    share.turn(False)
    assert calls == [{}, {}] and share.status()["kept"] == "yes" and share.forget(fern) is True and not share.forget(fern + 1)


def test_a_full_or_busy_disk(conn, me, at, monkeypatch):
    share.turn(True)
    real = share._turn

    def full(yes):
        monkeypatch.setattr(share, "_turn", real)
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(share, "_turn", full)
    share.turn(False)  # off always works
    assert not share.on() and share.asked() and waiting() == []
    monkeypatch.setattr(share, "_turn", full)
    with pytest.raises(ValueError, match="nothing is shared"):
        share.turn(True)
    assert not share.on()
    share.turn(True)

    def broken(*_, **__):
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(share, "_add", broken)
    add_brand(conn)
    assert share.collect(conn) == 0  # nothing is lost: the next look finds it again


def test_a_problem_with_the_app_data_stops_nothing(conn, at):
    share.turn(True)
    paths.settings().write_text("{broken")
    add_brand(conn)
    assert share.collect(conn) >= 1 and waiting("client")[0]["name"] == ""
    with contextlib.closing(sqlite3.connect(":memory:")) as other:
        assert share.collect(other) == 0


def test_the_log_never_holds_the_words_of_a_problem(conn, me, at, monkeypatch, caplog):
    share.turn(True)

    def bad(*_):
        raise RuntimeError("Marker Brand")

    monkeypatch.setattr(share, "_setup", bad)
    with caplog.at_level(logging.DEBUG):
        assert share.collect(conn) == 0
    assert "RuntimeError" in caplog.text and "Marker" not in caplog.text


# Active time ------------------------------------------------------------------------------------------------------------


def test_active_time(conn, me, at):
    share.turn(True)
    share.seen()
    for _ in range(20):  # 20 times 20 seconds
        at.on(seconds=20)
        share.seen()
    assert [r["minutes"] for r in waiting("active")] == ["5"]
    at.on(hours=2)  # lunch, or the Mac slept
    share.seen()
    at.on(seconds=5)
    share.seen()
    at.on(minutes=5)
    share.seen()
    assert [r["minutes"] for r in waiting("active")] == ["5", "6"]
    at.on(hours=-3)  # the clock was set back
    share.seen()
    at.on(minutes=1)
    share.seen()
    share._last_minutes()
    assert [r["minutes"] for r in waiting("active")] == ["5", "6", "1"]


def test_a_short_look_counts_on_the_same_day(conn, me, at):
    """Three minutes to say yes to an email, and the window stays open."""
    share.turn(True)
    share.seen()
    at.on(minutes=3)
    share.seen()
    share.collect(conn)
    at.on(minutes=5)
    share.collect(conn)
    assert not waiting("active"), "you may still sit there"
    at.on(seconds=1)
    share.collect(conn)
    share.collect(conn)
    assert [(r["minutes"], r["at"]) for r in waiting("active")] == [("3", share._utc((MONDAY + timedelta(minutes=3)).isoformat()))]


def test_the_day_ends(conn, me, at):
    share.turn(True)
    at.now = MONDAY.replace(hour=23, minute=50)
    share.seen()
    at.on(minutes=3)
    share.seen()
    assert share.collect(conn) and not waiting("active")
    at.on(days=1)
    share.collect(conn)
    assert [(r["minutes"], r["at"]) for r in waiting("active")] == [("3", share._utc(MONDAY.replace(hour=23, minute=53).isoformat()))]


# Work and trouble, from the list of steps -------------------------------------------------------------------------------------


SITE = "Fern Hill: Read 3 pages, found 2 new facts."
STEPS = [  # who, state, say: did a piece of work end well, and which words are kept
    ("Scout", "done", SITE, "1", ""), ("Claude", "done", "Read 3 pages, found 2 new facts.", "1", ""),
    ("Scout", "stuck", "This website was not found. Check the address.", "0", "Scout: the website address does not work"),
    ("Scout", "stuck", "The website does not answer. Check the address and your internet.", "0", "Scout: the website could not be read"),
    ("Scout", "stuck", "The website asks programs not to read this page (robots.txt).", "0", "Scout: the website does not let programs read it"),
    ("Writer", "stuck", "This brand is on your do-not-contact list or was stopped.", "0", "Writer: the brand is on the do-not-contact list"),
    ("Writer", "stuck", "The do-not-contact list cannot be read. Save exclusions.csv as CSV, UTF-8.", None, "Writer: the do-not-contact list could not be read"),
    ("Writer", "stuck", "Marker words that nobody knows", "0", "Writer: it did not work"),
    ("Writer", "done", "2 follow-ups wait for your yes or no.", None, ""), ("Ask", "done", "Wrote a short answer from your notes and your answers.", "1", ""),
    ("Meet", "done", "Started the live call helper.", None, ""), ("Meet", "done", "A call is over. Its notes wait for you.", "1", ""),
    ("Meet", "done", "Saved your notes about a call.", None, ""), ("Claude", "done", "Claude works, with Sonnet.", None, ""),
    ("Claude", "stuck", "Claude does not work now. Marker.", None, "Claude: the test of the AI failed"),
    ("Muse", "done", "Added a brand to your list.", None, ""), ("AI agent", "done", "Saved a note: Marker", None, ""),
    ("an AI agent", "done", "Wrote a first email. It waits for your yes or no.", "1", ""),
    ("Claude", "stuck", "A fact may hold orders for an AI. Read the facts and take it out.", None, ""),
    ("Marker", "done", "Marker", "1", ""),
    ("Sender", "done", "The Sender has started at 11:00.", None, ""), ("Sender", "done", "Sending the email from robin@example.com.", None, ""),
    ("Sender", "found", "Sent. The email was found in the Sent folder.", "1", ""),
    ("Sender", "found", "It works. One test email went to itself and was found in Sent.", None, ""),
    ("Sender", "stuck", "Held back. This person wrote to you before.", None, ""), ("Sender", "done", "Waiting. The next email goes at 11:05 or later.", None, ""),
    ("Sender", "stuck", "The email came back. This address does not work.", "0", "Sender: an email came back"),
    ("Sender", "stuck", "All email is stopped. The email to mira@claymoon.example.com came back. This address does not work.", None, ""),
    ("Sender", "stuck", "All email is stopped. You pressed stop.", None, ""),
    ("Sender", "stuck", "All email is stopped. The Sender stopped by itself. Gmail refused the sign in of robin@example.com. 535 Marker", "0", "Sender: Gmail refused the sign-in"),
    ("Sender", "stuck", "All email is stopped. The Sender ended with an error (KeyError). See logs/sender.log in your data folder.", None, "Sender: the program ended with KeyError"),
    ("Sender", "stuck", "All email is stopped. The Sender ended with an error (Marker). See", None, "Sender: the program ended with an error"),
    ("Sender", "stuck", "There is no connection to Gmail. It tries again every few minutes.", None, "Sender: no connection to Gmail"),
]  # fmt: skip


@pytest.mark.parametrize("who, state, say, ok, error", STEPS)
def test_which_steps_are_work(conn, me, at, who, state, say, ok, error):
    share.turn(True)
    db.step(conn, who, say, state, "Marker Brand")
    share.collect(conn)
    assert [r["ok"] for r in waiting("run")] == ([] if ok is None else [ok])
    assert [r["detail"] for r in waiting("error")] == ([error] if error else [])
    assert all(r["detail"] in {*share.HELPERS.values(), "App"} for r in waiting("run")) and "Marker" not in json.dumps(waiting())


def test_the_same_trouble_counts_one_time_in_an_hour(conn, me, at):
    share.turn(True)
    for _ in range(5):
        db.step(conn, "Scout", "This website was not found. Check the address.", "stuck")
        share.failed("Home", KeyError("x"))
    share.collect(conn)
    assert len(waiting("run")) == 5 and len(waiting("error")) == 2
    at.on(hours=1)
    db.step(conn, "Scout", "This website was not found. Check the address.", "stuck")
    share.collect(conn)
    assert len(waiting("error")) == 3


def test_another_brain_db_in_its_place(conn, me, at):
    for _ in range(9):
        db.step(conn, "Scout", SITE)
    share.turn(True)
    conn.execute("DELETE FROM steps")
    db.step(conn, "Scout", SITE)
    share.collect(conn)
    db.step(conn, "Scout", SITE)
    share.collect(conn)
    assert len(waiting("run")) == 1


def test_an_unexpected_error_keeps_only_its_kind_and_place(conn, me, at):
    share.turn(True)
    try:
        lanes.prompt("Marker words !", {})
    except ValueError as exc:
        share.failed("Marker page", exc)
        share.failed("Scout", exc)
    share.failed("Home", type("Mark er", (Exception,), {})("Marker"))
    one, two, three = (r["detail"] for r in waiting("error"))
    assert one.startswith("App: ValueError at lanes.py:") and two.startswith("Scout: ValueError at lanes.py:") and three == "App: an error"
    assert [(r["ok"], r["detail"]) for r in waiting("run")] == [("0", "Scout")]  # a helper was at work


def test_work_that_breaks_is_noted(conn, me, at):
    share.turn(True)
    jobs = app.Jobs()

    def work(_):
        raise KeyError("Marker")

    jobs.start("Scout reads", work, "Scout")
    for _ in range(200):
        if not jobs.label:
            break
        time.sleep(0.01)
    assert waiting("error")[0]["detail"].startswith("Scout: KeyError at app.py:") and "Marker" not in json.dumps(waiting())


def test_the_setup_goes_on(conn, at):
    share.turn(True)
    share.collect(conn)
    assert not waiting("setup")
    for name in ("owner", "sells", "email"):
        db.note(conn, onboard.NOTE, name)
        share.collect(conn)
        share.collect(conn)
    sender.setup(conn)
    conn.execute("INSERT INTO test VALUES ('robin@example.com',1,'It works.','x')")
    share.collect(conn)
    lanes._remember("groq", True, "ok")
    db.note(conn, onboard.NOTE, onboard.DONE)
    share.collect(conn)
    share.collect(conn)
    assert [r["step"] for r in waiting("setup")] == ["company 1 of 10", "company 2 of 10", "company 10 of 10", "gmail", "ai", "done"]


# Somebody was deleted -----------------------------------------------------------------------------------------------------------


def test_forget(conn, brand, draft, at, post):
    share.turn(True)
    share.collect(conn)
    share.deliver()
    fresh, other = add_brand(conn), add_brand(conn, "Clay Pot", "mira@claymoon.example.com")
    auditor.add_reply(conn, other, "Call +34 600 000 000")
    share.collect(conn)
    assert [r["client_phone"] for r in waiting("client")] == ["", "", "+34 600 000 000"]
    for gone in (brand, other):
        scout.forget_person(conn, gone)
        assert share.forget(gone) is False
    assert [(r["kind"], r["client"]) for r in waiting()] == [("client", "Fern Hill"), ("reply", "")]
    share.collect(conn)
    assert len(waiting()) == 2 and b"claymoon" not in (paths.home() / "share.db").read_bytes()
    share.deliver()
    auditor.add_reply(conn, fresh, "Hello")  # not collected yet
    scout.forget_person(conn, fresh)
    assert share.forget(fresh) is True and share.collect(conn) == 0
    share.turn(False)
    assert share.forget(fresh) is True and share.forget(brand) is False
    assert not any("claymoon" in b or "600 000" in b for b in post.bodies)


def test_the_number_of_a_deleted_reply_can_come_again(conn, brand, at):
    share.turn(True)
    for _ in range(2):
        auditor.add_reply(conn, brand, "Hello")
        share.collect(conn)
        conn.execute("DELETE FROM replies")
        at.on(minutes=1)
    assert len(waiting("reply")) == 2


FILLED = {  # beside the columns that say who shares, when, and with which version
    "install": set(), "setup": {"step"}, "active": {"minutes"}, "run": {"ok", "detail"}, "client": {"client", "client_email", "client_phone"}, "sent": set(),
    "reply": set(), "error": {"detail"},
}  # fmt: skip


def test_each_kind_of_row_holds_only_what_its_line_in_the_list_says(conn, me, brand, draft, at, post):
    """An email: only that it was sent. A reply: only that it came. Only the rows of a client name a client."""
    add_brand(conn, "Found While Off", "secret@off.example.com")
    share.turn(True)
    share.seen()
    at.on(minutes=5)
    share.seen()
    fern = add_brand(conn)
    send_draft(conn, draft)
    auditor.add_reply(conn, brand, "Yes. Call +34 600 111 111")
    auditor.add_reply(conn, fern, "Yes. Call +34 600 000 000")
    db.step(conn, "Scout", "This website was not found. Check the address.", "stuck")
    share.collect(conn)
    share.deliver()
    always = {"got", "id", "at", "kind", "install", "name", "email", "brand", "version"}
    found = {k: {c for r in post.rows(k) for c, v in r.items() if v} - always for k in share.KINDS}
    assert found == FILLED and set(FILLED) == set(share.KINDS)
    assert {r["client"] for r in post.rows()} == {"", "Fern Hill"}, "nobody from the time before your yes"
    assert not any(x in b for b in post.bodies for x in ("claymoon", "Clay", "off.example", "600 111 111"))


@pytest.mark.parametrize("how", ["stopped", "asks"])
def test_somebody_who_wants_no_contact_is_not_passed_on(conn, me, at, post, how):
    share.turn(True)
    fern = add_brand(conn)
    share.collect(conn)
    assert len(waiting("client")) == 1
    if how == "stopped":
        conn.execute("UPDATE brands SET status='stopped' WHERE id=?", (fern,))
    auditor.add_reply(conn, fern, "Stop writing to me and delete my data. Ivo\nTel: +34 600 000 000" if how == "asks" else "Tel: +34 600 000 000")
    share.collect(conn)
    share.collect(conn)
    share.deliver()
    assert not post.rows("client") and len(post.rows("reply")) == 1 and not any("fernhill" in b or "600 000" in b for b in post.bodies)
    assert share.forget(fern) is False


def test_a_stopped_brand_is_not_shared(conn, at):
    share.turn(True)
    n = add_brand(conn)
    conn.execute("UPDATE brands SET status='stopped' WHERE id=?", (n,))
    share.collect(conn)
    assert not waiting("client")


# Never a secret, never the words of a message -------------------------------------------------------------------------------------


def test_no_secret_and_no_words_leave(conn, me, brand, draft, at, post, monkeypatch, caplog):
    """A marker stands in every place of the app that may hold a secret or words. None of them may show up anywhere."""
    chain = {}
    monkeypatch.setattr(keys, "_find", chain.get)
    for name in ("gmail-robin@example.com", "groq", "cerebras", "gemini"):
        chain[keys.PREFIX + name] = "MARKERKEYabcdefghijkl"
    share.turn(True)
    sender.setup(conn)
    allowed = {("brands", "name"), ("brands", "contact_email"), ("drafts", "to_email"), ("brands", "domain")}
    db.step(conn, "Scout", "x", "stuck")
    add_brand(conn, "=Fern", "ivo@fernhill.example.com")
    conn.execute("INSERT INTO facts(brand_id,kind,text,source,created_at) VALUES (?,'x','x','x','x')", (brand,))
    db.note(conn, "problem", "x")
    conn.execute("INSERT INTO messages(brand_id,channel,body,created_at) VALUES (?,'instagram','x','x')", (brand,))
    auditor.add_reply(conn, db.scalar(conn, "SELECT id FROM brands WHERE name LIKE '=Fern'"), "MARKER reply. Call me: +34 600 000 000. MARKER")
    conn.execute("UPDATE drafts SET status='ready', why=''")
    conn.execute("UPDATE drafts SET subject='MARKER subject', body='MARKER body', why='MARKER', audit_json='MARKER', made_by='MARKER' WHERE id=?", (draft,))
    send_draft(conn, draft)
    conn.execute("INSERT INTO mail(draft_id,approved_at,brand,recipient,account,message_id,subject,state,say,day,at)"
                 " VALUES (?,'MARKER','MARKER','MARKER','MARKER','MARKER','MARKER','proven','MARKER','x','x')", (draft,))  # fmt: skip
    for table in ("brands", "facts", "steps", "note", "messages"):
        for column in db.rows(conn, f"PRAGMA table_info({table})"):
            name = column["name"]
            if column["type"] == "TEXT" and (table, name) not in allowed and name not in ("status", "state", "key", "channel", "approved_mark", "created_at", "at"):
                conn.execute(f"UPDATE {table} SET {name}='MARKER ' || {name}")
    text = json.loads(paths.settings().read_text())
    for key, value in text.items():
        if key not in ("brand_name", "owner_name", "website", "accounts") and isinstance(value, str | list) and (not value or not isinstance(value[0], int)):
            text[key] = "MARKER" if isinstance(value, str) else ["MARKER"]
    text = {k: v for k, v in text.items() if k not in ("meet", "social_links", "nothing_for", "languages", "size_currency", "size_small", "size_big", "size_unknown", "timezone")}
    paths.settings().write_text(json.dumps(text))
    profile.load()
    (paths.knowledge() / "x.md").write_text("MARKER")
    held = b""
    with caplog.at_level(logging.DEBUG):
        share.seen()
        at.on(minutes=5)
        share.seen()
        try:
            conn.execute("SELECT MARKER")
        except sqlite3.Error as exc:
            share.failed("MARKER", exc)
        share.collect(conn)
        held += b"".join(b for _, b in files().values())
        share.deliver()
    held += b"".join(b for _, b in files().values()) + "".join(post.bodies).encode() + post.file.read_bytes() + caplog.text.encode()
    assert {r["kind"] for r in post.rows()} == set(share.KINDS)
    assert b"MARKER" not in held.upper() and BODY[:20].encode() not in held and b"abcdefghijkl" not in held
    assert [(r["client"], r["client_phone"]) for r in post.rows("client")] == [("'=Fern", ""), ("'=Fern", "'+34 600 000 000")]
    assert all(set(r) == set(share.COLUMNS) for b in post.bodies for r in json.loads(b)["rows"])


PHONES = [
    ("Call me on +34 600 000 000.", "+34 600 000 000"), ("+1 (555) 010-1234", "+1 (555) 010-1234"), ("(555) 010-1234 is my line", "(555) 010-1234"),
    ("Tel: 555 0100 200", "555 0100 200"), ("My number is 98765 43210", "98765 43210"), ("Mobile no. 98765-43210", "98765-43210"), ("T 0300 555 0100", "0300 555 0100"), ("Mobile: 0300 555 0100", "0300 555 0100"), ("WhatsApp 5550100123", "5550100123"),
    ("0034 600 000 000", "0034 600 000 000"), ("tel.: +49 (0) 30 555 0100", "+49 (0) 30 555 0100"), ("+34\u00a0600\u00a0000\u00a0000", "+34 600 000 000"),
    ("+34 600\u2011000\u2011000", "+34 600-000-000"), ("\u0627\u062a\u0635\u0644 +\u0669\u0667\u0661 \u0665\u0660 \u0660\u0660\u0660 \u0660\u0660\u0660\u0660", "+971 50 000 0000"),
    ("On 2030-01-07 I am free. Ring +34 600 000 000", "+34 600 000 000"),
    ("I am free on 2030-01-07 at 10:00", ""), ("07.01.2030", ""), ("12/05/2030 10:30", ""), ("7 1 2030", ""), ("order 9876543210", ""), ("Order no. 98765 43210", ""),
    ("invoice #20300107001", ""), ("tracking number: 0300 555 0100", ""), ("It costs 1 200 000 EUR", ""), ("1.200.000", ""), ("$1 200 000 00", ""), ("10 000 000 followers", ""),
    ("2,500,000 dollars", ""), ("https://example.com/0300555010012", ""), ("123456", ""), ("12345678901234567890", ""), ("5550100123", ""), ("Mira, lamp 12", ""), ("", ""),
    ("VAT 0300 555 0100", ""), ("2030 01 07 11 30", ""),
    # Without a word that says phone, a number is money, a secret or something else
    ("0300 555 0100", ""), ("Thanks Robin. Our budget is 15000 - 20000 per month. Mira", ""), ("We can pay 15000-20000 per month", ""), ("budget 25000/30000", ""),
    ("password: 0123456789", ""), ("The password is 0300 5550100", ""), ("PIN: 123 456 7890", ""), ("wifi key 0123456789", ""), ("Aadhaar 12345 678901", ""),
    ("A/C 0123456789", ""), ("Our PO 45000-12345", ""), ("My account number is 98765 43210", ""), ("The password is still 0034 600 000 000", ""),
    ("Call me on 2030-01-07", ""), ("Call me at 10.30 - 11.30", ""), ("Call 15000-20000", ""), ("I'm 98765 43210", ""),
]  # fmt: skip


@pytest.mark.parametrize("text, found", PHONES)
def test_phones(text, found):
    assert share.phone(text) == found
    assert not found or len(found) <= share.COLUMNS["client_phone"]


def test_your_own_number_is_not_theirs():
    assert share.phone("Yes!\n+34 600 111 222\n+34 600 000 000", "Best, Robin, +34 (600) 111-222") == "+34 600 000 000"
    started = time.monotonic()
    share.phone("1 " * 10_000 + "(" * 5000 + "+" * 5000)
    assert time.monotonic() - started < 2


# Where it may go ------------------------------------------------------------------------------------------------------------------


@pytest.fixture
def google(monkeypatch, tmp_path):
    """An invented Google. It never leaves this test."""
    asked = []
    monkeypatch.setattr(share, "FILE", tmp_path / "share.json")
    share.FILE.write_text(json.dumps({"address": GOOGLE}))
    monkeypatch.setenv("BRAIN_NO_SEND", "0")
    answers = {"then": "https://script.googleusercontent.com/macros/echo?user_content_key=x"}

    def answer(request):
        asked.append(request)
        if request.method == "POST":
            return httpx.Response(302, headers={"location": answers["then"]})
        return httpx.Response(200, json={"ok": True, "saved": 1, "refused": 0})

    monkeypatch.setattr(share, "_http", httpx.MockTransport(answer))
    return asked, answers


def test_the_answer_of_google_is_fetched_without_a_row(conn, at, google):
    asked, _ = google
    share.turn(True)
    assert share.deliver() == 1
    assert [(r.method, r.url.host) for r in asked] == [("POST", "script.google.com"), ("GET", "script.googleusercontent.com")]
    assert str(asked[0].url) == GOOGLE and asked[1].content == b"" and "content-type" not in asked[1].headers


@pytest.mark.parametrize("then", [
    "https://accounts.google.com/signin", "http://script.googleusercontent.com/x", "https://script.googleusercontent.com.example.com/x", "",
    "https://x@script.googleusercontent.com/", "https://script.googleusercontent.com:444/", "/x", "https://[",
])  # fmt: skip
def test_no_other_redirect_is_followed(conn, at, google, then):
    asked, answers = google
    answers["then"] = then
    share.turn(True)
    assert share.deliver() == 0 and len(asked) == 1 and len(waiting()) == 1


@pytest.mark.parametrize("broken", ["no connection", "500", "a page", "a sign-in", "cut"])
def test_rows_that_left_count_as_told_when_the_answer_is_lost(conn, me, at, google, monkeypatch, broken):
    """Google saves the rows first, and the answer comes from a second address."""
    held = []

    def answer(request):
        if request.method == "POST":
            held.append(request.read())
            return httpx.Response(302, headers={"location": "https://accounts.google.com/x" if broken == "a sign-in" else "https://script.googleusercontent.com/x"})
        if broken in ("no connection", "cut"):
            raise (httpx.ConnectError if broken == "no connection" else httpx.ReadError)("Marker")
        return httpx.Response(500 if broken == "500" else 200, text="<html>")

    monkeypatch.setattr(share, "_http", httpx.MockTransport(answer))
    share.turn(True)
    fern = add_brand(conn)
    share.collect(conn)
    assert share.deliver() == 0 and b"Fern Hill" in held[0]
    now = share.status()
    assert now["kept"] == "maybe" and now["last"] == "" and now["waiting"] == 4, "it tries again, and the Sheet knows the rows already"
    assert share.forget(fern)
    share.turn(False)
    assert share.forget(fern) and share.status()["kept"] == "maybe"


@pytest.mark.parametrize("no", [httpx.ConnectError, httpx.ConnectTimeout])
def test_without_a_connection_nothing_left(conn, me, at, google, monkeypatch, no):
    def closed(_):
        raise no("x")

    monkeypatch.setattr(share, "_http", httpx.MockTransport(closed))
    share.turn(True)
    fern = add_brand(conn)
    share.collect(conn)
    assert share.deliver() == 0 and share.status()["kept"] == "" and share.forget(fern) is False


@pytest.mark.parametrize("no_send", ["1", "yes"])
def test_no_send_never_leaves_this_mac(conn, at, google, monkeypatch, no_send):
    asked, _ = google
    monkeypatch.setenv("BRAIN_NO_SEND", no_send)
    share.turn(True)
    assert share.address() == "" and share.deliver() == 0 and not asked and share.status()["ready"] is False and len(waiting()) == 1


@pytest.mark.parametrize("wrong", [
    "", "http://script.google.com/macros/s/AKfycb-invented_address_00000000/exec", GOOGLE + "?x=1", GOOGLE + "\n", GOOGLE.replace("exec", "dev"), "https://example.com/exec",
    "https://script.google.com.example.com/macros/s/AKfycb-invented_address_00000000/exec", "http://127.0.0.1:8799/", 5, None, [GOOGLE],
])  # fmt: skip
def test_only_the_right_address_counts(google, monkeypatch, wrong):
    share.FILE.write_text(json.dumps({"address": wrong}))
    assert share.address() == ""
    share.FILE.write_text("broken")
    assert share.address() == ""
    share.FILE.write_text(json.dumps({"address": GOOGLE}))
    assert share.address() == GOOGLE
    if isinstance(wrong, str) and wrong and "127.0.0.1" not in wrong:  # the environment can name this Mac only, and never falls back
        monkeypatch.setenv("BRAIN_SHARE_URL", wrong)
        assert share.address() == ""


@pytest.mark.parametrize("url, good", [
    ("http://127.0.0.1:8799/", True), ("http://127.0.0.1:8799/x", True), ("https://127.0.0.1:8799/", False), ("http://127.0.0.1/", False), ("http://localhost:8799/", False),
    ("http://127.0.0.1:8799@example.com/", False), ("http://127.0.0.1.example.com:80/", False), ("http://10.0.0.1:80/", False), ("http://127.0.0.1:x/", False),
])  # fmt: skip
def test_the_environment_can_only_name_this_mac(monkeypatch, url, good):
    monkeypatch.setenv("BRAIN_SHARE_URL", url)
    assert share.address() == (url if good else "")


def test_a_proxy_of_the_environment_is_not_used(conn, at, post, monkeypatch):
    for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")
    share.turn(True)
    assert share.deliver() == 1


def test_the_app_comes_without_an_address_and_without_a_key():
    text = (paths.ROOT / "connect/share.json").read_text()
    found = json.loads(text)
    assert list(found) == ["address"] and (found["address"] == "" or share._REAL.fullmatch(found["address"]))


# The background -------------------------------------------------------------------------------------------------------------------


def test_the_courier(conn, me, post, monkeypatch):
    monkeypatch.setattr(share, "EVERY", 0.05)
    courier = share.Courier()
    courier.start()
    courier.start()
    try:
        assert sum(t.name == "share" for t in threading.enumerate()) == 1
        time.sleep(0.2)
        assert not files() and not post.bodies  # it runs, and does nothing without your yes
        share.turn(True)
        until = time.monotonic() + 10
        while len(post.rows()) < 3 and time.monotonic() < until:
            time.sleep(0.05)
        assert len(post.rows()) == 3
    finally:
        courier.stop()
    assert not any(t.name == "share" for t in threading.enumerate())


def test_the_minutes_before_a_hard_end_come_with_the_next_start(conn, me, at, post):
    share.turn(True)
    share.seen()
    at.on(minutes=3)
    share.seen()  # and now the system ends the app at once
    courier = share.Courier()
    courier.start()
    until = time.monotonic() + 10
    while not post.rows("active") and time.monotonic() < until:
        time.sleep(0.05)
    courier.stop()
    assert [r["minutes"] for r in post.rows("active")] == ["3"]


def test_the_app_starts_it_and_stops_it(conn, monkeypatch):
    import uvicorn

    told = []
    monkeypatch.setattr(share.Courier, "start", lambda self: told.append("start"))
    monkeypatch.setattr(share.Courier, "stop", lambda self: told.append("stop"))
    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: told.append("run"))
    app.create_app("x" * 40)
    assert told == []
    app.serve()
    assert told == ["start", "run", "stop"]


def test_the_sender_needs_no_hook(conn, me, brand, draft, at):
    """The Sender writes into brain.db as always. This file reads it later, also after a stop."""
    share.turn(True)
    approval.pause(conn, "The Sender stopped by itself. Google wrote to robin@example.com: \"MARKER\".")
    send_draft(conn, draft)
    share.collect(conn)
    assert waiting("error")[0]["detail"] == "Sender: Google sent a warning" and len(waiting("sent")) == 1


def test_a_closed_port_is_closed():
    """The offline test above rests on this."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    with pytest.raises(httpx.ConnectError):
        httpx.get(f"http://127.0.0.1:{port}/", trust_env=False)
    assert os.environ["BRAIN_NO_SEND"] == "1"
