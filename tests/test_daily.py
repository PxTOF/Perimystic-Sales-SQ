"""The work of each day: when the round starts, what it does, what it never does, the backup, and the helper that works while the app is closed."""

from __future__ import annotations

import json
import os
import plistlib
import re
import sqlite3
import stat
import subprocess
import threading
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from ai import GOOD_AUDIT, fake, ready
from conftest import BODY
from test_app import Page, alone, jobs_end  # noqa: F401
from test_first_screen import brand as add
from test_first_screen import email

from brain import (
    app,
    approval,
    auditor,
    backup,
    choice,
    claude,
    clock,
    daily,
    db,
    finder,
    lanes,
    live,
    login,
    paths,
    scout,
    sender,
    web,
    writer,
)

LAUNCHCTL = login._launchctl  # the real one. Tests see it only with a pretend subprocess
FACT = "The clay lamp is made by hand in small batches."
WROTE = {"subject": "Mira, the clay lamp at night", "body": BODY, "fact_ids": [1], "injection_suspected": False}


@pytest.fixture
def now(monkeypatch):
    at = [datetime(2030, 1, 7, 6, 0).astimezone()]
    monkeypatch.setattr(clock, "now", lambda: at[0])
    return at


@pytest.fixture(autouse=True)
def no_search(monkeypatch):
    """The search on the internet has tests of its own."""
    monkeypatch.setattr(finder.search, "ready", lambda me: False)


@pytest.fixture
def on(conn, me, now):
    web._last.clear()
    daily.switch(conn, True, "7")
    now[0] = now[0].replace(hour=9)
    return now


def fits(conn, name="Clay & Moon", mail="mira@claymoon.example.com"):
    """A good brand that can get a first email."""
    b = add(conn, name, email=mail)
    conn.execute("UPDATE brands SET contact_name='Mira Sample', scouted_at='2030-01-01T10:00:00+00:00' WHERE id=?", (b,))
    scout.add_fact(conn, b, FACT, "https://claymoon.example.com")
    return b


def went(conn, days_ago=5, name="Oak Table", mail="mira@oak.example.com"):
    """A first email that left some days ago."""
    i = email(conn, fits(conn, name, mail), yes=True)
    conn.execute("UPDATE drafts SET status='sent', sent_at=?, sent_via='robin@example.com' WHERE id=?", (clock.iso(clock.epoch() - days_ago * 86_400), i))
    return i


class Jobs:
    """The list of slow work, but it works at once."""

    def __init__(self, conn):
        self.conn, self.label, self.began, self.said = conn, "", [], []

    def tell(self, label, who):
        self.label = label

    def start(self, label, work, who, *, parts=False):
        self.began.append(label)
        try:
            self.said.append(work(self.conn))
        except ValueError as exc:
            self.said.append(str(exc))
        self.label = ""
        return True


# When it starts


def test_nothing_starts_before_you_switched_it_on(conn, me, now):
    now[0] = now[0].replace(hour=12)
    fits(conn)
    jobs = Jobs(conn)
    daily.Daily(jobs).turn(conn)
    assert not daily.due(conn) and not jobs.began and db.scalar(conn, "SELECT count(*) FROM drafts") == 0 and daily.next_round(conn) == ""
    assert daily.run(conn) == "" and db.note(conn, "daily_day") == ""


def test_one_round_a_day_at_your_hour_also_when_the_mac_was_asleep(conn, me, now):
    daily.switch(conn, True, "7")
    jobs = Jobs(conn)
    look = daily.Daily(jobs)
    look.turn(conn)
    assert not jobs.began and daily.next_round(conn) == "today at 07:00"
    now[0] = now[0].replace(hour=15)  # nobody was there at 7
    look.turn(conn), look.turn(conn)
    assert jobs.began == ["The daily round"] and daily.next_round(conn) == "tomorrow at 07:00", jobs.said
    now[0] += timedelta(days=1)
    look.turn(conn)
    assert len(jobs.began) == 2


