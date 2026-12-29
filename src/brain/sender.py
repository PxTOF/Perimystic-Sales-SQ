"""The Sender. After your yes and one press that starts it, it sends those exact emails by itself, slowly, from your own Gmail accounts.
You send none of them by hand, and no AI agent can send one.

Only this file may talk to a mailbox. It sends an email only when you said yes to exactly that text, when every check is still
good at that moment, and when there was no earlier try. A warning, or one single email that comes back, stops all email until you open it again.

What is remembered: one row in the table `mail` for each try. The row is written before the email leaves, so a crash can never
send an email twice. An email counts as proven only when it was found in the Sent folder of the account."""

from __future__ import annotations

import base64
import contextlib
import email
import email.policy
import fcntl
import html
import imaplib
import io
import logging
import os
import random
import re
import smtplib
import sqlite3
import ssl
import subprocess
import sys
import threading
import time
import unicodedata
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import timedelta
from email.generator import BytesGenerator
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from typing import Any

from . import approval, clock, db, exclusions, keys, mailcheck, paths, profile

log = logging.getLogger("brain.sender")
GAP = (200, 400)  # seconds between two emails, whichever account sends. It is no setting, on purpose
LOOKS, LOOK_WAIT = 12, 10.0  # how often and how long the Sent folder is asked for a new email
TEST_LOOKS, TEST_WAIT = 6, 5.0  # a page waits for this one
LOOK_BACK = 2  # days in which an email that was not proven is looked up again
MOST_NAMED = 2  # addresses that came back, named in the reason of a stop
WATCH_AFTER = 1800  # seconds in which bounces are still looked for after the last email
WATCH_EVERY = 180  # shorter than the shortest gap
OFFLINE_WAIT, QUIET_WAIT = 300, 60
MOST_NEWS = 50  # reports read in one look. The next look takes the rest
SERVICE = keys.PREFIX + "gmail-"
TEST_SUBJECT = "Test of the Sender"
SWITCHED_OFF = "Sending is switched off on this Mac (BRAIN_NO_SEND). No email goes out."
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_PASSWORD = re.compile(r"[a-z]{16}")
_WARNING = re.compile(
    r"limit|\bblock(?:ed|ing|list(?:ed)?)?\b|spam|unsolicited|unusual|suspicious|suspend|\bpolic(?:y|ies)|\brate\b|reputation|\b[45]\.7\.\d+", re.I
)
_RETURNED = re.compile(  # the subject of a mail server that gives an email back. An answer begins with "Re:"
    r"^(?!\s*(?:re|aw|sv|fwd?)\s*:).*(?:failure notice|undeliver|not (?:be )?delivered|return(?:ed|ing) (?:mail|message|to sender)"
    r"|\b(?:delivery|mail|message)\b.{0,30}\b(?:fail|error|reject|refused|blocked))", re.I
)
_LATE = re.compile(r"do not need to resend|(?:will|still) be(?:ing)? retried|(?:will|still) (?:retry|(?:keep|continue) (?:to try|trying))|attempts will continue", re.I)
SCHEMA = """
CREATE TABLE IF NOT EXISTS mail (id INTEGER PRIMARY KEY, draft_id INTEGER NOT NULL, approved_at TEXT NOT NULL,
  brand TEXT NOT NULL, recipient TEXT NOT NULL, account TEXT NOT NULL, message_id TEXT NOT NULL UNIQUE, subject TEXT NOT NULL,
  state TEXT NOT NULL CHECK (state IN ('trying','accepted','proven','unproven','bounced','refused')),
  say TEXT NOT NULL DEFAULT '', day TEXT NOT NULL, at TEXT NOT NULL, back_day TEXT, UNIQUE (draft_id, approved_at));
CREATE TABLE IF NOT EXISTS held (draft_id INTEGER PRIMARY KEY, approved_at TEXT NOT NULL, brand TEXT NOT NULL,
  recipient TEXT NOT NULL, say TEXT NOT NULL, sticky INTEGER NOT NULL, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS test (account TEXT PRIMARY KEY, ok INTEGER NOT NULL, say TEXT NOT NULL, at TEXT NOT NULL);
"""


class Warned(Exception):
    """Gmail said something that must stop all email. Its words go on the page."""


class NoSignIn(Warned):
    """Gmail does not let this account in, or it has no app password any more."""


class Offline(Exception):
    """No connection, or something cannot be read now. Nothing left, so it is tried again later."""


class Lost(Exception):
    """The connection broke while an email was on its way. Nobody knows yet if it left."""


class BadAddress(Exception):
    """This one address does not exist."""


class Unready(ValueError):
    """The settings cannot be read. Its words go on the page."""


HISTORY = 14  # days on the page
_told: set[tuple[str, str, str, str]] = set()
_asking = threading.Lock()


def switched_off() -> bool:
    return os.environ.get("BRAIN_NO_SEND", "") not in ("", "0")


def _tell(conn: sqlite3.Connection, say: str, state: str = "done", brand: str = "") -> None:
    """One step for the page. The program looks at the same email again every minute, so each step is told once a day."""
    if (key := (str(paths.home()), clock.today(), brand, say)) not in _told:
        _told.add(key)
        db.step(conn, "Sender", say, state, brand)


# What is remembered ----------------------------------------------------------------------------------------------------


def setup(conn: sqlite3.Connection) -> None:
    if db.scalar(conn, "SELECT count(*) FROM sqlite_master WHERE type='table' AND name IN ('mail','held','test')") < 3:
        conn.executescript(SCHEMA)


