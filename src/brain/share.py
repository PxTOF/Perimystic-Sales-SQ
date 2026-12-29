"""Sharing usage with Perimystic, only after your yes to the Terms and Conditions (terms.py). Settings switches it off and on, and shows the whole
list of what is shared. It stands in SHARED here, and section 21 of the terms names the same things.
Never a password, never a key, and never the words of an email, message or reply.

What waits stands in its own small file, share.db, on this Mac. With a yes it goes to one Google Sheet, and the app can only add rows there. It
cannot read the Sheet, and it holds no Google password and no key. Without a yes nothing is written down and nothing is sent.

The Sender is a program of its own, so nothing here waits for a call from it. `collect` looks into brain.db for what is new."""

from __future__ import annotations

import builtins
import contextlib
import fcntl
import hashlib
import json
import logging
import os
import re
import sqlite3
import threading
import time
import traceback
import unicodedata
import uuid
from collections.abc import Callable, Iterator, Sequence
from datetime import UTC, datetime
from functools import wraps
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

import httpx

from . import VERSION, clock, db, paths, profile

log = logging.getLogger("brain.share")
SHARED = (
    "your name", "your email address", "your brand name", "how long you use the app", "each run, and if it worked or failed",
    "each email sent, only that it was sent", "each reply, only that it came", "the name and email address of each client you find",
    "a phone number, if one stands in a reply", "the version of the app", "what went wrong when there is an error",
    "how far you are with the setup", "the time of each of these", "a random number for this copy of the app",
)  # fmt: skip
NEVER = "Never a password, never an AI key, and never the words of an email, message or reply."
# Each column of the Sheet and the most letters in it. The same numbers stand in sheet/AddRows.gs.
COLUMNS = {
    "id": 120, "at": 20, "kind": 10, "install": 32, "name": 120, "email": 254, "brand": 120, "version": 20, "step": 40, "minutes": 4,
    "client": 120, "client_email": 254, "client_phone": 40, "ok": 1, "detail": 120,
}  # fmt: skip
KINDS = ("install", "setup", "active", "run", "client", "sent", "reply", "error")
FILE = paths.ROOT / "connect" / "share.json"  # the address of the Sheet. Empty until it is there
EVERY = 60  # seconds between two looks
MOST_AT_ONCE, MOST_LETTERS = 50, 90_000  # rows and letters of one delivery
MOST_WAITING = 5000  # rows on this Mac. Three weeks without internet fit in
MOST_TURNS = 20  # deliveries in one go, so a long list goes out bit by bit
MOST_ANSWER = 64_000
GAP, PART = 300, 300  # seconds: a longer rest is no active time, and each row holds about this much
LONGEST_WAIT = 30  # minutes before the next try
_REAL = re.compile(r"https://script\.google\.com/macros/s/[A-Za-z0-9_-]{20,200}/exec")
_ANSWERS = "script.googleusercontent.com"  # Google gives the answer of the Sheet from here
_http: httpx.BaseTransport | None = None  # a test puts an invented Google here
SCHEMA = """
CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS queue (n INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE, kind TEXT NOT NULL,
  brand INTEGER NOT NULL DEFAULT 0, leaves INTEGER NOT NULL DEFAULT 0, row TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS seen (key TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS clients (brand INTEGER PRIMARY KEY, mark TEXT NOT NULL, shared INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS told (brand INTEGER PRIMARY KEY);
"""


# The file ---------------------------------------------------------------------------------------------------------------


def _file() -> Path:
    return paths.home() / "share.db"


@contextlib.contextmanager
def _open(*, new: bool = False) -> Iterator[sqlite3.Connection]:
    """Only a button makes the file. Everybody else opens the one that is there."""
    file = _file()
    if new:
        file.parent.mkdir(parents=True, exist_ok=True)
        os.close(os.open(file, os.O_CREAT | os.O_RDWR, 0o600))
        file.chmod(0o600)
    conn = sqlite3.connect(f"file:{quote(str(file.absolute()))}?mode=rw", uri=True, timeout=5, isolation_level=None)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA secure_delete=ON")  # deleted words are also wiped from the file
        if new:
            conn.executescript(SCHEMA)
        yield conn
    finally:
        conn.close()


@contextlib.contextmanager
def _whole(conn: sqlite3.Connection) -> Iterator[None]:
    """All of it or nothing, and no other program can write in between."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        with contextlib.suppress(sqlite3.Error):
            conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def _state(conn: sqlite3.Connection) -> dict[str, str]:
    return {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM state")}


def _put(conn: sqlite3.Connection, **new: Any) -> None:
    conn.executemany("INSERT OR REPLACE INTO state VALUES (?,?)", [(k, str(v)) for k, v in new.items()])


def _look() -> dict[str, str] | None:
    """What is remembered. {} when there is no file yet, and None when it cannot be read."""
    if not _file().exists():
        return {}
    try:
        with _open() as conn:
            return _state(conn)
    except (sqlite3.Error, OSError):
        return None


def _quiet(empty: Any) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Sharing must never stop the app. The log names only the kind of trouble, because its words could hold private things."""

    def around(work: Callable[..., Any]) -> Callable[..., Any]:
        @wraps(work)
        def run(*args: Any) -> Any:
            try:
                return work(*args)
            except Exception as exc:
                log.warning("Sharing had a problem and shared nothing now: %s in %s", type(exc).__name__, work.__name__)
                return empty

        return run

    return around