def test_a_round_that_did_not_work_is_tried_three_times(conn, on, monkeypatch):
    tries = []

    def offline(c, tell, **more):
        tries.append(1)
        raise ValueError("The website does not answer. Check the address and your internet.")

    monkeypatch.setattr(finder, "daily", offline)
    jobs = Jobs(conn)
    look = daily.Daily(jobs)
    look.turn(conn), look.turn(conn)
    assert len(tries) == 1 and "could not work. The website does not answer." in jobs.said[0] and daily.next_round(conn) == "today at about 09:30"
    for _ in range(9):
        on[0] += timedelta(minutes=31)
        look.turn(conn)
    assert len(tries) == daily.TRIES and db.note(conn, "daily_day") == "" and daily.next_round(conn) == "tomorrow at 07:00"
    on[0] += timedelta(days=1)
    look.turn(conn)
    assert len(tries) == daily.TRIES + 1


@pytest.mark.parametrize("what", ["work", "call", "assistant", "setup", "helper", "unread"])
def test_it_waits_when_something_else_comes_first(conn, on, what):
    jobs, busy = Jobs(conn), what == "assistant"
    if what == "work":
        jobs.label = "Writer writes to Clay"
    if what == "call":
        conn.execute("INSERT INTO calls(kind, started_at) VALUES ('first', '2030-01-07')")
    if what == "setup":
        from brain import onboard

        onboard.change(offer="")
    if what == "unread":
        approval.agent_wrote(conn, "Claude", "offer")
        assert daily.next_round(conn) == "after you read the answers of an AI agent"
    fits(conn)
    look = daily.Daily(jobs, lambda: busy)
    if what == "helper":
        with daily._only_one() as mine:
            assert mine
            look.turn(conn)
            assert daily.run(conn) == "The daily round runs already."
    else:
        look.turn(conn)
    assert not jobs.began and db.scalar(conn, "SELECT count(*) FROM drafts") == 0
    jobs.label = ""
    if what in ("work", "helper"):
        look.turn(conn)
        assert jobs.began == ["The daily round"]


def test_the_loop_lives_after_an_error_and_ends(conn, monkeypatch):
    seen = []
    look = daily.Daily(Jobs(conn))
    look.start()
    assert look._thread is None  # a second copy of the app, or a test, starts nothing by itself
    monkeypatch.delenv("BRAIN_NO_AUTO")
    monkeypatch.setattr(daily, "FIRST", 0.001)
    monkeypatch.setattr(daily, "EVERY", 0.001)

    def turn(c):
        seen.append(1)
        if len(seen) > 2:
            look._end.set()
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(look, "turn", turn)
    look.start()
    look._thread.join(5)
    look.stop()
    assert len(seen) == 3 and not look._thread.is_alive()


def test_the_app_starts_it_and_stops_it(conn, monkeypatch):
    import uvicorn

    told = []
    monkeypatch.setattr(daily.Daily, "start", lambda self: told.append("start"))
    monkeypatch.setattr(daily.Daily, "stop", lambda self: told.append("stop"))
    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: told.append("run"))
    app.create_app("x" * 40)
    assert told == []
    app.serve()
    assert told == ["start", "run", "stop"]


# What it does, and what it never does


def test_the_round_prepares_texts_and_never_says_yes(conn, on, monkeypatch):
    ready()
    monkeypatch.setattr(sender, "start", lambda *a, **k: pytest.fail("The Sender started."))
    http, seen = fake(write=WROTE, audit=GOOD_AUDIT)
    good, first = fits(conn), went(conn)
    new = add(conn, "New Shop", "new", "mira@new.example.com")
    wrote_back = fits(conn, "Lamp House", "mira@lamps.example.com")
    reply = auditor.add_reply(conn, wrote_back, "Nice. Do you also film cups?")
    said = daily.run(conn, http=http)
    drafts = db.rows(conn, "SELECT * FROM drafts WHERE status<>'sent' ORDER BY id")
    assert {(d["brand_id"], d["kind"]) for d in drafts} == {(good, "first"), (db.scalar(conn, "SELECT brand_id FROM drafts WHERE id=?", first), "followup"), (wrote_back, "reply")}
    assert all(d["status"] == "ready" and d["approved_mark"] is None for d in drafts) and said.startswith("The daily round is done.")
    assert "1 follow-up waits for you." in said and "Drafted answers to 1 reply." in said and "wrote 1 first email" in said
    assert db.scalar(conn, "SELECT status FROM brands WHERE id=?", new) == "new", "only you decide who fits"
    assert not [b for b in drafts if b["brand_id"] == new] and json.loads(next(d for d in drafts if d["kind"] == "followup")["audit_json"])["ai"]
    assert "write" in {task for task, _ in seen} and db.note(conn, "daily_day") == clock.today() and reply


