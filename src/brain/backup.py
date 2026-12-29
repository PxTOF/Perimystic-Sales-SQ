"""One checked copy of your data each day, in the folder `backups` next to it. A copy is one zip file: the database, your settings, your
do-not-contact list and your notes. It holds no key, no password, no Google sign-in and not your choice about sharing.

A copy never starts to send: in the copy every yes is taken back and email is stopped, because it cannot know what was sent after that day.
`./sales-sq restore` puts a copy back while the app is closed. What was there before stays next to it."""

from __future__ import annotations

import contextlib
import csv
import fcntl
import json
import logging
import os
import re
import shutil
import sqlite3
import sys
import threading
import zipfile
from collections.abc import Iterator
from pathlib import Path, PurePosixPath
from typing import Any

from . import approval, clock, db, exclusions, paths, sender

log = logging.getLogger("brain.backup")
KEEP = 7  # copies
ROOM = 200_000_000  # bytes that stay free on the disk
OLD_STAYS = 30 * 86_400  # seconds that the data from before an update or a restore stays
AGAIN = 3600  # seconds until the next try after one that did not work
FILES = ("settings.json", "connect.json", "exclusions.csv")
OLDER = "You put back an older copy of your data. Add the replies that came since then, and look into Sent in Gmail. Then press Open email again."
_NAME = re.compile(r"sales-sq-\d{8}-\d{6}\.zip")
SWITCHES = ("daily_on", "daily_claude", "helper_on", "helper_since")  # what the app may do by itself. An older copy never decides this
_LOCK = threading.RLock()


def folder() -> Path:
    return paths.home() / "backups"


def listed() -> list[Path]:
    """All copies, the newest first."""
    found = folder().iterdir() if folder().is_dir() else []
    return sorted((f for f in found if _NAME.fullmatch(f.name) and not f.is_symlink()), reverse=True)


def _older() -> list[Path]:
    """What stood here before an update or before you put a copy back. It holds the same private words as a backup."""
    return [f for f in folder().iterdir() if f.name.startswith("before-") and not f.is_symlink()] if folder().is_dir() else []


def _drop(file: Path) -> None:
    if file.is_dir():
        shutil.rmtree(file, ignore_errors=True)
    else:
        file.unlink(missing_ok=True)


def _notes() -> list[Path]:
    base = paths.knowledge()
    return sorted(f for f in base.rglob("*") if f.is_file() and not f.is_symlink()) if base.is_dir() else []