@contextmanager
def _whole(conn: sqlite3.Connection) -> Iterator[None]:
    """All of it or nothing, and no other program can write in between."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def _mark(conn: sqlite3.Connection, mail_id: int, state: str, say: str = "") -> None:
    conn.execute("UPDATE mail SET state=?, say=? WHERE id=?", (state, say, mail_id))


def _hold(conn: sqlite3.Connection, d: sqlite3.Row, say: str, *, sticky: bool) -> None:
    """`sticky` stays until you give a new yes. The others are looked at again each time."""
    _tell(conn, f"Held back. {say}", "stuck", d["brand"])
    conn.execute(
        "INSERT OR REPLACE INTO held VALUES (?,?,?,?,?,?,?)",
        (d["id"], d["approved_at"], d["brand"], d["to_email"], say, int(sticky), clock.iso()),
    )


# Accounts --------------------------------------------------------------------------------------------------------------


def _me() -> profile.Profile:
    """Read again each time, so a change on the Set up page counts from the next email on."""
    try:
        return profile.load()
    except ValueError as exc:
        raise Unready(str(exc)) from None


def _takes_no_mail(conn: sqlite3.Connection, address: str) -> bool:
    """Does the check of the mail servers say that no email can arrive there? One that comes back would stop all email. Not known is no reason to wait."""
    try:
        from . import mailcheck
    except ImportError:
        return False
    return bool(mailcheck.known_bad(conn, address))


def limits() -> dict[str, int]:
    return {a.address: a.daily_limit for a in _me().accounts}


def _password(address: str) -> str | None:
    value = keys._find(SERVICE + address)
    return value if value and _PASSWORD.fullmatch(value) else None


def _known(address: str) -> str:
    address = address.strip().lower()
    if address not in limits():
        raise keys.KeyRefused("This account is not on the list. Add it on the Set up page first.")
    return address


def save_password(address: str, password: str) -> None:
    """Google shows 16 letters in four groups. The normal password of the account is refused here on purpose."""
    address, value = _known(address), re.sub(r"\s", "", password).lower()
    if not _PASSWORD.fullmatch(value):
        raise keys.KeyRefused("This is not an app password. It has 16 letters. Do not paste your normal password here.")
    keys._store(SERVICE + address, address, value)
    with contextlib.closing(db.connect()) as conn:
        setup(conn)
        conn.execute("DELETE FROM test WHERE account=?", (address,))


def _tests(conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    return {r["account"]: {"ok": bool(r["ok"]), "say": r["say"], "at": r["at"]} for r in db.rows(conn, "SELECT * FROM test")}


def reading(conn: sqlite3.Connection) -> dict[str, int]:
    """Accounts with a saved app password that passed their test. Also one with limit 0 is asked for answers and bounces,
    because it may have sent emails on an earlier day."""
    tested = _tests(conn)
    return {a: n for a, n in limits().items() if tested.get(a, {}).get("ok") and _password(a)}


def unread(conn: sqlite3.Connection, ready: dict[str, int]) -> str:
    """Why nothing may go out, or an empty string: an account that worked before and is not in `ready` may hold an answer."""
    for a in limits():
        if a not in ready and db.note(conn, f"inbox:{a}"):
            fix = "Press Test for it." if _password(a) else "Unlock the Mac, or save its app password again and press Test."
            return f"Sender cannot look into {a} now, and an answer may lie there. So no email goes out. {fix}"
    return ""


def _all_read(conn: sqlite3.Connection) -> dict[str, int]:
    ready = reading(conn)
    if why := unread(conn, ready):
        raise Offline(why)
    return ready


# One mailbox -----------------------------------------------------------------------------------------------------------


class Gmail:
    """One Gmail account: sends, and looks into its own folders. It never deletes, moves or marks anything."""

    def __init__(self, address: str, password: str) -> None:
        self.address, self._password = address, password
        self._imap: imaplib.IMAP4 | None = None
        self._folders: dict[str, str] = {}

    # Kept apart, so a test can put something else in their place.
    def _smtp(self) -> smtplib.SMTP:
        return smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=45, context=ssl.create_default_context())

    def _reader(self) -> imaplib.IMAP4:
        return imaplib.IMAP4_SSL("imap.gmail.com", 993, timeout=45, ssl_context=ssl.create_default_context())

    def _shut_out(self, said: str) -> str:
        return f"Gmail refused the sign in of {self.address}. Save a new app password, or take this account off the list in Set up. {said}"

    def send(self, message: EmailMessage) -> None:
        """Returns only when Gmail took the email. Until the first word about the email itself, every failure means that
        nothing left."""
        if switched_off():
            raise Offline(SWITCHED_OFF)
        try:
            smtp = self._smtp()
        except smtplib.SMTPResponseException as exc:
            raise Warned(_words(exc.smtp_code, exc.smtp_error)) from None
        except (OSError, smtplib.SMTPException):
            raise Offline from None
        try:
            try:
                smtp.login(self.address, self._password)
            except smtplib.SMTPResponseException as exc:
                raise NoSignIn(self._shut_out(_words(exc.smtp_code, exc.smtp_error))) from None
            except (OSError, smtplib.SMTPException):
                raise Offline from None
            try:
                smtp.send_message(message, from_addr=self.address, to_addrs=[str(message["To"])])
            except smtplib.SMTPRecipientsRefused as exc:
                code, said = next(iter(exc.recipients.values()))
                text = _words(code, said)
                raise (BadAddress if re.search(r"\b5\.1\.\d", text) else Warned)(text) from None
            except smtplib.SMTPResponseException as exc:
                raise Warned(_words(exc.smtp_code, exc.smtp_error)) from None
            except (OSError, smtplib.SMTPException):
                raise Lost from None
        finally:
            with contextlib.suppress(OSError, smtplib.SMTPException):
                smtp.quit()

    def _open(self) -> imaplib.IMAP4:
        if self._imap is not None:
            return self._imap
        try:
            box = self._reader()
        except (OSError, imaplib.IMAP4.error):
            raise Offline from None
        try:
            box.login(self.address, self._password)
        except imaplib.IMAP4.abort:
            raise Offline from None
        except imaplib.IMAP4.error as exc:
            raise NoSignIn(self._shut_out(_words(0, exc.args[0] if exc.args else ""))) from None
        except OSError:
            raise Offline from None
        self._imap = box
        return box

    def close(self) -> None:
        box, self._imap = self._imap, None
        if box is not None:
            with contextlib.suppress(OSError, imaplib.IMAP4.error):
                box.logout()

    def _ask(self, work: Callable[[imaplib.IMAP4], Any]) -> Any:
        """A connection that was left open for minutes can be gone, so it is opened once more."""
        for last in (False, True):
            try:
                return work(self._open())
            except (imaplib.IMAP4.abort, OSError):
                self.close()
                if last:
                    raise Offline from None
            except imaplib.IMAP4.error as exc:
                self.close()
                raise Warned(f"Gmail did not let the app look into the mailbox. {_words(0, exc.args[0] if exc.args else '')}") from None

    def _folder(self, box: imaplib.IMAP4, flag: str) -> str:
        """The name of a folder in the language of the account, found by its flag."""
        if not self._folders:
            for line in box.list()[1] or []:
                found = re.match(rb'\((?P<flags>[^)]*)\) (?:"[^"]*"|NIL) (?P<name>.+)$', line or b"")
                for f in found["flags"].decode().split() if found else []:
                    self._folders[f.lower()] = found["name"].decode()
        name = self._folders.get(flag)
        if not name:
            word = "All Mail" if flag == "\\all" else "Sent Mail"
            raise Warned(f'The folder {word} of {self.address} is hidden. In Gmail, Settings, Labels: tick "Show in IMAP".')
        return name

    def _search(self, folder: str, asked: str) -> bool:
        """`folder` is a flag. True when the search of Gmail finds something there."""

        def look(box: imaplib.IMAP4) -> bool:
            if box.select(self._folder(box, folder), readonly=True)[0] != "OK":
                raise Warned(f"A folder of {self.address} cannot be opened.")
            ok, found = box.uid("SEARCH", "X-GM-RAW", '"' + asked.replace('"', '\\"') + '"')
            if ok != "OK":
                raise Warned(f"The mailbox of {self.address} cannot be searched.")
            return bool((found[0] or b"").split())

        return self._ask(look)

    def in_sent(self, message_id: str) -> bool:
        return self._search("\\sent", f"rfc822msgid:{message_id.strip('<>')}")

    def wrote_to(self, address: str) -> bool:
        return self._search("\\sent", f"to:{address}")

    def heard_from(self, address: str) -> bool:
        return self._search("\\all", f"from:{address}")

    def news(self, since: str) -> tuple[str, list[EmailMessage]]:
        """Emails of the mail system and of Google itself that came after `since`. The first look only notes the place."""

        def look(box: imaplib.IMAP4) -> tuple[str, list[EmailMessage]]:
            if box.select("INBOX", readonly=True)[0] != "OK":
                raise Warned(f"The inbox of {self.address} cannot be opened.")
            valid = ((box.response("UIDVALIDITY")[1] or [b""])[0] or b"").decode()
            last = int((box.response("UIDNEXT")[1] or [b"1"])[0] or 1) - 1
            old_valid, _, old = since.partition(":")
            if not old or old_valid != valid:
                return f"{valid}:{last}", []
            asked = f'UID {int(old) + 1}:* OR OR FROM "mailer-daemon" FROM "postmaster" FROM "accounts.google.com"'
            ok, found = box.uid("SEARCH", None, asked)
            if ok != "OK":
                raise Warned(f"The inbox of {self.address} cannot be searched.")
            uids = sorted(int(u) for u in ((found or [b""])[0] or b"").split() if int(u) > int(old))
            if len(uids) > MOST_NEWS:
                uids = uids[:MOST_NEWS]
                last = uids[-1]
            out = []
            for uid in uids:
                got = box.uid("FETCH", str(uid), "(BODY.PEEK[])")[1]
                raw = next((p[1] for p in got or [] if isinstance(p, tuple)), b"")
                out.append(email.message_from_bytes(raw, policy=email.policy.default))
            return f"{valid}:{max(last, *uids) if uids else last}", out

        return self._ask(look)


def _words(code: int, said: Any) -> str:
    text = said.decode("utf-8", "replace") if isinstance(said, bytes) else str(said)
    text = re.sub(r"\s+", " ", re.sub(r"https?://\S+", "", text))
    return f"{code or ''} {text}".strip()[:240]


def open_box(address: str) -> Gmail:
    password = _password(address)
    if not password:
        raise NoSignIn(f"{address} has no app password.")
    return Gmail(address, password)


# One email -------------------------------------------------------------------------------------------------------------


class _Subject(str):
    """The library can add a space when it breaks a long subject into lines. So this one writes its own lines."""

    name = "Subject"

    def fold(self, *, policy: Any) -> str:
        if self.isascii() and len(self) <= 200 and "=?" not in self and "  " not in self and self == self.strip():
            return f"Subject: {self}{policy.linesep}"
        parts, part = [], b""
        for c in self:
            if len(part) + len(c.encode()) > 39:  # so every line is shorter than 76 letters
                parts.append(part)
                part = b""
            part += c.encode()
        parts.append(part)
        return "Subject: " + f"{policy.linesep} ".join(f"=?utf-8?b?{base64.b64encode(p).decode()}?=" for p in parts) + policy.linesep


def _check_bytes(m: EmailMessage, to: str, subject: str, body: str) -> None:
    """Reads the email back from the bytes that leave. A ValueError when one letter is not the one you said yes to."""
    raw = io.BytesIO()
    BytesGenerator(raw).flatten(m, linesep="\r\n")  # as smtplib writes it
    back = email.message_from_bytes(raw.getvalue(), policy=email.policy.default)
    text = body.replace("\r\n", "\n")
    text += "" if text.endswith("\n") else "\n"
    if str(back["To"]) != to or str(back["Subject"]) != subject or back.get_content().replace("\r\n", "\n") != text:
        raise ValueError("The email is not the same after it was written down.")


def build(name: str, account: str, to: str, subject: str, body: str, *, answers: str = "") -> EmailMessage:
    """The email with exactly this subject and text, or a ValueError."""
    if subject.splitlines() != [subject] or any(unicodedata.category(c) == "Cc" for c in subject):
        raise ValueError("The subject must be one line.")
    user, _, host = account.rpartition("@")
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = Address(name, user, host), to, _Subject(subject)
    m["Date"], m["Message-ID"] = formatdate(clock.epoch(), localtime=True), make_msgid(domain=host)
    if answers:
        m["In-Reply-To"] = m["References"] = answers
    # A line that starts with "From " gets a ">" in front on its way, so such a text travels in another code.
    m.set_content(body, **({"cte": "base64"} if re.search(r"^From ", body, re.M) else {}))
    _check_bytes(m, to, subject, body)  # an email that cannot be written down shows it here too, before anything is sent
    return m


def _look(box: Gmail, message_id: str, sleep: Callable[[float], None], looks: int = LOOKS, wait: float = LOOK_WAIT) -> bool:
    for n in range(looks):
        if n:
            sleep(wait)
        if box.in_sent(message_id):
            return True
    return False


def test_account(
    address: str, conn: sqlite3.Connection | None = None, *, opener: Callable[[str], Gmail] | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:  # fmt: skip
    """One small email from this account to itself, found again in its Sent folder. No other person gets anything."""
    if switched_off():
        return {"ok": False, "say": SWITCHED_OFF}
    if conn is None:
        with contextlib.closing(db.connect()) as own:
            return test_account(address, own, opener=opener, sleep=sleep)
    setup(conn)
    address = _known(address)
    box, offline = None, False
    db.step(conn, "Sender", f"Testing {address} with one small email to itself.")
    try:
        box = (opener or open_box)(address)
        place, _ = box.news("")
        box.heard_from(address)  # so a hidden All Mail folder shows up now, and not in the middle of the work
        m = build(_me().sender_name, address, address, TEST_SUBJECT, "This is a test of the Sender. You can delete it.\n")
        box.send(m)
        ok = _look(box, str(m["Message-ID"]), sleep, TEST_LOOKS, TEST_WAIT)
        say = "It works. One test email went to itself and was found in Sent." if ok else "The test email was not found in Sent."
        if ok and not db.note(conn, f"inbox:{address}"):
            db.note(conn, f"inbox:{address}", place)
    except (Warned, BadAddress) as exc:
        ok, say = False, str(exc)
    except (Offline, Lost):
        ok, say, offline = False, "There was no connection to Gmail. Try again.", True
    finally:
        if box is not None:
            box.close()
    db.step(conn, "Sender", say, "found" if ok else "stuck")
    if not (offline and _tests(conn).get(address, {}).get("ok")):  # no connection says nothing about a password that worked
        conn.execute("INSERT OR REPLACE INTO test VALUES (?,?,?,?)", (address, int(ok), say, clock.iso()))
    return {"ok": ok, "say": say}


test_account.__test__ = False  # type: ignore[attr-defined]  # its name looks like a test to pytest


# What waits, and what the day still allows -----------------------------------------------------------------------------


def approved(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Emails with a yes that did not go out. Follow-ups first."""
    return db.rows(
        conn,
        "SELECT d.*, b.name AS brand FROM drafts d JOIN brands b ON b.id=d.brand_id WHERE d.status='approved' AND d.sent_at IS NULL"
        " AND d.kind IN ('first','followup') ORDER BY d.kind<>'followup', d.send_on, d.id",
    )