def test_more_than_ten_brands_are_read_in_one_morning(conn, on, monkeypatch):
    for n in range(12):
        conn.execute("INSERT INTO brands(name,website,domain,status,created_at) VALUES (?,?,?,'new','2030')", (f"Shop {n}", "https://claymoon.example.com", f"shop{n}.example.com"))
    monkeypatch.setattr(scout, "look", lambda c, b, **k: c.execute("UPDATE brands SET scouted_at='2030-01-07' WHERE id=?", (b,)) and {"say": "Read."})
    daily.run(conn)
    assert finder.unread(conn) == []


def test_one_part_that_breaks_does_not_stop_the_others(conn, on, monkeypatch):
    went(conn)

    def broken(c, tell, **more):
        raise RuntimeError("a bug")

    monkeypatch.setattr(finder, "daily", broken)
    said = daily.run(conn)
    assert "1 follow-up waits for you." in said and db.note(conn, "daily_day") == clock.today()
    stuck = db.one(conn, "SELECT * FROM steps WHERE state='stuck'")
    assert stuck["who"] == "Scout" and "app.log" in stuck["say"] and "a bug" not in stuck["say"]


def test_you_can_stop_the_round_and_what_is_done_stays(conn, on):
    page, labels = Page(), []
    assert "does not run now" in page.press("/do/daily/stop").text and "Stop the daily round" not in page.get("/").text
    for n in range(3):
        fits(conn, f"Shop {n}", f"mira@shop{n}.example.com")

    def tell(label, who):
        labels.append(label)
        if label.endswith("Shop 1"):
            assert "Stop the daily round" in page.get("/").text
            assert "ends after the brand" in page.press("/do/daily/stop").text

    said = daily.run(conn, tell)
    assert "You stopped it before the end." in said and db.scalar(conn, "SELECT count(*) FROM drafts") == 2 and not daily.works()
    assert db.note(conn, "daily_day") == clock.today() and not [x for x in labels if x.endswith("Shop 2")]


def test_a_broken_list_stops_the_round_with_its_reason(conn, on):
    fits(conn)
    paths.exclusions().write_text("nonsense\n")
    with pytest.raises(ValueError):
        daily.run(conn)
    assert db.scalar(conn, "SELECT count(*) FROM drafts") == 0 and db.scalar(conn, "SELECT count(*) FROM steps WHERE state='stuck'") == 1


def test_claude_helps_only_after_its_own_tick(conn, on, monkeypatch):
    asked = []
    monkeypatch.setattr(claude, "find", lambda: Path("/nowhere/claude"))
    monkeypatch.setattr(lanes, "_ask_claude", lambda job, *a, **k: asked.append(job) or (_ for _ in ()).throw(lanes.Miss("no", 0)))
    choice.save(way="claude", keys_too=False)
    fits(conn)
    daily.run(conn)
    assert not asked and lanes.order("smart") == [lanes.CLAUDE]  # what you press yourself may still ask it
    assert db.scalar(conn, "SELECT made_by FROM drafts") in (None, writer.SIMPLE)  # simple, or not written yet
    daily.switch(conn, True, "7", claude=True)
    fits(conn, "Oak Table", "mira@oak.example.com")
    on[0] += timedelta(days=1)
    daily.run(conn)
    assert asked


