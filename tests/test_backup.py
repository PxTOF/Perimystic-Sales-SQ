"""Putting a backup back, the copy from before an update, and the check of all parts."""

from __future__ import annotations

import contextlib
import fcntl
import os
import sqlite3
import stat
import zipfile
from datetime import datetime, timedelta

import pytest
from test_app import Page, alone, jobs_end  # noqa: F401

from brain import approval, backup, checks, clock, daily, db, exclusions, login, mailcheck, never, onboard, paths, scout, sender

DAY = datetime(2030, 1, 7, 6, 0).astimezone()


@pytest.fixture
def now(monkeypatch):
    at = [DAY]
    monkeypatch.setattr(clock, "now", lambda: at[0])
    return at


def saved(conn, now):
    """One backup, and then the data goes on."""
    (paths.knowledge() / "mine.md").write_text("Old note")
    file = backup.make(conn)
    now[0] += timedelta(days=2)
    (paths.knowledge() / "mine.md").write_text("New note")
    scout.add_brand(conn, name="Tin Kettle")
    onboard.add_never(conn, brand="Never Us", reason="They said no")
    conn.close()
    return file


def names():
    conn = db.connect()
    try:
        return [r["name"] for r in db.rows(conn, "SELECT name FROM brands ORDER BY id")]
    finally:
        conn.close()


def test_a_backup_comes_back_and_nobody_leaves_the_do_not_contact_list(conn, me, brand, draft, now, capsys):
    approval.approve(conn, draft, approval.mark(db.one(conn, "SELECT * FROM drafts")))
    exclusions.add(brand="Old Friend")
    file = saved(conn, now)
    assert backup.main(["restore", str(file)]) == 0
    said = capsys.readouterr().out
    assert names() == ["Clay & Moon"] and (paths.knowledge() / "mine.md").read_text() == "Old note"
    assert [r["brand"] for r in exclusions.read()] == ["Old Friend", "Never Us"] and "1 line of your do-not-contact list was newer and stayed." in said
    again = db.connect()
    assert db.scalar(again, "SELECT status FROM drafts") == "ready" and "older copy" in approval.paused(again)  # nothing can go out
    again.close()
    aside = next(backup.folder().glob("before-restore-*"))
    assert str(aside) in said and (aside / "knowledge" / "mine.md").read_text() == "New note" and stat.S_IMODE(aside.stat().st_mode) == 0o700
    old = sqlite3.connect(aside / "brain.db")
    assert old.execute("SELECT count(*) FROM brands").fetchone()[0] == 2
    old.close()
    assert not list(backup.folder().glob(".*")) and stat.S_IMODE(paths.database().stat().st_mode) == 0o600


def whole():
    return {f.relative_to(paths.home()).as_posix(): f.read_bytes() for f in paths.home().rglob("*") if f.is_file() and "lock" not in f.name and not f.name.endswith("-shm")}


@pytest.mark.parametrize("what", ["no zip", "no database", "other database", "damaged", "missing", "bad settings", "broken list", "at work"])
def test_what_cannot_come_back_changes_nothing(conn, me, brand, now, tmp_path, capsys, what):
    file = saved(conn, now)
    bad = tmp_path / "bad.zip"
    hold = None
    with zipfile.ZipFile(file) as pack:
        parts = {n: pack.read(n) for n in pack.namelist()}
    if what == "no database":
        parts.pop("brain.db")
    elif what == "other database":
        other = sqlite3.connect(tmp_path / "x.db")
        other.execute("CREATE TABLE photos (id)")
        other.close()
        parts["brain.db"] = (tmp_path / "x.db").read_bytes()
    elif what == "damaged":
        parts["brain.db"] = parts["brain.db"][:5000]
    elif what == "bad settings":
        parts["settings.json"] = b"{"
    elif what == "broken list":
        paths.exclusions().write_text("nothing right here")
    elif what == "at work":
        hold = (paths.home() / "sender.lock").open("a")
        fcntl.flock(hold, fcntl.LOCK_EX)
    if what == "no zip":
        bad.write_text("words")
    elif what != "missing":
        with zipfile.ZipFile(bad, "w") as pack:
            for name, data in parts.items():
                pack.writestr(name, data)
    before = whole()
    assert backup.main(["restore", str(bad)]) == 1 and capsys.readouterr().out.startswith("Nothing was changed.")
    assert whole() == before
    if hold:
        hold.close()


def test_a_backup_writes_only_to_its_own_places(conn, me, now, tmp_path):
    file = backup.make(conn)
    conn.close()
    with zipfile.ZipFile(file, "a") as pack:
        for name in ("../out.txt", "knowledge/../../out.txt", "/tmp/out-of-the-test.txt", "window.key", "share.json", "knowledge/deep/note.md"):
            pack.writestr(name, "x")
    backup.put_back(file)
    assert not (paths.home().parent / "out.txt").exists() and not (paths.home() / "window.key").exists() and not (paths.home() / "share.json").exists()
    assert (paths.knowledge() / "deep" / "note.md").exists()