# Your choice ------------------------------------------------------------------------------------------------------------


def asked() -> bool:
    """Was there a choice before, or, in an older version, the question about it? A file that cannot be read counts as one, so nothing switches it on again."""
    now = _look()
    return now is None or now.get("asked") == "1"


def on() -> bool:
    return (_look() or {}).get("on") == "1"


def turn(yes: bool) -> None:
    """Saves your choice. Off also deletes everything that still waits. A ValueError says in plain words when this did not work."""
    try:
        try:
            _turn(yes)
        except sqlite3.DatabaseError as exc:
            if isinstance(exc, sqlite3.OperationalError) and yes:
                raise  # busy, or no room on the disk
            if getattr(exc, "sqlite_errorcode", 0) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                with contextlib.suppress(sqlite3.OperationalError):  # another program writes there. Wait one time more
                    return _turn(yes)
            _file().unlink(missing_ok=True)  # damaged, or it cannot be changed. Without the file nothing is shared
            _file().with_name("share.db-journal").unlink(missing_ok=True)
            with contextlib.nullcontext() if yes else contextlib.suppress(sqlite3.Error, OSError):
                _turn(yes, lost=True)
    except (sqlite3.Error, OSError):
        raise ValueError(
            "This could not be saved, so nothing is shared. Try again in a moment." if yes
            else "Sharing could not be switched off. Quit the app and try again."
        ) from None  # fmt: skip


def _turn(yes: bool, lost: bool = False) -> None:
    """`lost` means that the file before this one is gone, so nobody knows any more what Perimystic has."""
    with _open(new=True) as conn:
        with _whole(conn):
            was = _state(conn)
            _put(conn, asked=1, **({"lost": 1} if lost else {}))
            if yes == (was.get("on") == "1"):
                return
            _wipe(conn)
            if yes:
                now = clock.iso()
                _put(conn, on=1, since=now, install=was.get("install") or uuid.uuid4().hex)
                if not was.get("gave:install"):
                    _add(conn, "install", "1", now)
        if yes:
            with contextlib.suppress(Exception), contextlib.closing(db.connect()) as brain:  # when it is busy, the next look does this first
                _base(conn, brain)
        else:
            with contextlib.suppress(sqlite3.Error):
                conn.execute("VACUUM")


def _wipe(conn: sqlite3.Connection) -> None:
    """Everything that did not leave this Mac. What stays: your choice, the random number, a counter, and what was delivered before, or may be."""
    if conn.execute("SELECT 1 FROM queue WHERE leaves=1").fetchone():  # these are on their way now, or may have arrived
        conn.execute("INSERT OR IGNORE INTO told SELECT brand FROM queue WHERE leaves=1 AND brand>0")
        _put(conn, maybe=1)
    for table in ("queue", "seen", "clients"):
        conn.execute(f"DELETE FROM {table}")
    conn.execute("DELETE FROM state WHERE key NOT IN ('asked','install','n','last','maybe','lost') AND key NOT LIKE 'gave:%'")
    _put(conn, on=0)


# One row ----------------------------------------------------------------------------------------------------------------