def test_the_round_leaves_free_questions_for_you(conn, on, monkeypatch):
    ready()
    http, seen = fake(write=WROTE, audit=GOOD_AUDIT)
    monkeypatch.setattr(daily, "QUESTIONS", 3)
    for n in range(3):
        fits(conn, f"Shop {n}", f"mira@shop{n}.example.com")
    daily.run(conn, http=http)
    assert len(seen) == 3 and db.scalar(conn, "SELECT count(*) FROM drafts") == 3  # the last ones got the simple text
    assert daily.later(conn, http=http) == "" and len(seen) == 3
    on[0] += timedelta(days=1)
    assert daily._tried(conn)["asked"] == 0
    assert lanes.ready()  # your own presses are not counted


@pytest.mark.parametrize("tick", [False, True])
def test_a_part_of_the_round_cannot_get_more_questions_or_claude(conn, tick):
    choice.save(way="claude", keys_too=False)
    with lanes.by_itself(1, claude=tick) as outer:
        with lanes.by_itself(50, claude=True) as part:
            assert part is outer and part["left"] == 1 and lanes.order("smart") == ([lanes.CLAUDE] if tick else [])
        assert lanes.order("smart") == ([lanes.CLAUDE] if tick else [])
    with lanes.by_itself():  # without a word of yours there is no Claude
        assert lanes.order("smart") == []
    assert lanes.order("smart") == [lanes.CLAUDE]


# What stayed simple because no AI was ready


def test_a_simple_text_is_written_new_when_an_ai_is_ready_again(conn, on):
    b = fits(conn)
    daily.run(conn)
    d = db.one(conn, "SELECT * FROM drafts")
    assert d["made_by"] == writer.SIMPLE and json.loads(d["audit_json"])["ai"] is None
    assert daily.later(conn) == ""  # still no AI
    ready()
    http, _ = fake(write=WROTE, audit=GOOD_AUDIT)
    assert daily.later(conn, http=http) == "An AI wrote 1 simple email new."
    after = db.one(conn, "SELECT * FROM drafts")
    assert after["id"] == d["id"] and after["body"] == BODY and after["made_by"] != writer.SIMPLE and after["status"] == "ready" and json.loads(after["audit_json"])["ai"]
    with pytest.raises(approval.Refused, match="changed since you opened the page"):
        approval.approve(conn, d["id"], approval.mark(d))  # a yes from the old page does not count
    assert db.scalar(conn, "SELECT count(*) FROM drafts WHERE brand_id=?", b) == 1


@pytest.mark.parametrize("what", ["yes", "edit", "stopped", "address"])
def test_your_own_words_and_your_yes_stay(conn, on, what):
    b = fits(conn)
    i = writer.write_first(conn, b)
    d = db.one(conn, "SELECT * FROM drafts")
    if what == "yes":
        approval.approve(conn, i, approval.mark(d))
    if what == "edit":
        approval.edit(conn, i, d["subject"], d["body"].replace("lamp", "small lamp"))
    if what == "stopped":
        scout.decide(conn, b, "stopped")
    if what == "address":
        conn.execute("UPDATE brands SET contact_email='new@claymoon.example.com'")
    before = tuple(db.one(conn, "SELECT subject, body, status, made_by FROM drafts"))
    ready()
    http, _ = fake(write=WROTE, audit=GOOD_AUDIT)
    assert not writer.write_again(conn, i, http=http) and tuple(db.one(conn, "SELECT subject, body, status, made_by FROM drafts")) == before


def test_a_text_that_the_ai_cannot_write_is_tried_two_times_a_day(conn, on):
    fits(conn)
    daily.run(conn)
    ready()
    http, seen = fake(write={"subject": "x", "body": "y"}, audit=GOOD_AUDIT)
    for _ in range(5):
        on[0] += timedelta(minutes=40)
        daily.later(conn, http=http)
    assert len([1 for task, _ in seen if task == "write"]) == daily.REWRITES * (writer.REPAIRS + 1) and len([1 for task, _ in seen if task == "audit"]) == 1


# Follow-ups, also without the switch