def _copy(conn: sqlite3.Connection, file: Path) -> None:
    """The database as it is at this moment, checked, and made safe for the day when you put it back."""
    file.unlink(missing_ok=True)
    os.close(os.open(file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    with contextlib.closing(sqlite3.connect(file, isolation_level=None)) as copy:
        conn.backup(copy)
        copy.execute("PRAGMA journal_mode=DELETE")
        _make_safe(copy)


def _make_safe(copy: sqlite3.Connection) -> None:
    if (said := db.scalar(copy, "PRAGMA integrity_check")) != "ok":
        raise ValueError(f"The copy of the database is damaged. {str(said)[:200]}")
    for table in ("drafts", "messages"):
        copy.execute(f"UPDATE {table} SET status='ready', approved_mark=NULL, approved_at=NULL WHERE status='approved'")
    db.note(copy, "sending_on", "")
    db.note(copy, "paused", OLDER)


def make(conn: sqlite3.Connection) -> Path:
    """Makes one copy and checks it. Only then the oldest ones go. A ValueError or an OSError says why there is none."""
    with _LOCK:
        base = folder()
        base.mkdir(parents=True, exist_ok=True)
        base.chmod(0o700)
        extra = [(f, f.name) for f in (paths.home() / n for n in FILES) if f.is_file()] + [(f, f"knowledge/{f.relative_to(paths.knowledge())}") for f in _notes()]
        need = 2 * sum(f.stat().st_size for f in [paths.database(), *(f for f, _ in extra)])
        if shutil.disk_usage(base).free < need + ROOM:
            raise ValueError("There is not enough free space on this Mac for a backup.")
        done = base / f"sales-sq-{clock.now():%Y%m%d-%H%M%S}.zip"
        data, part = base / f".{os.getpid()}.db.partial", base / f".{os.getpid()}.zip.partial"
        try:
            _copy(conn, data)
            os.close(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600))
            with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as pack:
                pack.write(data, paths.database().name)
                for file, name in extra:
                    pack.write(file, name)
            with zipfile.ZipFile(part) as pack:
                if bad := pack.testzip():
                    raise ValueError(f"The backup could not be read again ({bad}).")
            os.replace(part, done)
        finally:
            for file in (data, part):
                file.unlink(missing_ok=True)
        for old in listed()[KEEP:]:
            old.unlink(missing_ok=True)
        for old in _older():
            if old.stat().st_mtime < clock.epoch() - OLD_STAYS:
                _drop(old)
        return done


def daily(conn: sqlite3.Connection) -> bool:
    """One copy a day. When it does not work, it is tried again an hour later, and the page says it once a day."""
    today, last = clock.today(), db.note(conn, "backup_try")
    if db.note(conn, "backup_day") == today or last and 0 <= clock.epoch() - int(last) < AGAIN:
        return False
    db.note(conn, "backup_try", str(clock.epoch()))
    try:
        make(conn)
    except (ValueError, OSError, sqlite3.Error, zipfile.BadZipFile) as exc:
        log.exception("The backup did not work")
        if db.note(conn, "backup_bad") != today:
            db.note(conn, "backup_bad", today)
            db.step(conn, "App", f"The backup did not work. {exc if isinstance(exc, ValueError) else 'See app.log in the logs folder.'}", "stuck")
        return False
    db.note(conn, "backup_day", today)
    db.note(conn, "backup_bad", "")
    return True


def renew(conn: sqlite3.Connection) -> str:
    """After you deleted what is known about somebody: a new copy without it, and all older copies go. So deleted words are really gone.
    The older ones go even when no new one can be made. Gives back one sentence for the page, or nothing when there were no copies."""
    with _LOCK:  # a copy that is being made right now may still hold the words, so it is waited for and goes too
        if not [*listed(), *_older()]:
            return ""
        try:
            new = make(conn)
        except (ValueError, OSError, sqlite3.Error, zipfile.BadZipFile):
            log.exception("There is no new backup after something was deleted")
            new = None
        for file in [*listed(), *_older()]:
            if file != new:
                _drop(file)
    return "The older backups are deleted too, and a new one is made." if new else "The older backups are deleted too. A new one could not be made now."


def view(conn: sqlite3.Connection) -> dict[str, Any]:
    """For the page Settings."""
    found = listed()
    return {"last": clock.iso(int(found[0].stat().st_mtime)) if found else "", "n": len(found), "keep": KEEP, "folder": str(folder()),
            "bad": db.note(conn, "backup_bad") == clock.today()}  # fmt: skip


# Put a copy back -------------------------------------------------------------------------------------------------------


@contextlib.contextmanager
def _nobody_works() -> Iterator[None]:
    """The Sender and the daily round hold these files open while they work. ./sales-sq looks for the open app before it comes here."""
    with contextlib.ExitStack() as stack:
        for name in ("sender.lock", "daily.lock"):
            fh = stack.enter_context((paths.home() / name).open("a"))
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise ValueError("The app still works. Stop everything with ./sales-sq stop first.") from None
        yield


def _unpack(file: Path, work: Path) -> None:
    """Only the files that a backup holds, each at its own place. What else is in the zip file is left out."""
    if file.suffix == ".db":  # the copy from before an update
        shutil.copyfile(file, work / paths.database().name)
        return
    try:
        with zipfile.ZipFile(file) as pack:
            for info in pack.infolist():
                name = PurePosixPath(info.filename)
                known = info.filename in (paths.database().name, *FILES) or name.parts[0] == "knowledge" and len(name.parts) > 1
                if info.is_dir() or not known or name.is_absolute() or ".." in name.parts:
                    continue
                to = work / name
                to.parent.mkdir(parents=True, exist_ok=True)
                with pack.open(info) as out, to.open("wb") as into:
                    shutil.copyfileobj(out, into)
    except (zipfile.BadZipFile, EOFError, NotImplementedError, RuntimeError):
        raise ValueError("This zip file is damaged. Take another one.") from None


def _check(work: Path) -> None:
    data = work / paths.database().name
    if not data.is_file():
        raise ValueError("This is no backup of this app. A backup is a zip file from the folder backups.")
    try:
        with contextlib.closing(sqlite3.connect(data, isolation_level=None)) as copy:
            if {"brands", "drafts", "messages", "note"} - {r[0] for r in copy.execute("SELECT name FROM sqlite_master WHERE type='table'")}:
                raise ValueError("This is no backup of this app.")
            _make_safe(copy)
            copy.execute("PRAGMA journal_mode=DELETE")
    except sqlite3.DatabaseError:
        raise ValueError("The database in this backup is damaged. Take another one.") from None
    for name in FILES[:2]:
        with contextlib.suppress(FileNotFoundError):
            try:
                json.loads((work / name).read_text(encoding="utf-8"))
            except ValueError:
                raise ValueError(f"The file {name} in this backup is damaged. Take another one.") from None


def _both_lists(work: Path) -> int:
    """Nobody comes off the do-not-contact list, because a backup is older than the list. Gives back how many lines came only from the list of now."""
    kept, now = work / "exclusions.csv", paths.exclusions()
    if not now.exists() or not kept.exists():
        return 0
    mine = exclusions.read()  # a list that is broken is repaired by hand first
    with kept.open(encoding="utf-8-sig", newline="") as fh:
        theirs = [{k: (r.get(k) or "").strip() for k in exclusions.HEADER} for r in csv.DictReader(fh)]
    same = lambda r: tuple(r[k].casefold() for k in exclusions.HEADER[:5])
    known = {same(r) for r in mine}
    with kept.open("w", encoding="utf-8", newline="") as fh:
        out = csv.writer(fh, lineterminator="\n")
        out.writerow(exclusions.HEADER)
        out.writerows([r[k] for k in exclusions.HEADER] for r in [*mine, *(r for r in theirs if any(same(r)) and same(r) not in known)])
    return len(known - {same(r) for r in theirs})


def _keep_since(work: Path) -> None:
    """The copy does not know what went out after it was made, nor who wrote back or was stopped. The database of now may still know it, so nobody gets
    an email twice, today's limits still count, and a company that is closed stays closed. The switches stay as they are now, or go off."""
    with contextlib.closing(sqlite3.connect(work / paths.database().name, isolation_level=None)) as copy:
        copy.row_factory = sqlite3.Row
        for key in SWITCHES:
            db.note(copy, key, "")
        try:
            with contextlib.closing(sqlite3.connect(f"{paths.database().absolute().as_uri()}?mode=rw", uri=True, timeout=5, isolation_level=None)) as now:
                now.row_factory = sqlite3.Row
                for key in SWITCHES if (work / FILES[0]).is_file() else (*SWITCHES, approval.AGENT_WROTE):  # answers that stay were not read yet
                    db.note(copy, key, db.note(now, key))
                _closed_since(copy, now)
                if db.one(now, "SELECT 1 FROM sqlite_master WHERE name='mail'"):
                    _sent_since(copy, now)
        except sqlite3.Error as exc:  # it is broken, and that may be why you put a backup back
            log.warning("The database of now cannot be read: %s", exc)


def _closed_since(copy: sqlite3.Connection, now: sqlite3.Connection) -> None:
    for b in db.rows(now, "SELECT id, name, status FROM brands"):
        if not db.one(copy, "SELECT 1 FROM brands WHERE id=? AND name=?", b["id"], b["name"]):
            continue
        if b["status"] == "stopped":
            copy.execute("UPDATE brands SET status='stopped' WHERE id=?", (b["id"],))
        if db.wrote_back(now, b["id"]) and not db.wrote_back(copy, b["id"]):
            db.note(copy, f"wrote_back:{b['id']}", "yes")
        for key in (f"shut:{b['id']}", f"no_person:{b['id']}"):  # why it is on your do-not-contact list, and that you deleted its person
            if (was := db.note(now, key)) and not db.note(copy, key):
                db.note(copy, key, was)
    if made := db.scalar(now, "SELECT sql FROM sqlite_master WHERE name='bad_emails'"):  # addresses that do not work stay given up
        if not db.one(copy, "SELECT 1 FROM sqlite_master WHERE name='bad_emails'"):  # a backup of an older version
            copy.execute(made)
        copy.executemany("INSERT OR IGNORE INTO bad_emails(mailbox, why, at) VALUES (?,?,?)", [tuple(r) for r in db.rows(now, "SELECT mailbox, why, at FROM bad_emails")])
    if made := db.scalar(now, "SELECT sql FROM sqlite_master WHERE name='loose_replies'"):  # a reply that still waits for its company can be a no
        if not db.one(copy, "SELECT 1 FROM sqlite_master WHERE name='loose_replies'"):
            copy.execute(made)
        there = {tuple(r) for r in db.rows(copy, "SELECT text, channel, at FROM loose_replies")}
        copy.executemany("INSERT INTO loose_replies(text, channel, at) VALUES (?,?,?)", [r for r in map(tuple, db.rows(now, "SELECT text, channel, at FROM loose_replies ORDER BY id")) if r not in there])


def _sent_since(copy: sqlite3.Connection, now: sqlite3.Connection) -> None:
    sender.setup(copy)
    for r in db.rows(now, "SELECT * FROM mail WHERE state<>'refused' ORDER BY id"):
        if copy.execute("UPDATE mail SET state=?, say=?, back_day=? WHERE message_id=?", (r["state"], r["say"], r["back_day"], r["message_id"])).rowcount:
            continue
        d = db.one(now, "SELECT kind, to_email FROM drafts WHERE id=?", r["draft_id"])
        same = d and db.one(copy, "SELECT 1 FROM drafts WHERE id=? AND kind=? AND to_email=?", r["draft_id"], d["kind"], d["to_email"])
        row = dict(r) | {"id": None, "draft_id": r["draft_id"] if same else -r["id"]}  # the copy gives the number of an unknown email to a new one
        copy.execute(f"INSERT OR REPLACE INTO mail({','.join(row)}) VALUES ({','.join('?' * len(row))})", tuple(row.values()))


def put_back(file: Path) -> str:
    """Puts one copy in the place of your data. What is there now moves into its own folder in `backups`. When something goes wrong, all stays as it was."""
    if not file.is_file():
        raise ValueError("This file is not there.")
    base = paths.home()
    folder().mkdir(parents=True, exist_ok=True)
    folder().chmod(0o700)
    work, aside, moved = folder() / f".{os.getpid()}.restore", folder() / f"before-restore-{clock.now():%Y%m%d-%H%M%S}", []
    placed: list[str] = []
    with _nobody_works():
        work.mkdir(mode=0o700)
        try:
            _unpack(file, work)
            _check(work)
            more = _both_lists(work)
            _keep_since(work)
            data, new = paths.database().name, [f.name for f in work.iterdir()]
            aside.mkdir(mode=0o700)
            try:
                for name in [*new, f"{data}-wal", f"{data}-shm"]:
                    if (base / name).exists():
                        os.replace(base / name, aside / name)
                        moved.append(name)
                for name in new:
                    os.replace(work / name, base / name)
                    placed.append(name)
            except OSError:
                for name in placed:  # only these. Another file there is still your own one
                    os.replace(base / name, work / name)
                for name in moved:
                    os.replace(aside / name, base / name)
                aside.rmdir()
                raise ValueError("The files could not be moved, so your data is as it was. Look if the disk is full.") from None
        finally:
            shutil.rmtree(work, ignore_errors=True)
    db.connect().close()  # an older copy gets the tables and columns of this version
    exclusion = f" {more} line{'' if more == 1 else 's'} of your do-not-contact list {'was' if more == 1 else 'were'} newer and stayed." if more else ""
    return f"The backup is back.{exclusion} Your data from before is in {aside}. Email is stopped and every yes is taken back. {OLDER.partition('. ')[2]}"


def main(words: list[str]) -> int:
    if len(words) != 2 or words[0] != "restore":
        print("Use it like this: ./sales-sq restore the-backup.zip")
        return 2
    try:
        print(put_back(Path(words[1])))
    except (ValueError, OSError) as exc:
        print(f"Nothing was changed. {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