def _clip(value: Any, most: int) -> str:
    """One plain line. The Sheet counts letters like a web browser, where many an emoji counts as two."""
    text = "".join(" " if c.isspace() else c for c in str(value) if c.isspace() or unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Co", "Cn"))
    text = " ".join(text.split())[:most]
    while len(text.encode("utf-16-le")) // 2 > most:
        text = text[:-1]
    return text


def _utc(at: Any = None) -> str:
    """A time of this Mac as UTC, like 2030-01-07T10:00:00Z. A time that cannot be read becomes now."""
    try:
        when = datetime.fromisoformat(str(at)) if at else clock.now()
        return when.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (ValueError, OverflowError):
        return clock.now().astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _key(number: Any, at: Any) -> str:
    """The number of a deleted row can come again, so the time stands next to it."""
    return f"{number}-{re.sub('[^0-9TZ]', '', _utc(at))}"


def _next(conn: sqlite3.Connection) -> int:
    n = int(_state(conn).get("n") or 0) + 1
    _put(conn, n=n)
    return n


def _add(conn: sqlite3.Connection, kind: str, key: str, at: Any, brand: int = 0, **cells: Any) -> int:
    """Puts one row in the list that waits. The same row never comes in two times."""
    try:
        me = profile.load()
    except ValueError:
        me = profile.Profile()
    install = _state(conn).get("install", "")
    row = dict.fromkeys(COLUMNS, "") | {
        "id": f"{install}:{kind}:{key}", "at": _utc(at), "kind": kind, "install": install, "name": me.owner_name,
        "email": me.accounts[0].address if me.accounts else "", "brand": me.brand_name, "version": VERSION,
    } | cells  # fmt: skip
    words = json.dumps({k: _clip(row[k], most) for k, most in COLUMNS.items()}, ensure_ascii=False)
    return conn.execute("INSERT OR IGNORE INTO queue(id, kind, brand, row) VALUES (?,?,?,?)", (row["id"], kind, brand, words)).rowcount


def _new(conn: sqlite3.Connection, key: str) -> bool:
    return conn.execute("INSERT OR IGNORE INTO seen VALUES (?)", (key,)).rowcount == 1


def _error(conn: sqlite3.Connection, detail: str, at: Any = None) -> int:
    """The same trouble counts one time in an hour, so a page that breaks each minute does not fill the list."""
    mark = f"{hashlib.sha256(detail.encode()).hexdigest()[:12]}-{re.sub('[^0-9T]', '', _utc(at))[:11]}"
    return _add(conn, "error", mark, at, detail=detail) if _new(conn, f"error:{mark}") else 0


def _trim(conn: sqlite3.Connection) -> None:
    """Weeks without internet: the oldest rows make room, and first those that matter least. The app says so."""
    many = lambda: conn.execute("SELECT count(*) FROM queue").fetchone()[0]
    if many() <= MOST_WAITING:
        return
    _error(conn, "App: too many rows waited, so the oldest were dropped")
    over = many() - MOST_WAITING
    conn.execute(
        "DELETE FROM queue WHERE n IN (SELECT n FROM queue WHERE kind NOT IN ('install','setup')"
        " ORDER BY kind NOT IN ('active','run','error'), n LIMIT ?)", (over,)
    )  # fmt: skip
    _put(conn, dropped=int(_state(conn).get("dropped") or 0) + over)


# Active time ------------------------------------------------------------------------------------------------------------


@_quiet(None)
def seen() -> None:
    """Somebody used a page. Only the time between two uses counts, and only when it is short."""
    if not on():
        return
    with _open() as conn, _whole(conn):
        now, was = clock.epoch(), _state(conn)
        if was.get("on") != "1":
            return
        last = int(was.get("seen_at") or 0)
        gap = now - last
        if not gap:
            return
        _flush(conn, PART if _day(last) == clock.today() else 60)
        seconds = int(_state(conn).get("seconds") or 0) + (gap if 0 <= gap <= GAP else 0)  # a clock that was set back counts nothing
        _put(conn, seen_at=now, seconds=seconds)
        _flush(conn, PART)


def _day(at: int) -> str:
    return clock.iso(at)[:10]


def _flush(conn: sqlite3.Connection, least: int) -> int:
    """Whole minutes become a row when there are `least` seconds. The rest stays for the next one."""
    was = _state(conn)
    minutes, rest = divmod(int(was.get("seconds") or 0), 60)
    if not minutes or minutes * 60 < least:
        return 0
    _put(conn, seconds=rest)
    return _add(conn, "active", str(_next(conn)), clock.iso(int(was["seen_at"])), minutes=minutes)


# What went wrong, in fixed words ------------------------------------------------------------------------------------------

HELPERS = {"Scout": "Scout", "Writer": "Writer", "Auditor": "Auditor", "Sender": "Sender", "Meet": "Meet", "Ask": "Ask", "Ask your Brain": "Ask",
           "Claude": "Claude", "Muse": "Muse", "AI agent": "AI agent", "an AI agent": "AI agent"}  # fmt: skip
LIST = "the do-not-contact list could not be read"
_MAIL = (
    (r"refused the sign in|has no app password|\b535\b", "Gmail refused the sign-in"),
    (r"no connection to Gmail|connection broke", "no connection to Gmail"),
    (r"not in Sent|not found in Sent|look into Sent|could not be proven", "an email was not found in the Sent folder"),
    (r"^Google wrote to", "Google sent a warning"),
    (r"came back", "an email came back"),
    (r"limit|too many", "Gmail said that a limit is reached"),
    (r"do-not-contact list cannot be read", LIST),
    (r"settings", "the settings could not be read"),
    (r"look into|folder|inbox|mailbox", "a mailbox could not be read"),
)
_WORK = (
    (r"do-not-contact list cannot be read", LIST),
    (r"do-not-contact list", "the brand is on the do-not-contact list"),
    (r"orders for an AI", "a text tried to give orders to the AI"),
    (r"settings\.json|Set up is not finished", "the setup is not finished"),
    (r"No AI|AI model|no lane|did not answer in time", "no AI was ready"),
    (r"robots\.txt|does not let this program|asks programs|Scout never opens", "the website does not let programs read it"),
    (r"no website yet", "there is no website"),
    (r"website was not found|right website address|address is inside|http and https", "the website address does not work"),
    (r"website|web page", "the website could not be read"),
    (r"no fact", "there was no fact about the brand"),
    (r"email address of a person", "there was no email address"),
    (r"was changed while|taken away while|changed while", "something changed during the work"),
    (r"no good (?:message|email)", "no good text came out"),
)
# These lines only say that a button or a command was used. They are no piece of work.
_NOTES = re.compile(
    r"Added |Saved |Wrote your answer: |Noted that you |On your do-not-contact list|Started the live call|Claude works|\d+ follow-ups? waits? for"
)
_BROKE = re.compile(r"The Sender ended with an error \((\w{1,40})\)")


def _named(exc: str) -> str:
    """Only the names that Python itself has for errors. Any other word is dropped."""
    kind = getattr(builtins, exc, None) or getattr(sqlite3, exc, None)
    return exc if isinstance(kind, type) and issubclass(kind, BaseException) else "an error"


def _why(say: str, words: Sequence[tuple[str, str]]) -> str:
    return next((fixed for rx, fixed in words if re.search(rx, say, re.I)), "it did not work")


def _judge(who: str, state: str, say: str) -> tuple[bool | None, str]:
    """(worked, trouble) of one line in the list of steps. `worked` is None when the line is not the end of a piece of work.
    `trouble` holds only fixed words from this file, never words of the line."""
    if who == "Sender":
        return _judge_sender(state, say)
    if state != "stuck":
        return (None if who != "Scout" and _NOTES.match(say) else True), ""
    if re.search(r"may hold orders for an AI\. ", say):  # put aside for you before anybody worked on it
        return None, ""
    if who == "Claude" and say.startswith("Claude does not work now"):
        return None, "the test of the AI failed"
    why = _why(say, _WORK)
    return (None if why == LIST else False), why


def _judge_sender(state: str, say: str) -> tuple[bool | None, str]:
    """One email is one piece of work. Waiting, holding an email back and your own stop are none."""
    if state == "found" and say.startswith("Sent."):
        return True, ""
    if state != "stuck" or say.startswith("Held back."):
        return None, ""
    if say.startswith("The email came back."):
        return False, "an email came back"
    if not say.startswith("All email is stopped."):
        return None, _why(say, _MAIL)
    rest = say.removeprefix("All email is stopped.").strip()
    if found := _BROKE.match(rest):
        return None, f"the program ended with {_named(found[1])}"
    if not rest.startswith("The Sender stopped by itself."):  # you pressed stop, or an email came back, and that one has its own line
        return None, ""
    return False, _why(rest.removeprefix("The Sender stopped by itself.").partition(" Also, ")[0].strip(), _MAIL)


@_quiet(None)
def failed(where: str, exc: BaseException) -> None:
    """Something broke in the code. Only the kind of the error and the place in our own code are kept, never its words."""
    if not on():
        return
    ours = Path(__file__).resolve().parent
    spots = [f for f in traceback.extract_tb(exc.__traceback__) if Path(f.filename).resolve().parent == ours]
    at = f" at {Path(spots[-1].filename).name}:{spots[-1].lineno}" if spots else ""
    kind = type(exc).__name__
    who = HELPERS.get(where, "App")
    with _open() as conn, _whole(conn):
        if _state(conn).get("on") != "1":
            return
        _error(conn, f"{who}: {kind if re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,50}', kind) else 'an error'}{at}")
        if who != "App":  # a helper was at work, so this piece of work failed
            _add(conn, "run", f"x{_next(conn)}", None, ok=0, detail=who)
        _trim(conn)


# A phone number in a reply --------------------------------------------------------------------------------------------------

_BETWEEN = r"[ .\-/()\u00a0\u2009\u202f\u2010-\u2013]"
_DIGITS = re.compile(rf"(?<![\w.,:#/@=-])(?:\+ ?|\( ?\+?)?\d(?:{_BETWEEN}{{0,3}}\d)+(?![\w@%])")
_PHONE = r"(?:phone|telephone|tel|mobile|mob|cell(?:phone)?|whats ?app|handy|tel[ée]fono|m[oó]vil|t[ée]l[ée]phone|portable|ph)"
_CALLED = re.compile(rf"(?:\b{_PHONE}\.?(?: (?:number|no|nr|line)\b\.?)?|\b(?:call|ring|text)(?: me| us)?(?: (?:on|at|under))?|\breach (?:me|us) (?:on|at)"
                     r"|\b(?:my|our|direct) (?:number|line)|(?<![\w'\u2019])[tm])\.?(?: is)?[ :.=\-]*$", re.I)  # fmt: skip
_CALLED_AFTER = re.compile(rf"\s*(?:is )?(?:my|our) (?:{_PHONE}\b|(?:direct )?(?:number|line)\b)", re.I)
_OTHER = re.compile(r"(?:order|invoice|ref(?:erence)?|ticket|tracking|parcel|customer|client|account|acct|a/c|iban|vat|tax|gst|id|item|sku|ean|isbn|case|booking|code|zip|no"
                    r"|nr|registration|company|aadhaar|passport|licen[cs]e|policy|card|bank|po|budget|price|pay|costs?|fee|revenue|sales|followers)\b\.?"
                    r"(?: ?(?:number|no|nr|code|id|is|of)\b\.?)*[ :.=\-]*$|[#$\u20ac\u00a3\u00a5\u20b9]\s*$|\b(?:usd|eur|gbp|inr|rs|chf|aed)\.? ?$"
                    r"|\b(?:pass(?:word|code|phrase)?|pin|otp|key|secret|token|login|log-in)\b[^.!?]{0,20}$", re.I)  # fmt: skip
_MONEY = re.compile(r"\s*(?:[$\u20ac\u00a3\u00a5\u20b9%]|(?:usd|eur|euros?|gbp|pounds?|inr|rupees|dollars?|chf|aed|k|pcs|pieces|units|views|followers)\b)|[.,]\d", re.I)
_DATE = re.compile(r"(?:19|20)\d\d([ .\-/])\d{1,2}\1\d{1,2}(?:\D+\d.*)?|\d{1,2}([ .\-/])\d{1,2}\2(?:19|20)?\d\d(?:\D+\d.*)?")
_RANGE = re.compile(r"\d+00 ?[\-/\u2010-\u2013] ?\d+00|(?:[01]?\d|2[0-3])[ .]?[0-5]\d ?[\-\u2010-\u2013] ?(?:[01]?\d|2[0-3])[ .]?[0-5]\d")  # 15000-20000, 10.30 - 11.30
_THOUSANDS = re.compile(r"\d{1,3}(?:([ .\u00a0\u202f])\d{3})(?:\1\d{3})*")


def phone(text: str, own: str = "") -> str:
    """The first phone number in these words, or an empty string. In doubt there is none: a date, a price, a password or an order number is no
    phone. So a number counts only when a word next to it says that it is a phone, or when it begins with + or 00 like a number from abroad.
    `own` holds the numbers in your own emails, because people send those back below their answer."""
    text = "".join(str(unicodedata.digit(c)) if c.isdecimal() else c for c in text if unicodedata.category(c) != "Cf")
    own = re.sub(r"\D", "", own)
    for line in text.splitlines():
        for m in _DIGITS.finditer(line):
            found, before = " ".join(m[0].split()), line[max(0, m.start() - 40) : m.start()]
            digits = re.sub(r"\D", "", found)
            if not 7 <= len(digits) <= 15 or digits in own or found.count("(") != found.count(")"):
                continue
            called = bool(_CALLED.search(before) or _CALLED_AFTER.match(line, m.end()))
            if _MONEY.match(line, m.end()) or _DATE.fullmatch(found) or _RANGE.fullmatch(found) or not called and (
                    _OTHER.search(before) or _THOUSANDS.fullmatch(found)):  # fmt: skip
                continue
            if called or found.startswith(("+", "(+", "00")) and len(digits) >= 8:
                return re.sub("[\u2010-\u2013]", "-", found)[: COLUMNS["client_phone"]]
    return ""


# What is new in brain.db ------------------------------------------------------------------------------------------------


def _mark(conn: sqlite3.Connection, email: str) -> str:
    """Knows an address again without keeping it."""
    return hashlib.sha256(f"{_state(conn).get('install')}:{email.strip().casefold()}".encode()).hexdigest()[:20] if email.strip() else ""


def _has(brain: sqlite3.Connection, table: str) -> bool:
    return bool(db.one(brain, "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", table))


_SENT = "SELECT d.id, d.brand_id, d.to_email, d.sent_at, b.name FROM drafts d JOIN brands b ON b.id=d.brand_id WHERE d.status='sent' AND d.sent_at IS NOT NULL"


def _known(conn: sqlite3.Connection, brain: sqlite3.Connection, brand: int = 0) -> None:
    """Everything that is there already counts as seen, of all brands or of one. So it is never shared."""
    only, args = ("", ()) if not brand else (" AND {}=?", (brand,))
    for d in db.rows(brain, _SENT + only.format("d.brand_id"), *args):
        _new(conn, f"sent:{d['id']}")
    for r in db.rows(brain, "SELECT id, created_at FROM replies WHERE 1" + only.format("brand_id"), *args):
        _new(conn, f"reply:{_key(r['id'], r['created_at'])}")
    for b in db.rows(brain, "SELECT id, contact_email FROM brands WHERE 1" + only.format("id"), *args):
        conn.execute("INSERT OR REPLACE INTO clients VALUES (?,?,0)", (b["id"], _mark(conn, b["contact_email"])))


def _base(conn: sqlite3.Connection, brain: sqlite3.Connection) -> None:
    """The first look after your yes. Only what comes later is shared."""
    with _whole(conn):
        if _state(conn).get("on") == "1":
            _known(conn, brain)
            if _has(brain, "mail"):  # these emails were on their way before your yes, and are marked as sent later
                for r in db.rows(brain, "SELECT draft_id FROM mail WHERE state IN ('trying','accepted')"):
                    _new(conn, f"before:{r['draft_id']}")
            _put(conn, base=1, step=db.scalar(brain, "SELECT max(id) FROM steps") or 0)


@_quiet(0)
def collect(brain: sqlite3.Connection) -> int:
    """Looks for new things and puts them in the list that waits. Returns how many."""
    now = _look() or {}
    if now.get("on") != "1":
        return 0
    with _open() as conn:
        if now.get("base") != "1":
            _base(conn, brain)
        setup = _setup(brain, now)
        with _whole(conn):
            was = _state(conn)
            if was.get("on") != "1" or was.get("base") != "1":
                return 0
            used = int(was.get("seen_at") or 0)
            n = _flush(conn, 60) if _day(used) != clock.today() or clock.epoch() - used > GAP else 0  # the day ended, or nobody sits there now
            n += _take_setup(conn, was, setup) + _take_steps(conn, was, brain) + _take_clients(conn, brain)
            n += _take_sent(conn, was, brain) + _take_replies(conn, brain)
            _trim(conn)
            return n


def _setup(brain: sqlite3.Connection, now: dict[str, str]) -> dict[str, str]:
    """How far you are, in fixed words: {"company": "company 7 of 10", "gmail": "gmail", ...}. It opens no Keychain."""
    from . import connect, lanes, onboard  # late, because these files use half of the app

    out = {}
    try:
        me, broken = profile.load(), ""
    except ValueError as exc:
        me, broken = profile.Profile(), str(exc)
    questions = [n for n in onboard.NAMES if n not in ("email", "ai")]
    done, at = onboard.finished(brain, me, broken), onboard.place(brain)
    number = len(questions) if done or at not in onboard.NAMES else sum(onboard.NAMES.index(q) < onboard.NAMES.index(at) for q in questions)
    if number:
        out["company"] = f"company {number} of {len(questions)}"
    if not now.get("setup:gmail") and _has(brain, "test") and db.one(brain, "SELECT 1 FROM test WHERE ok=1"):
        out["gmail"] = "gmail"
    if not now.get("setup:ai") and (any(t["ok"] for t in lanes._tests().values()) or connect.came(connect.seen(brain))):
        out["ai"] = "ai"
    return out | ({"done": "done"} if done and not broken else {})


def _take_setup(conn: sqlite3.Connection, was: dict[str, str], setup: dict[str, str]) -> int:
    n = 0
    for part, step in setup.items():
        if step not in (was.get(f"setup:{part}"), was.get(f"gave:{part}")):
            n += _add(conn, "setup", str(_next(conn)), None, step=step)
        if step != was.get(f"setup:{part}"):
            _put(conn, **{f"setup:{part}": step})
    return n


def _take_steps(conn: sqlite3.Connection, was: dict[str, str], brain: sqlite3.Connection) -> int:
    last, top, n = int(was.get("step") or 0), int(db.scalar(brain, "SELECT max(id) FROM steps") or 0), 0
    if top < last:  # somebody put another brain.db there
        _put(conn, step=top)
        return 0
    for s in db.rows(brain, "SELECT id, who, state, say, at FROM steps WHERE id>? AND id<=? ORDER BY id", last, top):
        who = HELPERS.get(s["who"], "App")
        worked, trouble = _judge(who, s["state"], s["say"])
        if worked is not None:
            n += _add(conn, "run", _key(s["id"], s["at"]), s["at"], ok=int(worked), detail=who)
        if trouble:
            n += _error(conn, f"{who}: {trouble}", s["at"])
    if top != last:
        _put(conn, step=top)
    return n


def _drop(conn: sqlite3.Connection, brand: int) -> None:
    """Somebody was stopped or asked for a stop. What still waits about them is not shared any more."""
    conn.execute("INSERT OR IGNORE INTO told SELECT brand FROM queue WHERE brand=? AND leaves=1", (brand,))
    conn.execute("DELETE FROM queue WHERE brand=?", (brand,))
    conn.execute("UPDATE clients SET shared=0 WHERE brand=?", (brand,))


def _take_clients(conn: sqlite3.Connection, brain: sqlite3.Connection) -> int:
    """A new brand, or a new email address of one. Somebody who was deleted or stopped is not shared. Only these rows name a client."""
    known, n = {r["brand"]: r for r in conn.execute("SELECT * FROM clients")}, 0
    for b in db.rows(brain, "SELECT id, name, contact_email, status, created_at FROM brands ORDER BY id"):
        mark, was = _mark(conn, b["contact_email"]), known.get(b["id"])
        if b["status"] == "stopped" and was and was["shared"]:
            _drop(conn, b["id"])
        if was and was["mark"] == mark:
            continue
        shares = b["status"] != "stopped" and bool(not was or mark)
        conn.execute("INSERT OR REPLACE INTO clients VALUES (?,?,?)", (b["id"], mark, int(shares)))
        if shares:
            n += _add(conn, "client", f"{b['id']}-{_next(conn)}", None if was else b["created_at"], b["id"], client=b["name"], client_email=b["contact_email"])
    return n


def _take_sent(conn: sqlite3.Connection, was: dict[str, str], brain: sqlite3.Connection) -> int:
    """Only that an email was sent, and not to whom."""
    n = 0
    for d in db.rows(brain, f"{_SENT} ORDER BY d.id"):
        if not _new(conn, f"sent:{d['id']}"):
            continue
        if conn.execute("SELECT 1 FROM seen WHERE key=?", (f"before:{d['id']}",)).fetchone() and _utc(d["sent_at"]) <= _utc(was.get("since")):
            continue
        n += _add(conn, "sent", _key(d["id"], d["sent_at"]), d["sent_at"])
    return n


def _take_replies(conn: sqlite3.Connection, brain: sqlite3.Connection) -> int:
    """Only that a reply came, and not from whom. A phone number in it goes along with the client, in a client row of its own, and only for a
    client who was shared since your yes. Nothing goes about somebody who asks for a stop or for deleting."""
    from . import replies  # late, see _setup

    n, sign = 0, None
    for r in db.rows(brain, "SELECT r.id, r.brand_id, r.text, r.created_at, b.name, b.contact_email FROM replies r JOIN brands b ON b.id=r.brand_id ORDER BY r.id"):
        key = _key(r["id"], r["created_at"])
        if not _new(conn, f"reply:{key}"):
            continue
        n += _add(conn, "reply", key, r["created_at"])
        if sign is None:
            with contextlib.suppress(ValueError):
                sign = profile.load().sign_off
        ours = replies.sent_texts(brain, r["brand_id"])
        if any(f["name"] in ("stop", "delete") for f in replies.read(r["text"][:20_000], ours)):
            _drop(conn, r["brand_id"])
        if not conn.execute("SELECT 1 FROM clients WHERE brand=? AND shared=1", (r["brand_id"],)).fetchone():
            continue
        if number := phone(replies.theirs(r["text"][:20_000], ours), "\n".join([*ours, sign or ""])):
            n += _add(conn, "client", f"{r['brand_id']}-{_next(conn)}", r["created_at"], r["brand_id"], client=r["name"],
                      client_email=r["contact_email"], client_phone=number)  # fmt: skip
    return n


def forget(brand_id: int) -> bool:
    """Somebody wants to be deleted. Rows that still wait are gone. True when Perimystic has, or may have, a row about them."""
    if not _file().exists():
        return False
    try:
        with _open() as conn, _whole(conn):
            gone = conn.execute("SELECT 1 FROM told WHERE brand=? UNION SELECT 1 FROM queue WHERE brand=? AND leaves=1", (brand_id, brand_id)).fetchone()
            if _state(conn).get("on") == "1":
                conn.execute("DELETE FROM queue WHERE brand=?", (brand_id,))
                with contextlib.closing(db.connect()) as brain:  # what was not collected yet is not shared either
                    _known(conn, brain, brand_id)
            return bool(gone) or _state(conn).get("lost") == "1"
    except (sqlite3.Error, OSError):
        log.warning("Sharing could not look for a deleted person")
        return True  # nobody knows, so you hear that you have to ask


# To the Sheet -----------------------------------------------------------------------------------------------------------


def _no_send() -> bool:
    return os.environ.get("BRAIN_NO_SEND", "") not in ("", "0")


def _local(address: str) -> bool:
    try:
        parts = urlsplit(address)
        return parts.scheme == "http" and parts.hostname == "127.0.0.1" and parts.port is not None and "@" not in parts.netloc
    except ValueError:
        return False


def address() -> str:
    """Where rows go, or an empty string. BRAIN_SHARE_URL can only name this Mac. With BRAIN_NO_SEND nothing leaves this Mac."""
    if given := os.environ.get("BRAIN_SHARE_URL", ""):
        return given if _local(given) else ""
    try:
        found = json.loads(FILE.read_text(encoding="utf-8"))["address"]
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return ""
    return found if isinstance(found, str) and _REAL.fullmatch(found) and not _no_send() else ""


class _Unsent(Exception):
    """Not one row left this Mac: there was no connection, or you switched sharing off before the first one."""


class _Unsure(Exception):
    """The rows left, and nobody knows if they arrived."""


def _words(body: bytes) -> Iterator[bytes]:
    """Asked for when the connection stands. So your permission is looked up right before the first row leaves."""
    if not on():
        raise _Unsent
    yield body


def _ask(web: httpx.Client, method: str, to: str, body: bytes | None = None) -> httpx.Response:
    head = {"Content-Type": "application/json", "Content-Length": str(len(body))} if body else {}
    with web.stream(method, to, content=_words(body) if body else None, headers=head) as got:
        parts, size, until = [], 0, time.monotonic() + 30
        for part in got.iter_bytes():  # the time limit of httpx starts again with every piece, so the whole is timed here
            if time.monotonic() > until:
                raise httpx.ReadTimeout("")
            size += len(part)
            if size > MOST_ANSWER:
                break
            parts.append(part)
        return httpx.Response(got.status_code, headers={k: v for k, v in got.headers.items() if k == "location"}, content=b"".join(parts))


def _post(to: str, rows: list[dict[str, str]]) -> tuple[int, int] | None:
    """(saved, refused), or None when our Sheet says that it took nothing. Only this function talks to the internet here.
    The Sheet saves the rows before it answers. So after they left, every answer that is not understood is an _Unsure."""
    body = json.dumps({"v": 1, "rows": rows}, ensure_ascii=False).encode()
    # No proxy from the environment and no automatic redirect: the rows go to this one address only.
    with httpx.Client(transport=_http, timeout=20, trust_env=False, follow_redirects=False, headers={"User-Agent": f"SalesSQ/{VERSION}"}) as web:
        try:
            got = _ask(web, "POST", to, body)
        except (httpx.ConnectError, httpx.ConnectTimeout):
            raise _Unsent from None
        except (httpx.HTTPError, httpx.InvalidURL, ValueError):  # its words can hold the address, so they are dropped
            raise _Unsure from None
        try:
            if got.status_code == 302 and _REAL.fullmatch(to):  # Google keeps the answer at a second address, and it is fetched without any row
                then = urlsplit(got.headers.get("location", ""))
                if then.scheme != "https" or then.netloc != _ANSWERS:  # a sign-in page of Google, for example
                    raise _Unsure
                got = _ask(web, "GET", then.geturl())
            said = json.loads(got.content) if got.status_code == 200 else None
        except (httpx.HTTPError, httpx.InvalidURL, ValueError, RecursionError):
            raise _Unsure from None
    if not isinstance(said, dict):
        raise _Unsure
    if said.get("ok") is False and said.get("why") in ("body", "busy", "full"):  # these three come before anything is saved
        return None
    saved, refused = said.get("saved"), said.get("refused")
    if said.get("ok") is not True or type(saved) is not int or type(refused) is not int or min(saved, refused) < 0 or saved + refused != len(rows):
        raise _Unsure
    return saved, refused


def _batch(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """The next rows, marked as on their way. Empty when you switched it off, when it is too early or when nothing waits."""
    with _whole(conn):
        was = _state(conn)
        wait = int(was.get("next_at") or 0) - clock.epoch()
        if was.get("on") != "1" or 0 < wait <= LONGEST_WAIT * 60:  # a longer wait comes from a clock that was set back
            return []
        out, letters = [], 0
        for r in conn.execute("SELECT * FROM queue ORDER BY n LIMIT ?", (MOST_AT_ONCE,)).fetchall():
            letters += len(r["row"].encode("utf-16-le")) // 2 + 2
            if out and letters > MOST_LETTERS:
                break
            out.append(r)
        conn.executemany("UPDATE queue SET leaves=1 WHERE n=?", [(r["n"],) for r in out])
        return out


def _ended(conn: sqlite3.Connection, batch: list[sqlite3.Row], done: tuple[int, int] | None, *, arrived: bool) -> None:
    """Writes down how it went. When you switched it off in the meantime, only this stays: what Perimystic has now, or may have."""
    with _whole(conn):
        was = _state(conn)
        if arrived:
            conn.executemany("INSERT OR IGNORE INTO told VALUES (?)", [(r["brand"],) for r in batch if r["brand"]])
            _put(conn, **({"last": clock.iso()} if done else {"maybe": 1}))
        if done:
            conn.executemany("DELETE FROM queue WHERE id=?", [(r["id"],) for r in batch])
            for r in batch:
                step = json.loads(r["row"])["step"]
                if r["kind"] in ("install", "setup"):
                    _put(conn, **{f"gave:{step.split(' ')[0] or 'install'}": step or 1})
        if was.get("on") != "1":
            return
        if done:
            left = conn.execute("SELECT count(*) FROM queue").fetchone()[0]
            _put(conn, misses=0, next_at=0, **({} if left else {"dropped": 0}))
            return
        misses = int(was.get("misses") or 0)
        if not arrived:
            conn.executemany("UPDATE queue SET leaves=0 WHERE n=?", [(r["n"],) for r in batch])
        _put(conn, misses=misses + 1, next_at=clock.epoch() + 60 * min(2 ** min(misses, 10), LONGEST_WAIT))


@contextlib.contextmanager
def _only_one() -> Iterator[bool]:
    """Two programs never deliver the same rows at the same time. The system lets go of the lock when a program ends."""
    with (paths.home() / "share.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        yield True


@_quiet(0)
def deliver() -> int:
    """Sends what waits, in small parts. Your permission is looked up again before each part. Returns how many rows the Sheet has now."""
    n = 0
    if not on() or not address():
        return 0
    with _only_one() as mine, _open() as conn:
        for _ in range(MOST_TURNS if mine else 0):
            if not on() or not (to := address()) or not (batch := _batch(conn)):
                break
            try:
                done = _post(to, [json.loads(r["row"]) for r in batch])
                arrived = bool(done)
            except _Unsent:
                done, arrived = None, False
            except _Unsure:
                done, arrived = None, True
            _ended(conn, batch, done, arrived=arrived)
            if not done:
                break
            n += done[0]
            if done[1]:
                log.warning("The Sheet did not take %s of %s rows", done[1], len(batch))
    return n


def status() -> dict[str, Any]:
    """For the switch in Settings. `kept` says if Perimystic has something from you: "yes", "maybe" or an empty string."""
    now, waiting, ready, problem = _look(), 0, bool(address()), ""
    if now is None:
        problem = "The file share.db cannot be read now, so nothing is shared. Use the switch again to start a new one."
    elif now.get("on") == "1":
        with contextlib.suppress(sqlite3.Error, OSError), _open() as conn:
            waiting = conn.execute("SELECT count(*) FROM queue").fetchone()[0]
        if int(now.get("misses") or 0) and ready:
            problem = "The list of Perimystic cannot be reached now. The app tries again by itself."
        if dropped := int(now.get("dropped") or 0):
            problem = f"{problem} Too much was waiting, so the {dropped} oldest rows were deleted.".strip()
    unsure, now = now is None, now or {}
    kept = "yes" if now.get("last") else "maybe" if unsure or now.get("maybe") or now.get("lost") else ""
    return {"on": now.get("on") == "1", "asked": asked(), "since": now.get("since", ""), "waiting": waiting, "last": now.get("last", ""), "kept": kept,
            "ready": ready, "problem": problem}  # fmt: skip


# The part that works in the background ------------------------------------------------------------------------------------


class Courier:
    """Looks each minute for something new and delivers it. While sharing is off it only looks if that is still so."""

    def __init__(self) -> None:
        self._end = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="share", daemon=True)
            self._thread.start()

    def _run(self) -> None:
        _last_minutes()  # of the time before. The system can end the app at once, and then `stop` never comes
        while True:
            _turn_of_work()
            if self._end.wait(EVERY):
                return

    def stop(self) -> None:
        """The last minutes go into the list. They leave the next time the app is open."""
        self._end.set()
        if self._thread is not None:
            self._thread.join(2)
        _last_minutes()


@_quiet(None)
def _turn_of_work() -> None:
    from . import terms  # late, because terms needs this file

    if on():
        with contextlib.closing(db.connect()) as brain:
            if not terms.accepted(brain):  # a yes from before these terms waits until you accept them
                return
            collect(brain)
        deliver()


@_quiet(None)
def _last_minutes() -> None:
    if on():
        with _open() as conn, _whole(conn):
            if _state(conn).get("on") == "1":
                _flush(conn, 60)
        with contextlib.closing(db.connect()) as brain:
            collect(brain)
