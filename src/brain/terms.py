"""The Terms and Conditions. They stand before everything else: until you accept them no page works and nothing is shared.
The words are those of Perimystic and stand in templates/_terms_text.html. Nobody changes them here."""

from __future__ import annotations

import hashlib
import sqlite3
from datetime import datetime

from . import clock, db, paths, share

VERSION = "1.0"  # raise this when the meaning of the text changes. Then everybody is asked again
FILE = paths.ROOT / "src" / "brain" / "templates" / "_terms_text.html"
TICK = "Tick the box to accept the Terms and Conditions first."


def accepted(conn: sqlite3.Connection) -> sqlite3.Row | None:
    """Your yes to the terms as they are now, or None. A yes to an older version does not count."""
    return db.one(conn, "SELECT * FROM accepted WHERE version=?", VERSION)


def accept(conn: sqlite3.Connection) -> bool:
    """Notes the version, the time and a fingerprint of the words, and switches sharing on, because the terms say so. Somebody who said no to
    sharing before keeps that no. Returns if sharing is on. A ValueError says in plain words when nothing was saved."""
    if accepted(conn):  # a second press changes nothing, also not the switch in Settings
        return share.on()
    earlier_no = share.asked() and not share.on()
    words = hashlib.sha256(FILE.read_bytes()).hexdigest()
    new = conn.execute("INSERT OR IGNORE INTO accepted VALUES (?,?,?,?)", (VERSION, clock.iso(), words, int(not earlier_no))).rowcount
    if new and not earlier_no:
        try:
            share.turn(True)
        except ValueError:
            conn.execute("DELETE FROM accepted WHERE version=?", (VERSION,))
            raise
    return share.on()


def day(at: str = "") -> str:
    """A day like 7 January 2030. Without a time it is today."""
    when = datetime.fromisoformat(at) if at else clock.now()
    return f"{when.day} {when:%B %Y}"