def waiting(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Without the ones that were tried, or that wait for a word of yours."""
    setup(conn)
    # Gmail said no to a refused one, so it surely did not leave. It is tried again after you open email again.
    done = {tuple(r) for r in conn.execute(
        "SELECT draft_id, approved_at FROM mail WHERE state<>'refused' UNION SELECT draft_id, approved_at FROM held WHERE sticky=1"
    )}  # fmt: skip
    return [d for d in approved(conn) if (d["id"], d["approved_at"]) not in done]


def tried(conn: sqlite3.Connection) -> set[int]:
    """Drafts that went out, or that may have gone out. Nobody may send them a second time."""
    setup(conn)
    return {r[0] for r in conn.execute("SELECT draft_id FROM mail WHERE state<>'refused'")}


def _open_rows(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """What still has to be looked up in a Sent folder."""
    first = (clock.now().date() - timedelta(days=LOOK_BACK)).isoformat()
    return db.rows(conn, "SELECT * FROM mail WHERE state IN ('trying','accepted') OR state='unproven' AND day>=? ORDER BY id", first)


def is_open(me: profile.Profile) -> bool:
    now = clock.now()
    return now.weekday() in me.weekdays and me.opens <= now.hour < me.closes


def days_text(days: list[int]) -> str:
    if len(days) == 7:
        return "every day"
    if len(days) > 2 and days[-1] - days[0] == len(days) - 1:
        return f"{DAYS[days[0]]} to {DAYS[days[-1]]}"
    names = [DAYS[d] for d in days]
    return " and ".join([", ".join(names[:-1]), names[-1]]) if len(names) > 1 else "".join(names)


def _sent_today(conn: sqlite3.Connection, account: str = "") -> int:
    """Emails that left today, or may have left, from this account or from all. Also the ones that were sent by hand."""
    return db.scalar(
        conn,
        "SELECT count(*) FROM (SELECT draft_id FROM mail WHERE day=?1 AND state<>'refused' AND ?2 IN ('', account)"
        " UNION SELECT id FROM drafts WHERE status='sent' AND substr(sent_at,1,10)=?1 AND ?2 IN ('', sent_via))",
        clock.today(), account,
    )  # fmt: skip


def _rooms(conn: sqlite3.Connection) -> dict[str, float]:
    """The share of its own daily limit that each account has left. Empty when the limit over all accounts is reached."""
    if _sent_today(conn) >= _me().daily_total:
        return {}
    found = {a: 1 - _sent_today(conn, a) / n for a, n in reading(conn).items() if n > 0}
    return {a: share for a, share in found.items() if share > 0}


# The run ---------------------------------------------------------------------------------------------------------------


class Run:
    """Sends one email at a time. `step` does one thing and says how many seconds to wait, or None when all is done."""

    def __init__(
        self, conn: sqlite3.Connection, *, opener: Callable[[str], Gmail] = open_box, sleep: Callable[[float], None] = time.sleep,
        gap: Callable[[], float] = lambda: random.uniform(*GAP),
    ) -> None:  # fmt: skip
        setup(conn)
        self.conn, self._opener, self._sleep, self._gap = conn, opener, sleep, gap
        self._boxes: dict[str, Gmail] = {}
        self._idle_since: int | None = None
        self._watched = 0
        self._stop = ""  # a stop that is not written down yet
        self._back_now: list[str] = []  # addresses that came back in this turn
        self._shut: set[str] = set()  # accounts that did not let us in, so an old email is not looked up there again and again

    def box(self, address: str) -> Gmail:
        if address not in self._boxes:
            self._boxes[address] = self._opener(address)
        return self._boxes[address]

    def close(self) -> None:
        for box in self._boxes.values():
            box.close()
        self._boxes.clear()

    def step(self) -> float | None:
        """Another program can hold the database for some seconds. That is no reason to end the day, so it is tried again."""
        if switched_off():
            return None
        try:
            if self._stop:  # nothing goes out before this stop is written down
                return self._halt(self._stop)
            return self._turn()
        except sqlite3.OperationalError as exc:
            if not re.search("locked|busy", str(exc)):
                raise
            log.warning("The database was busy: %s", exc)
            with contextlib.suppress(sqlite3.Error):
                db.note(self.conn, "problem", "The database was busy. It tries again in a minute.")
            return QUIET_WAIT

    def _halt(self, reason: str) -> None:
        self._stop = reason
        approval.pause(self.conn, reason)
        self._stop = ""

    def _turn(self) -> float | None:
        if approval.paused(self.conn):
            try:
                self._settle()  # this only reads. What was on its way when the stop came is still looked up
            except (Warned, Offline) as exc:
                log.warning("Not looked up while email is stopped: %s", exc)
            return None
        self._back_now = []
        try:
            wait = self._step()
            db.note(self.conn, "problem", "")
            return wait
        except Warned as exc:
            log.warning("Email is stopped: %s", exc)
            also = f" Also, {_back_words(self._back_now)}" if self._back_now else ""  # the stop for them is there already, and keeps its address
            return self._halt(f"The Sender stopped by itself. {exc}"[: 300 - len(also)] + also)
        except (Offline, Unready) as exc:
            self.close()
            say = str(exc) or "There is no connection to Gmail. It tries again every few minutes."
            db.note(self.conn, "problem", say)
            _tell(self.conn, say, "stuck")
            return OFFLINE_WAIT

    def _step(self) -> float | None:
        self._settle()
        self._watch()
        if approval.paused(self.conn):  # an email came back just now
            return None
        todo, me = waiting(self.conn), _me()
        if not todo:
            self._idle_since = self._idle_since or clock.epoch()
            if clock.epoch() - self._idle_since < WATCH_AFTER:
                return QUIET_WAIT
            db.note(self.conn, "sending_on", "")  # all is out, so an old press never sends a later yes after a restart
            return None
        self._idle_since = None
        if not is_open(me):
            _tell(self.conn, f"Waiting. Emails go out from {me.opens}:00 to {me.closes}:00, {days_text(me.weekdays)}.")
            return QUIET_WAIT
        if (left := self._left()) > 0:
            _tell(self.conn, f"Waiting. The next email goes at {clock.iso(clock.epoch() + left)[11:16]} or later.")
            return min(left, QUIET_WAIT)
        self._sync()
        _all_read(self.conn)
        for d in waiting(self.conn):  # again, because the list may have stopped some
            if self._one(d):
                return 1
        return QUIET_WAIT

    def _left(self) -> int:
        """Seconds before the next email may go. It is remembered, so a stop and a new start never send two in a row."""
        return int(db.note(self.conn, "next") or 0) - clock.epoch()

    def _sync(self) -> None:
        try:
            exclusions.sync(self.conn)
        except (ValueError, OSError) as exc:
            raise Offline(f"{exc} Until then no email goes out.") from None

    def _one(self, d: sqlite3.Row) -> bool:
        """True when an email was tried. False when this one has to wait or is held."""
        to = d["to_email"]
        if d["send_on"][:10] > clock.today() or not (rooms := _rooms(self.conn)):
            return False  # its day has not come, or the limit of today is reached
        if d["kind"] == "followup" and self._had_one_today(to):
            return False  # two late follow-ups never reach a person on one day
        if why := approval.good(self.conn, d["id"]):
            _hold(self.conn, d, why, sticky=False)
            return False
        if self._went_before(d):
            return self._give_up(d, "An email to this person went out before, or may have gone out. It is not sent a second time. Look into Sent.")
        if _takes_no_mail(self.conn, to):
            return self._give_up(d, "The website of this address takes no email. Look at the address.")
        account = answers = ""
        if d["kind"] == "followup":
            first = db.one(
                self.conn, "SELECT account, message_id, recipient FROM mail WHERE draft_id=? AND state='proven' ORDER BY id DESC LIMIT 1", d["parent_id"]
            )
            if not first:
                return self._give_up(d, "The first email is not proven in Sent, so this follow-up cannot join its thread. It is not sent. Look into Sent first.")
            if exclusions.mailbox(first["recipient"]) != exclusions.mailbox(to):
                return self._give_up(d, "The first email went to another address, so this one cannot join its thread.")
            account, answers = first["account"], first["message_id"]
            if not limits().get(account):
                _hold(self.conn, d, f"The first email went out from {account}. This account is off now, so this follow-up waits.", sticky=False)
                return False
            if account not in rooms:
                return False
        boxes = [self.box(a) for a in _all_read(self.conn)]
        if any(box.heard_from(to) for box in boxes):
            return self._give_up(d, "This person wrote to you before. Read that email first, then answer by hand.")
        if not account:
            if any(box.wrote_to(to) for box in boxes):
                return self._give_up(d, "An email to this person is in your Sent folder already. It is not sent a second time.")
            account = min(sorted(rooms), key=lambda a: (-rooms[a], a == db.note(self.conn, "last")))  # the one with the most room left
        return self._send(d, account, answers)

    def _give_up(self, d: sqlite3.Row, say: str) -> bool:
        _hold(self.conn, d, say, sticky=True)
        return False

    def _had_one_today(self, to: str) -> bool:
        rows = db.rows(self.conn, "SELECT recipient FROM mail WHERE day=? AND state<>'refused'", clock.today())
        return exclusions.mailbox(to) in {exclusions.mailbox(r[0]) for r in rows}

    def _went_before(self, d: sqlite3.Row) -> bool:
        """A new yes to the same draft, or a new first email to the same person, must not reach anybody twice."""
        if d["id"] in tried(self.conn):
            return True
        if d["kind"] != "first":
            return False
        rows = db.rows(self.conn, "SELECT recipient FROM mail WHERE state<>'refused' UNION SELECT to_email FROM drafts WHERE status='sent'")
        return exclusions.mailbox(d["to_email"]) in {exclusions.mailbox(r[0]) for r in rows}

    def _send(self, d: sqlite3.Row, account: str, answers: str) -> bool:
        """True when the email was tried."""
        box, me, to = self.box(account), _me(), d["to_email"]
        try:
            message = build(me.sender_name, account, to, d["subject"], d["body"], answers=answers)
        except (ValueError, IndexError):
            return self._give_up(d, "This text cannot be made into an email. Look at its subject and address.")
        # The searches before this can take minutes, and the Mac may have slept. So everything counts again now.
        self._sync()
        if not is_open(me) or account not in _rooms(self.conn):
            return False
        with _whole(self.conn):  # before the email leaves, so no crash can send it twice
            if approval.paused(self.conn) or approval.good(self.conn, d["id"]):
                return False
            # You may have taken back your yes a second ago. Only the text with your yes on it goes on.
            if not db.one(
                self.conn, "SELECT 1 FROM drafts WHERE id=? AND status='approved' AND sent_at IS NULL AND approved_at=? AND approved_mark=?",
                d["id"], d["approved_at"], approval.mark(d),
            ):  # fmt: skip
                return False
            self.conn.execute("DELETE FROM mail WHERE draft_id=? AND approved_at=? AND state='refused'", (d["id"], d["approved_at"]))
            self.conn.execute("DELETE FROM held WHERE draft_id=?", (d["id"],))
            mail_id = self.conn.execute(
                "INSERT INTO mail(draft_id, approved_at, brand, recipient, account, message_id, subject, state, day, at)"
                " VALUES (?,?,?,?,?,?,?,'trying',?,?)",
                (d["id"], d["approved_at"], d["brand"], to, account, str(message["Message-ID"]), d["subject"], clock.today(), clock.iso()),
            ).lastrowid
            db.note(self.conn, "next", str(clock.epoch() + int(self._gap())))
            db.note(self.conn, "last", account)
        _tell(self.conn, f"Sending the email from {account}.", brand=d["brand"])
        try:
            box.send(message)
        except BadAddress as exc:
            self._bounced(mail_id, str(exc))
            return True
        except Warned as exc:
            _mark(self.conn, mail_id, "refused", str(exc))
            raise
        except Offline:  # nothing left the Mac, so it may be tried again
            self.conn.execute("DELETE FROM mail WHERE id=?", (mail_id,))
            raise
        except Lost:
            _tell(self.conn, "The connection broke. Looking into Sent, if the email left.", "stuck", d["brand"])
            return True  # the next step looks into the Sent folder
        _mark(self.conn, mail_id, "accepted")
        self._prove(mail_id, accepted=True)
        return True

    def _row(self, mail_id: int) -> sqlite3.Row:
        return self.conn.execute("SELECT * FROM mail WHERE id=?", (mail_id,)).fetchone()

    def _is_sent(self, r: sqlite3.Row) -> None:
        self.conn.execute(
            "UPDATE drafts SET status='sent', sent_at=?, sent_via=? WHERE id=? AND status='approved'", (r["at"], r["account"], r["draft_id"])
        )

    def _prove(self, mail_id: int, *, accepted: bool) -> None:
        r = self._row(mail_id)
        if accepted:
            self._is_sent(r)
        try:
            found = _look(self.box(r["account"]), r["message_id"], self._sleep)
        except Warned as exc:
            gone = r["account"] not in limits()
            if not gone and (not isinstance(exc, NoSignIn) or not _password(r["account"])):
                raise  # it can still be put right on this Mac, so the email is looked up then
            say = f"Nobody can look into Sent of {r['account']} now, so it is not known if this email left. It is not sent again."
            _mark(self.conn, mail_id, "unproven", say)
            self._shut.add(r["account"])
            raise Warned(f"{say} {exc}") from None
        if found:
            self._is_sent(r)
            _mark(self.conn, mail_id, "proven", "Found in Sent.")
            _tell(self.conn, "Sent. The email was found in the Sent folder.", "found", r["brand"])
            return
        say = (
            "Gmail took this email, but it is not in Sent." if accepted
            else "The connection broke and the email is not in Sent. It is not sent again by itself. Look into Sent."
        )  # fmt: skip
        _mark(self.conn, mail_id, "unproven", say)
        raise Warned(f"One email could not be proven. {say}")

    def _settle(self) -> None:
        """Rows that a crash or a broken connection left open. They are looked up and never sent again."""
        for r in _open_rows(self.conn):
            if r["state"] != "unproven":
                self._prove(r["id"], accepted=r["state"] == "accepted")
            elif clock.epoch() - self._watched >= WATCH_EVERY and r["account"] not in self._shut and self._found_later(r):
                self._is_sent(r)  # Gmail can be slow to show it, so it gets its proof later
                _mark(self.conn, r["id"], "proven", "Found in Sent later.")

    def _found_later(self, r: sqlite3.Row) -> bool:
        """The stop for this email was made before. An account that lets nobody in must not stop the others again and again."""
        try:
            return self.box(r["account"]).in_sent(r["message_id"])
        except Warned as exc:
            if not isinstance(exc, NoSignIn) and r["account"] in limits():
                raise
            self._shut.add(r["account"])
            return False

    def _watch(self) -> None:
        """Bounces and warnings in the inboxes, looked for before each email and a few minutes after the last one."""
        if clock.epoch() - self._watched < WATCH_EVERY:
            return
        for account in reading(self.conn):
            key, warned = f"inbox:{account}", ""
            place, news = self.box(account).news(db.note(self.conn, key))
            for m in news:
                warned = self._read(account, m) or warned
            db.note(self.conn, key, place)
            if warned:  # at once, so trouble with the next account cannot lose it
                raise Warned(warned)
        self._watched = clock.epoch()

    def _read(self, account: str, m: EmailMessage) -> str:
        """Notes a bounce, which stops all email. Returns the words of a warning, or an empty string."""
        if "accounts.google.com" in str(m["From"] or "").lower():
            return f'Google wrote to {account}: "{str(m["Subject"] or "")[:120]}".'
        text = "\n".join(_texts(m))
        said = re.search(r"^Diagnostic-Code:\s*(.+(?:\n[ \t]+.+)*)", text, re.I | re.M)
        why = _words(0, said[1]) if said else "The mail server of the brand gave it back."
        status = re.search(r"^Status:\s*(\S+)", text, re.I | re.M)
        failed = {a.lower() for a in profile.addresses(str(m["X-Failed-Recipients"] or ""))}
        failed |= {a.lower() for a in re.findall(r"^(?:Final|Original)-Recipient:[^;\n]*;\s*<?([^\s>]+)", text, re.I | re.M)}
        # A postmaster can be a person too, so only the mail of a server counts: its name, its subject, or its report.
        returned = "mailer-daemon" in str(m["From"] or "").lower() or bool(_RETURNED.search(str(m["Subject"] or "")))
        if loose := returned and not failed:  # no report for programs. Then the address stands only in the words
            text += "\n" + "\n".join(_texts(m, "text/html"))
            failed = {a.lower() for a in profile.addresses(text)}
        own = text[:3000].partition("copy of the message")[0] if loose else text[:3000]  # without a report our email can stand below
        report = returned or failed or any(p.get_content_type() == "message/delivery-status" for p in m.walk())
        warned = report and _WARNING.search(f"{m['Subject'] or ''} {why} {status[1] if status else ''}\n{own}")
        if not re.search(r"^Action:\s*delayed", text, re.I | re.M) and not (loose and _LATE.search(own)):  # it is still tried
            known = [r for r in db.rows(self.conn, "SELECT * FROM mail WHERE account=? AND state<>'refused' ORDER BY id", account) if r["recipient"].lower() in failed]
            if (failed or returned) and not known and not warned:
                return (f"An email from {account} came back, and the app does not know which one. Look into the inbox of {account} first. "
                        "Then press Open email again.")  # fmt: skip
            last = known[-1] if known else None  # an older email to this address did arrive
            if last and last["state"] != "bounced":  # a second report about the same email stops nothing again
                if warned:  # the fault is ours and not that of the address, so the address stays
                    self._back(last["id"], why)
                else:
                    self._bounced(last["id"], why)
        return f"An email of {account} was refused: {why if said else str(m['Subject'] or '')[:120]}" if warned else ""

    def _back(self, mail_id: int, why: str) -> None:
        self.conn.execute("UPDATE mail SET state='bounced', say=?, back_day=? WHERE id=?", (why, clock.today(), mail_id))

    def _bounced(self, mail_id: int, why: str) -> None:
        """The address does not work, so the app gives up this address. The brand said nothing, so it keeps its place, and you can write a message or save
        another address. One is enough to stop all email. The stop is written down in the same moment, so a crash cannot lose it, and the same bounce never
        stops it a second time."""
        r = self._row(mail_id)
        self._back_now.append(r["recipient"])
        with _whole(self.conn):
            self._back(mail_id, why)
            mailcheck.give_up(self.conn, r["recipient"], why)
            brand = db.scalar(self.conn, "SELECT brand_id FROM drafts WHERE id=?", r["draft_id"])
            now = db.one(self.conn, "SELECT contact_email FROM brands WHERE id=?", brand)
            if exclusions.mailbox(now["contact_email"]) == exclusions.mailbox(r["recipient"]):
                self.conn.execute("UPDATE brands SET contact_email='', contact_source='', contact_found_at='' WHERE id=?", (brand,))
            self.conn.execute(
                "UPDATE brands SET scout_say=? WHERE id=?", (f"The email to {r['recipient']} came back. Save another address, or write a message. {why}"[:300], brand)
            )
            for d in db.rows(self.conn, "SELECT id, to_email FROM drafts WHERE brand_id=? AND status IN ('ready','approved','parked')", brand):
                if exclusions.mailbox(d["to_email"]) == exclusions.mailbox(r["recipient"]):
                    self.conn.execute("UPDATE drafts SET status='blocked', approved_mark=NULL, why='An email to this address came back.' WHERE id=?", (d["id"],))
            approval.pause(self.conn, _came_back(self._back_now))
        self._never_again(r["recipient"])
        _tell(self.conn, "The email came back. This address does not work.", "stuck", r["brand"])

    def _never_again(self, to: str) -> None:
        """Only this address goes on the do-not-contact list, because the company did not say no. The stop from before this moment stays in any case."""
        try:
            if exclusions.mailbox(to) not in {exclusions.mailbox(x["email"]) for x in exclusions.read() if x["email"]}:
                exclusions.add(email=to, reason=f"An email came back, {clock.today()}")
        except (ValueError, OSError):  # the page says that the list cannot be used, and the brand is stopped already
            log.exception("The address could not go on the do-not-contact list")


def _named(who: list[str]) -> str:
    more = f" and {len(who) - MOST_NAMED} more" if len(who) > MOST_NAMED else ""
    return ", ".join(a if len(a) < 60 else f"{a[:56]}..." for a in who[:MOST_NAMED]) + more


def _back_words(who: list[str]) -> str:
    """The same as `_came_back`, short, behind the words of a warning."""
    if len(who) == 1:
        return f"the email to {_named(who)} came back, so this address is not used again."
    return f"{len(who)} emails came back: {_named(who)}. These addresses are not used again."


def _came_back(who: list[str]) -> str:
    """Why all email is stopped, in plain words: which address, what happens to the brand, and what you do now."""
    named = _named(who)
    if len(who) == 1:
        return (f"The email to {named} came back. This address does not work, so the app does not use it again. "
                "Look at the address first. Then press Open email again.")  # fmt: skip
    return (f"{len(who)} emails came back: {named}. These addresses do not work, so the app does not use them again. "
            "Look at the addresses first. Then press Open email again.")  # fmt: skip


def _bounced_today(conn: sqlite3.Connection) -> int:
    return db.scalar(conn, "SELECT count(*) FROM mail WHERE state='bounced' AND back_day=?", clock.today())


def _texts(m: EmailMessage, words: str = "text/plain") -> list[str]:
    """The readable parts of a report, without the copy of our own email inside it. `words` is text/plain, or text/html for its words."""
    out = []
    parts = [m]
    while parts:
        p = parts.pop(0)
        kind = p.get_content_type()
        if kind == "message/delivery-status" and words == "text/plain":
            out += [block.as_string() for block in p.get_payload()]
        elif kind in ("message/rfc822", "message/delivery-status"):
            continue
        elif p.is_multipart():
            parts = [*p.iter_parts(), *parts]
        elif kind == words:
            with contextlib.suppress(LookupError, ValueError):
                said = str(p.get_content())
                out.append(said if words == "text/plain" else html.unescape(re.sub(r"<style\b[^<]*</style>|<[/!a-z][^<>@]*>", " ", said, flags=re.I)))
    return out


# The program of its own ------------------------------------------------------------------------------------------------


@contextmanager
def _only_one(tries: int = 1) -> Iterator[bool]:
    """True for the one program that may send. The system lets go of the lock when that program ends, however it ends. A page
    that asks holds it for a moment, so the program itself tries more than once."""
    file = paths.home() / "sender.lock"
    file.parent.mkdir(parents=True, exist_ok=True)
    with file.open("a") as fh:
        mine = False
        for n in range(tries):
            if n:
                time.sleep(0.25)
            with contextlib.suppress(OSError):
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                mine = True
                break
        yield mine


def running() -> bool:
    with _asking, _only_one() as free:  # two pages that ask at once must not take each other for the Sender
        return not free


def dead(conn: sqlite3.Connection, brand_id: int) -> list[str]:
    """The addresses of this brand from which an email came back."""
    setup(conn)
    return [r[0] for r in db.rows(conn, "SELECT DISTINCT m.recipient FROM mail m JOIN drafts d ON d.id=m.draft_id WHERE d.brand_id=? AND m.state='bounced'", brand_id)]


def _history(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """The last days on which something went out, or may have gone out."""
    return [dict(r) for r in db.rows(
        conn, "SELECT day, sum(state='proven') AS proven, sum(state IN ('unproven','accepted','trying')) AS unproven, sum(state='bounced') AS bounced"
              " FROM mail WHERE state<>'refused' GROUP BY day ORDER BY day DESC LIMIT ?", HISTORY)]  # fmt: skip


def missing(conn: sqlite3.Connection) -> str:
    """Why it cannot start, or an empty string."""
    setup(conn)
    if switched_off():
        return SWITCHED_OFF
    if why := approval.paused(conn):
        return f"Email is stopped: {why}"
    try:
        if gaps := _me().missing():
            return f"Set up is not finished: {', '.join(gaps)}."
        if not limits():
            return "There is no Gmail account yet. Add one on the Set up page."
        ready = reading(conn)
        if why := unread(conn, ready):
            return why
    except Unready as exc:
        return str(exc)
    if not ready:
        return "No Gmail account is ready. Save an app password and press Test."
    if not any(ready.values()):
        return "Every Gmail account that works is off. Give one a daily limit above 0 on the Set up page."
    return ""


def start(conn: sqlite3.Connection, *, runner: Any = subprocess.Popen) -> bool:
    """Starts the sending program. It goes on when the page is closed, and ends by itself when all is sent."""
    if why := missing(conn):
        raise ValueError(why)
    if running() or not (waiting(conn) or _open_rows(conn)):
        return False
    paths.logs().mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "BRAIN_HOME": str(paths.home().absolute()), "PYTHONPATH": str(paths.ROOT / "src")}
    with (paths.logs() / "sender.log").open("ab") as out:
        runner(
            [sys.executable, "-m", "brain.sender"], cwd=paths.ROOT, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=out,
            start_new_session=True,
        )  # fmt: skip
    return True


def go_on(conn: sqlite3.Connection) -> None:
    """When the app opens: emails that already have their yes go on after the Mac was switched off. All checks and limits are asked again."""
    with contextlib.suppress(ValueError):
        start(conn)


def overview(conn: sqlite3.Connection) -> dict[str, Any]:
    """Everything the page shows. The counts are those of today, and "proven" was seen in a Sent folder."""
    setup(conn)
    problem, on, todo = missing(conn), running(), waiting(conn)
    try:
        me = _me()
    except Unready:
        me = profile.Profile()  # `problem` says what is wrong
    tests, following = _tests(conn), int(db.note(conn, "next") or 0)
    by = {r[0]: r[1] for r in conn.execute("SELECT state, count(*) FROM mail WHERE day=? GROUP BY state", (clock.today(),))}
    live = {(d["id"], d["approved_at"]) for d in approved(conn)}
    held = [r for r in db.rows(conn, "SELECT *, '' AS account, 'held' AS state FROM held") if (r["draft_id"], r["approved_at"]) in live]
    back = {(r["draft_id"], r["approved_at"]) for r in held}
    recent = [
        {"draft_id": r["draft_id"], "brand": r["brand"], "to": r["recipient"], "account": r["account"], "at": r["at"],
         "state": r["state"], "say": r["say"]}
        for r in [*db.rows(conn, "SELECT * FROM mail ORDER BY id DESC LIMIT 100"), *held]
    ]  # fmt: skip
    return {
        "accounts": [
            {"address": a.address, "limit": a.daily_limit, "saved": bool(_password(a.address)), "test": tests.get(a.address),
             "sent": _sent_today(conn, a.address)}
            for a in me.accounts
        ],
        "running": on, "next_at": clock.iso(following) if on and following > clock.epoch() else "",
        "stopped": approval.paused(conn), "cap": me.daily_total, "today": _sent_today(conn), "window": f"{me.opens}:00 to {me.closes}:00",
        "days": days_text(me.weekdays), "waiting": len(todo), "ready": sum((d["id"], d["approved_at"]) not in back for d in todo),
        "counts": {"proven": by.get("proven", 0), "unproven": sum(by.get(k, 0) for k in ("unproven", "accepted", "trying")),
                   "bounced": _bounced_today(conn), "held": len(held)},
        "history": _history(conn),
        "recent": sorted(recent, key=lambda r: r["at"], reverse=True), "problem": problem or (db.note(conn, "problem") if on else ""),
    }  # fmt: skip


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if switched_off():
        log.warning(SWITCHED_OFF)
        return 0
    with _only_one(tries=20) as mine:
        if not mine:
            return 0
        conn = db.connect()
        awake: subprocess.Popen[bytes] | None = None
        run = Run(conn)
        _tell(conn, f"The Sender has started at {clock.iso()[11:16]}.")
        try:
            while (wait := run.step()) is not None:
                try:
                    stay = is_open(_me())
                except Unready:
                    stay = False
                if stay and awake is None:  # the Mac does not doze off between two emails. A closed lid still stops it
                    awake = subprocess.Popen(["/usr/bin/caffeinate", "-i", "-w", str(os.getpid())])
                elif not stay and awake is not None:
                    awake.terminate()
                    awake.wait()
                    awake = None
                time.sleep(wait)
        except Exception as exc:
            log.exception("The Sender ended with an error")
            approval.pause(conn, f"The Sender ended with an error ({type(exc).__name__}). See logs/sender.log in your data folder.")
            return 1
        finally:
            run.close()
            conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