def test_a_move_that_fails_puts_all_back(conn, me, brand, now, monkeypatch):
    file = saved(conn, now)
    before, real, n = whole(), os.replace, [0]

    def full(a, b):
        n[0] += 1
        if n[0] == 6:
            raise OSError("no room")
        real(a, b)

    monkeypatch.setattr(backup.os, "replace", full)
    with pytest.raises(ValueError, match="your data is as it was"):
        backup.put_back(file)
    assert whole() == before


@pytest.mark.parametrize("at", range(1, 9))
def test_a_move_that_fails_at_any_step_loses_no_file(conn, me, brand, now, monkeypatch, at):
    """The files that were not moved yet must stay where they are."""
    file = saved(conn, now)
    before, real, n = whole(), os.replace, [0]

    def full(a, b):
        n[0] += 1
        if n[0] == at:
            raise OSError("no room")
        real(a, b)

    monkeypatch.setattr(backup.os, "replace", full)
    with contextlib.suppress(ValueError):
        backup.put_back(file)
    if n[0] > at:  # it had to go back
        assert whole() == before


def went_out(conn, draft, brand, to="mira@claymoon.example.com", state="proven"):
    sender.setup(conn)
    conn.execute(
        "INSERT INTO mail(draft_id,approved_at,brand,recipient,account,message_id,subject,state,day,at) VALUES (?,'x',?,?,'robin@example.com',?,'s',?,?,?)",
        (draft, brand, to, f"<{draft}@example.com>", state, clock.today(), clock.iso()),
    )


def test_an_older_backup_still_knows_what_went_out_and_who_is_closed(conn, me, brand, draft, now):
    """Else a second yes could send the same email twice, go over the limit of the day, or reach somebody who said no."""
    follow = conn.execute(
        "INSERT INTO drafts(brand_id,kind,parent_id,to_email,subject,body,created_at) VALUES (?,'followup',?,'mira@claymoon.example.com','s','b','2030-01-01')", (brand, draft)
    ).lastrowid
    shut, wrote = scout.add_brand(conn, name="Tin Kettle"), scout.add_brand(conn, name="Oak Table")
    file = backup.make(conn)
    went_out(conn, draft, "Clay & Moon")
    went_out(conn, follow, "Clay & Moon")
    late = scout.add_brand(conn, name="Late Shop")
    new = conn.execute("INSERT INTO drafts(brand_id,kind,to_email,subject,body,created_at) VALUES (?,'first','lee@late.example.com','s','b','x')", (late,)).lastrowid
    went_out(conn, new, "Late Shop", "lee@late.example.com")
    scout.decide(conn, shut, "stopped")
    mailcheck.give_up(conn, "old@late.example.com", "No such user")
    db.note(conn, f"no_person:{wrote}", "yes")
    conn.execute("INSERT INTO replies(brand_id,text,created_at) VALUES (?,'No.','2030-01-01')", (wrote,))
    conn.close()
    backup.put_back(file)
    again = db.connect()
    assert sender._sent_today(again) == sender._sent_today(again, "robin@example.com") == 3 and {draft, follow} <= sender.tried(again)
    assert "lee@late.example.com" in {r[0] for r in db.rows(again, "SELECT recipient FROM mail")} and new not in sender.tried(again)  # a new email may get this number
    assert db.scalar(again, "SELECT status FROM brands WHERE id=?", shut) == "stopped" and db.wrote_back(again, wrote) and not db.wrote_back(again, brand)
    assert mailcheck.known_bad(again, "old@late.example.com") and db.note(again, f"no_person:{wrote}") == "yes"
    assert db.note(again, f"shut:{shut}") and never.last(again, db.one(again, "SELECT * FROM brands WHERE id=?", shut))
    again.close()
    now[0] += timedelta(seconds=1)
    backup.put_back(file)  # a second time adds nothing twice
    again = db.connect()
    assert sender._sent_today(again) == 3
    again.close()


def test_an_older_backup_does_not_switch_on_what_you_switched_off(conn, me, now):
    for key in ("daily_on", "daily_claude", "helper_on"):
        db.note(conn, key, "yes")
    file = backup.make(conn)
    for key in ("daily_on", "daily_claude", "helper_on"):
        db.note(conn, key, "no")
    conn.close()
    backup.put_back(file)
    again = db.connect()
    assert not daily.on(again) and not daily.with_claude(again) and not login.on(again)
    again.close()


def test_a_backup_comes_back_when_the_database_of_now_is_broken(conn, me, brand, now):
    db.note(conn, "helper_on", "yes")
    file = saved(conn, now)
    for end in ("-wal", "-shm"):
        paths.database().with_name(f"brain.db{end}").unlink(missing_ok=True)
    paths.database().write_bytes(b"no database at all" * 500)
    backup.put_back(file)
    again = db.connect()
    assert names() == ["Clay & Moon"] and not login.on(again)  # nobody knows if it was still on
    again.close()