def test_follow_ups_are_written_without_home_and_without_the_switch(conn, me, now):
    went(conn)
    look = daily.Daily(Jobs(conn))
    look.turn(conn), look.turn(conn)
    d = db.rows(conn, "SELECT * FROM drafts WHERE kind='followup'")
    assert len(d) == 1 and d[0]["status"] == "ready" and d[0]["made_by"] == writer.SIMPLE and not d[0]["audit_json"]
    page = Page()
    page.get("/")  # you are here, so an AI may read it now
    page.rest()
    assert db.scalar(conn, "SELECT audit_json FROM drafts WHERE kind='followup'") and db.note(conn, "followups_read") == clock.today()


def test_a_broken_list_is_said_one_time_and_the_follow_ups_come_later(conn, me, now):
    went(conn)
    good = paths.exclusions().read_text()
    paths.exclusions().write_text("nonsense\n")
    for _ in range(3):
        assert daily.followups(conn) == 0
    assert db.scalar(conn, "SELECT count(*) FROM steps WHERE state='stuck'") == 1
    paths.exclusions().write_text(good)
    assert daily.followups(conn) == 1


# The switches in the app


def test_the_switch_in_settings(conn, me, now):
    page = Page()
    assert "Choose if the app may work every day by itself" in page.get("/").text
    text = page.press("/do/daily", referer="/setup", work="yes", hour="8").text
    assert "The next daily round is today at 08:00." in text and daily.on(conn) and not daily.with_claude(conn) and not login.on(conn)
    assert "Choose if the app may work" not in page.get("/").text and "The next daily round is today at 08:00." in page.get("/").text
    agents = {a["name"]: a["starts"] for a in live.view(page.app.state.jobs, page.app.state.watch)["agents"]}
    assert all("in the daily round. The next one is today at 08:00." in agents[x] for x in ("Scout", "Writer", "Auditor")) and "daily" not in agents["Sender"]
    assert "Pick an hour" in page.press("/do/daily", referer="/setup", work="yes", hour="24").text and daily.hour(conn) == 8
    page.press("/do/daily", referer="/setup", hour="8")
    assert not daily.on(conn) and db.note(conn, "daily_on") == "no"
    assert "Else: only when you press a button." in page.get("/live").text and "Claude may help" not in page.get("/setup").text
    choice.save(way="claude")
    assert "Claude may help in the daily round. It uses your Claude plan" in page.get("/setup").text


def test_no_command_of_an_agent_switches_it():
    from brain import agent

    assert not [c.name for c in agent.COMMANDS if re.search("daily|backup|helper|round", f"{c.name} {c.say}")]
    assert any("daily" in x for x in agent.OWNER_ONLY)


# The backup


def inside(file):
    with zipfile.ZipFile(file) as pack:
        return set(pack.namelist())


def database(file, tmp_path):
    with zipfile.ZipFile(file) as pack:
        pack.extract("brain.db", tmp_path / "out")
    copy = sqlite3.connect(tmp_path / "out" / "brain.db")
    copy.row_factory = sqlite3.Row
    return copy


def test_a_backup_a_day_that_can_be_read_and_never_sends(conn, me, brand, draft, now, tmp_path):
    approval.approve(conn, draft, approval.mark(db.one(conn, "SELECT * FROM drafts")))
    db.note(conn, "sending_on", clock.today())
    (paths.knowledge() / "mine.md").write_text("My note")
    (paths.home() / "window.key").write_text("secret")
    (paths.home() / "meet-profile").mkdir()
    (paths.home() / "meet-profile" / "Cookies").write_text("secret")
    (paths.knowledge() / "link.md").symlink_to(paths.home() / "window.key")
    jobs = Jobs(conn)
    daily.Daily(jobs).turn(conn), daily.Daily(jobs).turn(conn)
    file = backup.listed()
    assert len(file) == 1 and stat.S_IMODE(file[0].stat().st_mode) == 0o600 and stat.S_IMODE(backup.folder().stat().st_mode) == 0o700
    assert {"brain.db", "settings.json", "exclusions.csv", "knowledge/mine.md"} <= inside(file[0])
    assert not [x for x in inside(file[0]) if "window" in x or "meet" in x or "link" in x or "share" in x]
    copy = database(file[0], tmp_path)
    assert copy.execute("SELECT name FROM brands").fetchone()[0] == "Clay & Moon"
    assert tuple(copy.execute("SELECT status, approved_mark FROM drafts").fetchone()) == ("ready", None), "the copy does not know what is sent later"
    assert "older copy" in db.note(copy, "paused") and db.note(copy, "sending_on") == ""
    assert db.scalar(conn, "SELECT status FROM drafts") == "approved" and not approval.paused(conn) and not list(backup.folder().glob(".*"))
    copy.close()


