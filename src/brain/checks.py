"""Is everything all right? One line for each part, with what you can do. It only looks and changes nothing.

`./sales-sq doctor` shows the same lines, also when the app does not open. No line holds an address, a name, a key or a path in your home folder, so you
can show them to somebody who helps you."""

from __future__ import annotations

import contextlib
import logging
import platform
import shutil
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import VERSION, approval, backup, clock, daily, db, exclusions, joiner, lanes, login, paths, profile, sender

log = logging.getLogger("brain.checks")
LOW, FULL = 1_000_000_000, 300_000_000  # bytes that are free on the disk
OLD_BACKUP = 2  # days
Line = tuple[str, str, str, str]  # ok, look or bad, then what is so, what you can do, and the page


def _private(conn: sqlite3.Connection | None) -> Line:
    wrong = [f for f, right in ((paths.home(), 0o700), (paths.database(), 0o600)) if f.exists() and f.stat().st_mode & 0o777 & ~right]
    if wrong:
        return "look", "Other people on this Mac could open your data folder.", "Close the app and open it again. It sets the rights each time.", ""
    return "ok", "Only you can open your data folder.", "", ""


def _database(conn: sqlite3.Connection | None) -> Line:
    if conn is None:
        return "bad", "The database cannot be opened.", "Put a backup back with ./sales-sq restore. INSTALL.md shows how.", ""
    if db.scalar(conn, "PRAGMA quick_check") != "ok":
        return "bad", "The database is damaged.", "Put a backup back with ./sales-sq restore. INSTALL.md shows how.", ""
    return "ok", "The database is whole.", "", ""


def _disk(conn: sqlite3.Connection | None) -> Line:
    free = shutil.disk_usage(next(p for p in (paths.home(), *paths.home().parents) if p.exists())).free
    if free < LOW:
        return "bad" if free < FULL else "look", f"The disk is almost full. {free // 1_000_000} MB are free.", "Make some room on this Mac. Without it nothing can be saved.", ""
    return "ok", f"{free // 1_000_000_000} GB are free on the disk.", "", ""


def _list(conn: sqlite3.Connection | None) -> Line:
    try:
        n = len(exclusions.read())
    except ValueError:  # its words name a line of the list
        return "bad", "The do-not-contact list cannot be read, so no email goes out.", "Open Settings. It says what is wrong with the list.", "/setup#never"
    return "ok", f"The do-not-contact list can be read. It has {n} line{'' if n == 1 else 's'}.", "", ""


def _settings(conn: sqlite3.Connection | None) -> Line:
    try:
        gaps = profile.load().missing()
    except ValueError:
        return "bad", "Your settings cannot be read.", "Put settings.json from a backup back.", "/setup"
    if gaps:
        return "look", "Some answers about your company are missing.", "Answer them on Ask your Brain.", "/ask"
    return "ok", "The app knows what it needs about your company.", "", ""


def _ai(conn: sqlite3.Connection | None) -> Line:
    if lanes.ready():
        return "ok", "An AI is ready.", "", ""
    return "look", "No AI is ready now, so the app writes simple texts.", "Open Connect your brain and press Test.", "/connect"


def _mail(conn: sqlite3.Connection | None) -> Line:
    if conn is None:
        return "look", "Nobody knows if email is ready, because the database cannot be opened.", "", ""
    if approval.paused(conn):
        return "look", "Email is stopped.", "Open Sending to read why. Only you open it again.", "/sender"
    if sender.switched_off():
        return "look", "This copy of the app cannot send, because it was started for a test.", "", ""
    if not db.one(conn, "SELECT 1 FROM sqlite_master WHERE name='test'") or sender.missing(conn):  # without this table no Gmail was ever tested
        return "look", "Email cannot go out yet.", "Open Sending. It says what is missing.", "/sender"
    return "ok", "Gmail is ready to send the emails with your yes.", "", ""


def _round(conn: sqlite3.Connection | None) -> Line:
    if conn is None or not daily.on(conn):
        return "ok", "The daily round is off. That is fine.", "", "/setup#daily"
    if login.problem(conn):
        return "look", "The helper for the time when the app is closed does not work.", "Open Settings, then Work every day by itself.", "/setup#daily"
    return "ok", "The daily round is on.", "", ""


def _backup(conn: sqlite3.Connection | None) -> Line:
    last = backup.view(conn)["last"] if conn is not None else next((clock.iso(int(f.stat().st_mtime)) for f in backup.listed()), "")
    if not last or clock.days_since(last) >= OLD_BACKUP:
        return "look", "There is no backup of the last days." if last else "There is no backup yet.", "Open Settings, then Backup, and press Back up now.", "/setup#backup"
    return "ok", "There is a new backup.", "", ""


def _call(conn: sqlite3.Connection | None) -> Line:
    if joiner.ready():
        return "ok", "The parts of the call assistant are there.", "", ""
    return "ok", "The parts of the call assistant are not on this Mac. You need them only for calls.", "", "/meet"


LOOKS: tuple[tuple[str, Callable[[sqlite3.Connection | None], Line]], ...] = (
    ("Your data", _database), ("Private", _private), ("Room on the disk", _disk), ("Do not contact", _list), ("Your company", _settings), ("AI", _ai),
    ("Email", _mail), ("Daily work", _round), ("Backup", _backup), ("Calls", _call),
)  # fmt: skip


@contextlib.contextmanager
def _open() -> Any:
    """The database for reading, or None when it cannot be opened. It makes no new one."""
    conn = None
    try:
        if paths.database().is_file():
            conn = sqlite3.connect(f"{paths.database().absolute().as_uri()}?mode=ro", uri=True, timeout=5, isolation_level=None)
            conn.row_factory = sqlite3.Row
            conn.execute("SELECT 1 FROM note LIMIT 1")
    except (sqlite3.Error, OSError):
        log.exception("The database cannot be opened")
        if conn:
            conn.close()
        conn = None
    try:
        yield conn
    finally:
        if conn:
            conn.close()


def run() -> list[dict[str, str]]:
    """Each part looks by itself, so one that breaks does not hide the others."""
    out = [{"name": "Version", "state": "ok", "say": f"Perimystic Sales SQ {VERSION} on macOS {platform.mac_ver()[0] or 'unknown'}.", "fix": "", "to": ""}]
    with _open() as conn:
        for name, look in LOOKS:
            try:
                state, say, fix, to = look(conn)
            except Exception:
                log.exception("A check did not work: %s", name)
                state, say, fix, to = "look", "The app could not look at this.", "The reason stands in app.log in the logs folder.", ""
            out.append({"name": name, "state": state, "say": say, "fix": fix, "to": to})
    return out


def main() -> int:
    if not Path(paths.home()).is_dir():
        print("There is no data folder yet. Open the app one time.")
        return 0
    logging.disable(logging.CRITICAL)  # the lines below say it without private words
    found = run()
    for c in found:
        print(f"{ {'ok': 'OK  ', 'look': 'LOOK', 'bad': 'BAD '}[c['state']] }  {c['name']}: {c['say']}{' ' + c['fix'] if c['fix'] else ''}")
    return 1 if any(c["state"] == "bad" for c in found) else 0


if __name__ == "__main__":
    raise SystemExit(main())