def test_a_copy_that_was_made_during_the_deleting_goes_too(conn, me, brand, now, monkeypatch):
    first, real = backup.make(conn), backup.make

    def make(c):
        now[0] += timedelta(minutes=1)
        first.with_name("sales-sq-20300107-060030.zip").write_text("mira")  # the daily backup began before the words were deleted
        return real(c)

    monkeypatch.setattr(backup, "make", make)
    backup.renew(conn)
    assert [f.name for f in backup.listed()] == ["sales-sq-20300107-060100.zip"]


def test_wrong_words_get_help(capsys):
    assert backup.main([]) == backup.main(["other", "x"]) == 2 and "./sales-sq restore" in capsys.readouterr().out


def older(conn):
    """The same data as an older version of the app would have left it."""
    conn.execute("ALTER TABLE replies DROP COLUMN channel")
    conn.execute("PRAGMA user_version=7")
    conn.close()


def test_a_new_version_first_keeps_a_copy_of_the_database(conn, me, brand, now):
    assert not list(backup.folder().glob("before-*"))  # a new data folder has nothing to keep
    older(conn)
    db.connect().close()
    db.connect().close()
    kept = list(backup.folder().glob("before-update-*.db"))
    assert len(kept) == 1 and stat.S_IMODE(kept[0].stat().st_mode) == 0o600
    copy = sqlite3.connect(kept[0])
    assert "channel" not in {r[1] for r in copy.execute("PRAGMA table_info(replies)")} and copy.execute("SELECT name FROM brands").fetchone()[0] == "Clay & Moon"
    copy.close()
    backup.put_back(kept[0])  # it can come back too
    assert names() == ["Clay & Moon"]


def test_an_update_without_room_for_a_copy_opens_anyway(conn, me, brand, monkeypatch):
    older(conn)
    monkeypatch.setattr(db.shutil, "disk_usage", lambda p: type("x", (), {"free": 10})())
    fresh = db.connect()
    assert "channel" in {r["name"] for r in fresh.execute("PRAGMA table_info(replies)")} and not list(backup.folder().glob("before-*"))
    fresh.close()


def test_the_data_from_before_goes_when_you_delete_somebody_and_after_a_month(conn, me, brand, now):
    folder = backup.folder()
    folder.mkdir()
    (folder / "before-update-20300101-000000.db").write_text("mira")
    (folder / "before-restore-20300101-000000").mkdir()
    (folder / "before-restore-20300101-000000" / "brain.db").write_text("mira")
    assert "older backups are deleted too" in backup.renew(conn) and not list(folder.glob("before-*"))
    (folder / "before-restore-20300102-000000").mkdir()
    os.utime(folder / "before-restore-20300102-000000", (clock.epoch() - 31 * 86_400,) * 2)
    now[0] += timedelta(days=1)
    backup.make(conn)
    assert not list(folder.glob("before-*"))


# Is everything all right?


def state():
    return {c["name"]: c for c in checks.run()}


def test_the_check_names_what_is_wrong_and_what_to_do(conn, me, brand):
    found = state()
    assert found["Your data"]["state"] == found["Do not contact"]["state"] == found["Your company"]["state"] == found["Private"]["state"] == "ok"
    assert found["Backup"]["state"] == "look" and "Back up now" in found["Backup"]["fix"] and found["AI"]["to"] == "/connect"
    backup.make(conn)
    assert state()["Backup"]["state"] == "ok"
    paths.exclusions().write_text("broken")
    paths.settings().write_text("{")
    paths.home().chmod(0o755)
    found = state()
    assert found["Do not contact"]["state"] == found["Your company"]["state"] == "bad" and found["Private"]["state"] == "look"
    approval.pause(conn, "Mail to mira@claymoon.example.com came back")
    assert state()["Email"]["say"] == "Email is stopped."


def test_the_check_works_when_the_database_is_broken(conn, me, capsys):
    conn.close()
    for end in ("-wal", "-shm"):
        paths.database().with_name(f"brain.db{end}").unlink(missing_ok=True)
    paths.database().write_bytes(b"no database at all" * 500)
    assert checks.main() == 1
    said = capsys.readouterr().out
    assert "BAD   Your data: The database cannot be opened. Put a backup back with ./sales-sq restore." in said and "Do not contact" in said
    import logging

    logging.disable(logging.NOTSET)


def test_the_check_tells_nothing_private(conn, me, brand, draft, capsys):
    assert checks.main() == 0
    said = capsys.readouterr().out + Page().get("/checks").text.split("<main")[1]
    for private in ("Clay", "Mira", "claymoon", "Robin", "@", str(paths.home())):
        assert private not in said, private
    assert "See if everything is all right" in Page().get("/setup").text
    import logging

    logging.disable(logging.NOTSET)


def test_one_check_that_breaks_does_not_hide_the_others(conn, me, monkeypatch):
    monkeypatch.setattr(checks.lanes, "ready", lambda: 1 / 0)
    assert state()["AI"]["say"] == "The app could not look at this." and state()["Backup"]["say"]