def test_only_the_newest_stay(conn, me, now):
    for _ in range(backup.KEEP + 2):
        assert backup.daily(conn)
        now[0] += timedelta(days=1)
    names = [f.name for f in backup.listed()]
    assert len(names) == backup.KEEP and names[0] == "sales-sq-20300115-060000.zip" and names == sorted(names, reverse=True)


def test_a_backup_that_fails_keeps_the_old_ones_and_says_so(conn, me, now, monkeypatch):
    assert backup.daily(conn)
    old = backup.listed()
    now[0] += timedelta(days=1)
    monkeypatch.setattr(backup.shutil, "disk_usage", lambda p: SimpleNamespace(free=1000))
    for _ in range(3):
        assert not backup.daily(conn)
        now[0] += timedelta(minutes=61)
    assert backup.listed() == old and db.scalar(conn, "SELECT count(*) FROM steps WHERE state='stuck' AND say LIKE '%not enough free space%'") == 1
    page = Page()
    assert "The backup did not work. There is not enough free space" in page.get("/live").text and "The backup of today did not work." in page.get("/setup").text
    assert "not enough free space" in page.press("/do/backup", referer="/setup").text
    monkeypatch.undo()


def test_back_up_now(conn, me):
    page = Page()
    assert "There is no backup yet." in page.get("/setup").text
    assert "The backup is made and checked: sales-sq-" in page.press("/do/backup", referer="/setup").text
    assert "Last backup:" in page.get("/setup").text and len(backup.listed()) == 1


@pytest.mark.parametrize("fails", [False, True])
def test_deleted_people_are_gone_from_the_backups_too(conn, me, brand, now, tmp_path, monkeypatch, fails):
    backup.make(conn)
    now[0] += timedelta(days=1)
    if fails:
        monkeypatch.setattr(backup, "_copy", lambda *a: (_ for _ in ()).throw(OSError("full")))
    text = Page().press(f"/do/brands/{brand}/forget", referer=f"/brands/{brand}").text
    left = backup.listed()
    if fails:
        assert left == [] and "A new one could not be made now." in text
        return
    assert [f.name for f in left] == ["sales-sq-20300108-060000.zip"] and "The older backups are deleted too, and a new one is made." in text
    copy = database(left[0], tmp_path)
    assert copy.execute("SELECT contact_name, contact_email FROM brands").fetchone()[:] == ("", "")
    copy.close()
    assert b"mira@claymoon" not in (tmp_path / "out" / "brain.db").read_bytes()


def test_a_deleted_call_is_gone_from_the_backups_too(conn, me, now):
    c = conn.execute("INSERT INTO calls(kind, started_at, ended_at) VALUES ('first', '2030-01-07', '2030-01-07')").lastrowid
    backup.make(conn)
    now[0] += timedelta(hours=1)
    assert "The older backups are deleted too" in Page().press("/do/meet/delete", referer="/meet", call=str(c)).text and len(backup.listed()) == 1


# The helper


@pytest.fixture
def macos(monkeypatch):
    asked = []
    monkeypatch.setattr(login, "_launchctl", lambda *words: asked.append(words) or 0)
    return asked


def test_the_helper_is_off_until_you_switch_it_on(conn, me, now, macos):
    page = Page()
    page.get("/"), page.get("/setup")
    login.repair(conn)
    assert not macos and not login.file().exists()
    assert "Tick Work every day by itself too." in page.press("/do/daily", referer="/setup", helper="yes", hour="7").text and not macos
    text = page.press("/do/daily", referer="/setup", work="yes", helper="yes", hour="7").text
    assert "also works while this window is closed" in text and login.on(conn) and [w[0] for w in macos] == ["bootout", "bootstrap"]
    plan = plistlib.loads(login.file().read_bytes())
    assert plan["ProgramArguments"] == ["/bin/bash", str(paths.ROOT / "sales-sq"), "daily"] and plan["EnvironmentVariables"] == {"BRAIN_HOME": str(paths.home())}
    assert plan["RunAtLoad"] is True and plan["StartInterval"] == login.EVERY and "KeepAlive" not in plan and plan["Label"].startswith(login.NAME + "-")
    page.press("/do/daily", referer="/setup", work="yes", helper="yes", hour="8")
    assert len(macos) == 2  # another hour needs no new helper
    page.press("/do/daily", referer="/setup", work="yes", hour="8")
    assert not login.on(conn) and not login.file().exists() and macos[-1][0] == "bootout" and len(macos) == 3


def test_a_helper_that_macos_does_not_take_stays_off(conn, me, monkeypatch):
    monkeypatch.setattr(login, "_launchctl", lambda *words: 5)
    assert "macOS did not take the helper" in Page().press("/do/daily", referer="/setup", work="yes", helper="yes", hour="7").text
    assert not login.on(conn) and not login.file().exists() and daily.on(conn)


def test_a_macos_that_does_not_answer_is_no_crash(conn, me, monkeypatch):
    def slow(*words, **more):
        raise subprocess.TimeoutExpired("launchctl", 20)

    monkeypatch.setattr(login, "_launchctl", LAUNCHCTL)
    monkeypatch.setattr(login.subprocess, "run", slow)
    assert "macOS did not take the helper" in Page().press("/do/daily", referer="/setup", work="yes", helper="yes", hour="7").text and not login.on(conn)


def test_the_button_waits_while_the_helper_does_the_same_work(conn, me, now, monkeypatch):
    """The helper is another program. It may still be at work when you open the app."""
    begun = []
    monkeypatch.setattr(finder, "run", lambda *a, **k: begun.append(1) or "Done.")
    fits(conn)
    page = Page()
    with daily._only_one() as mine:
        assert mine and "The helper does the daily work right now" in page.press("/do/find", referer="/").text and not begun
    page.press("/do/find", referer="/")
    [t.join(10) for t in threading.enumerate() if t.name == "job"]
    assert begun == [1]


def test_after_a_move_the_helper_finds_the_app_again(conn, me, now, macos, monkeypatch):
    login.switch(conn, True)
    login.repair(conn)
    assert len(macos) == 2
    monkeypatch.setattr(paths, "ROOT", Path.home() / "Desktop" / "sales")
    login.repair(conn)
    assert len(macos) == 4 and plistlib.loads(login.file().read_bytes())["ProgramArguments"][1] == str(Path.home() / "Desktop" / "sales" / "sales-sq")
    assert login.problem(conn) == ""
    now[0] += timedelta(minutes=10)
    assert "The app folder is in Desktop" in login.problem(conn) and "The app folder is in Desktop" in Page().get("/setup").text
    (paths.home() / "helper.seen").write_text("")
    os.utime(paths.home() / "helper.seen", (clock.epoch(), clock.epoch()))
    assert login.problem(conn) == ""
    login.file().unlink()
    assert "The helper is gone" in login.problem(conn)


def test_the_helper_does_the_round_while_the_app_is_closed(conn, on, monkeypatch):
    begun = []
    monkeypatch.setattr(sender, "go_on", lambda c: begun.append(1))
    fits(conn)
    assert daily.main() == 0 and db.scalar(conn, "SELECT count(*) FROM drafts") == 0 and not backup.listed()  # it is not switched on
    login.switch(conn, True)
    assert daily.main() == 0 and db.scalar(conn, "SELECT status FROM drafts") == "ready" and len(backup.listed()) == 1
    assert not begun  # you did not start the sending
    db.note(conn, "sending_on", "2030-01-06")
    assert daily.main() == 0 and begun == [1] and db.scalar(conn, "SELECT count(*) FROM drafts") == 1


def test_the_helper_makes_no_data_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("BRAIN_HOME", str(tmp_path / "gone"))
    assert daily.main() == 0 and not (tmp_path / "gone").exists()
