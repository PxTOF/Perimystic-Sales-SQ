"""The daily round: the work that the app does each day by itself, when you switched that on in Settings.

It writes the follow-ups that are due, drafts answers to replies, looks for clients and writes first emails, and lets the Auditor read what nobody
read yet. All of it waits for you as a draft. The round never gives a yes, never decides who fits and never sends.

Without the switch only two things happen each day while the app is open: the follow-ups are written, by code and without an AI, and a backup is made.
`python -m brain.daily` does one round while the app is closed. Only the helper in login.py starts it, after a second switch of yours."""

from __future__ import annotations

import contextlib
import fcntl
import json
import logging
import sqlite3
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from . import (
    agent,
    approval,
    auditor,
    backup,
    call,
    clock,
    db,
    exclusions,
    finder,
    lanes,
    login,
    paths,
    profile,
    sender,
    share,
    writer,
)

log = logging.getLogger("brain.daily")
HOUR = 7  # the time of the round, until you pick another one
QUESTIONS = 80  # to an AI in one day, by itself. The free limits also have to last for what you ask
ROUNDS = 3  # each one of them takes at most ten companies
TRIES, AGAIN = 3, 1800  # a round that could not work is tried again after half an hour, at most so many times a day
AFTER = 1800  # seconds between two looks for texts that no AI read
MOST_READ, MOST_ANSWERS = 5, 5  # texts in one go
REWRITES = 2  # tries for one simple text in one day
FIRST, EVERY = 20.0, 60.0  # seconds. The app opens first
Tell = Callable[[str, str], None]
_LOCK = threading.Lock()
_works, _halt = threading.Event(), threading.Event()  # does this app make a round now, and did you press stop


class Halted(Exception):
    """You pressed stop. What is done stays, and the next round is tomorrow."""


# Your switch -----------------------------------------------------------------------------------------------------------


def on(conn: sqlite3.Connection) -> bool:
    return db.note(conn, "daily_on") == "yes"


def hour(conn: sqlite3.Connection) -> int:
    said = db.note(conn, "daily_hour")
    return int(said) if said.isdigit() and int(said) < 24 else HOUR


def with_claude(conn: sqlite3.Connection) -> bool:
    """May the round ask Claude? It uses your Claude plan, so this has a tick of its own."""
    return db.note(conn, "daily_claude") == "yes"


def switch(conn: sqlite3.Connection, yes: bool, at: str = "", claude: bool = False) -> None:
    """Only your button in Settings comes here. No command of an AI agent does."""
    if yes and not (at.strip().isdigit() and int(at) < 24):
        raise ValueError("Pick an hour from 0 to 23.")
    db.note(conn, "daily_on", "yes" if yes else "no")
    if yes:
        db.note(conn, "daily_hour", str(int(at)))
        db.note(conn, "daily_claude", "yes" if claude else "no")


def _tried(conn: sqlite3.Connection) -> dict[str, Any]:
    """What was tried today: {"day", "n", "at", "asked", "again"}"""
    with contextlib.suppress(ValueError, AttributeError):
        found = json.loads(db.note(conn, "daily_tries") or "{}")
        if found.get("day") == clock.today():
            return {"n": 0, "at": 0, "asked": 0, "again": {}} | found
    return {"day": clock.today(), "n": 0, "at": 0, "asked": 0, "again": {}}


def _remember(conn: sqlite3.Connection, **new: Any) -> None:
    db.note(conn, "daily_tries", json.dumps(_tried(conn) | new))


def due(conn: sqlite3.Connection) -> bool:
    """Is it time for the round? A Mac that was off or asleep at that hour makes it later on the same day. While you did not read the answers that
    an AI agent wrote for you, it waits, because nothing is written from them. Home asks you to read them."""
    if not on(conn) or approval.to_read(conn) or db.note(conn, "daily_day") == clock.today() or clock.now().hour < hour(conn):
        return False
    was = _tried(conn)
    return was["n"] < TRIES and not (was["at"] and 0 <= clock.epoch() - was["at"] < AGAIN)


def next_round(conn: sqlite3.Connection) -> str:
    """Like: today at 07:00. Empty while the switch is off."""
    if not on(conn):
        return ""
    if due(conn):
        return "in a moment"
    if approval.to_read(conn):
        return "after you read the answers of an AI agent"
    done = db.note(conn, "daily_day") == clock.today() or clock.now().hour >= hour(conn) and _tried(conn)["n"] >= TRIES
    if not done and clock.now().hour >= hour(conn):
        return f"today at about {clock.iso(_tried(conn)['at'] + AGAIN)[11:16]}"
    return f"{'tomorrow' if done else 'today'} at {hour(conn):02d}:00"


def view(conn: sqlite3.Connection) -> dict[str, Any]:
    return {"on": on(conn), "asked": bool(db.note(conn, "daily_on")), "hour": hour(conn), "claude": with_claude(conn), "next": next_round(conn), "helper": login.view(conn)}


# The parts of the round ------------------------------------------------------------------------------------------------


def _many(n: int, one: str, more: str = "") -> str:
    return f"{n} {one if n == 1 else more or f'{one}s'}"


def followups(conn: sqlite3.Connection) -> int:
    """Writes the follow-ups that are due, one time a day. Code does it, without an AI. Home, the app and the helper all come here."""
    with _LOCK:
        if db.note(conn, "followups_day") == clock.today():
            return 0
        try:
            made = writer.write_followups(conn)
        except ValueError as exc:
            if db.note(conn, "followups_bad") != (now := f"{clock.today()} {exc}"):  # said one time a day, not each minute
                db.note(conn, "followups_bad", now)
                db.step(conn, "Writer", str(exc), "stuck")
            return 0
        db.note(conn, "followups_day", clock.today())
        return made


def unread_followups(conn: sqlite3.Connection) -> list[int]:
    return [r["id"] for r in db.rows(conn, "SELECT id FROM drafts WHERE kind='followup' AND status='ready' AND coalesce(audit_json,'')='' ORDER BY id")]


def read_followups(conn: sqlite3.Connection) -> str:
    n = 0
    for i in unread_followups(conn):
        with contextlib.suppress(ValueError):  # you changed this one in the meantime, so it has its own audit
            auditor.audit(conn, i)
            n += 1
    return f"The Auditor read {_many(n, 'follow-up')}. Open Messages to see what it found."


def _no_ai_read(conn: sqlite3.Connection) -> list[int]:
    """Emails that wait for you and that no AI read, because none was ready."""
    out, early = [], clock.iso(clock.epoch() - AFTER)
    for d in db.rows(conn, "SELECT id, audit_json FROM drafts WHERE status='ready' AND kind IN ('first','followup') ORDER BY id"):
        try:
            was = json.loads(d["audit_json"] or "{}")
        except ValueError:
            was = {}
        if not was.get("ai") and not (was.get("at") and clock.before(early, was["at"])):
            out.append(d["id"])
    return out


def _simple(conn: sqlite3.Connection) -> list[int]:
    """First emails that code wrote, because no AI was ready. Not the ones that you changed."""
    was = _tried(conn)["again"]
    return [d["id"] for d in db.rows(conn, "SELECT id FROM drafts WHERE status='ready' AND kind='first' AND made_by=? ORDER BY id", writer.SIMPLE)
            if was.get(str(d["id"]), 0) < REWRITES]  # fmt: skip


def finish(conn: sqlite3.Connection, tell: Tell, *, http: Any = None) -> str:
    """What stayed simple or unread because no AI was ready is done now. Only an AI that may help here counts."""
    if not (_no_ai_read(conn) or _simple(conn)) or not lanes.ready():
        return ""
    wrote = read = 0
    for i in _simple(conn)[:MOST_READ]:
        name = db.scalar(conn, "SELECT b.name FROM drafts d JOIN brands b ON b.id=d.brand_id WHERE d.id=?", i)
        tell(f"Writing the first email to {name} again", "Writer")
        again = _tried(conn)["again"]
        _remember(conn, again=again | {str(i): again.get(str(i), 0) + 1})
        with contextlib.suppress(ValueError):
            wrote += writer.write_again(conn, i, http=http)
    for i in _no_ai_read(conn)[:MOST_READ]:
        tell("The Auditor reads the texts that wait", "Auditor")
        with contextlib.suppress(ValueError):  # you changed it in the meantime
            read += bool(auditor.audit(conn, i, http=http)["ai"])
    said = [f"An AI wrote {_many(wrote, 'simple email')} new."] if wrote else []
    return " ".join([*said, *([f"The Auditor read {_many(read, 'email')}."] if read else [])])


def answers(conn: sqlite3.Connection, tell: Tell, *, http: Any = None) -> str:
    """Drafts for the replies that wait. You pick one, change it and send it yourself."""
    n = 0
    for r in agent.open_replies(conn)[0][:MOST_ANSWERS]:
        tell(f"Drafting an answer to {r['brand']}", "Writer")
        with contextlib.suppress(writer.NoDraft):
            n += bool(writer.draft_options(conn, r["id"], http=http))
    return f"Drafted answers to {_many(n, 'reply', 'replies')}. Read them, and send them yourself." if n else ""


def clients(conn: sqlite3.Connection, tell: Tell, **more: Any) -> str:
    """The same work as the button Start finding clients, in some rounds, as long as it gets less."""
    said, before = "", None
    for _ in range(ROUNDS):
        left = finder.left(conn, profile.load())
        now = left["read"] + left["write"]
        if before is not None and not 0 < now < before:
            break
        said, before = finder.daily(conn, tell, **more), now
    return said


# One round -------------------------------------------------------------------------------------------------------------


@contextmanager
def _only_one() -> Iterator[bool]:
    """True for the one program that makes the round, because the helper is another program than the app. The system lets go of the lock when it ends."""
    file = paths.home() / "daily.lock"
    file.parent.mkdir(parents=True, exist_ok=True)
    with file.open("a") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        yield True


def taken() -> bool:
    """Does the helper make a round right now?"""
    with _only_one() as free:
        return not free


def works() -> bool:
    return _works.is_set()


def halt() -> None:
    """Your button. The round ends before the next brand or text."""
    _halt.set()


def _set_up() -> bool:
    try:
        return not profile.load().missing()
    except ValueError:  # each page says that the settings cannot be read
        return False


def _with_ai(conn: sqlite3.Connection) -> contextlib.AbstractContextManager[dict[str, Any]]:
    return lanes.by_itself(QUESTIONS - _tried(conn)["asked"], claude=with_claude(conn))


def run(conn: sqlite3.Connection, tell: Tell = lambda label, who: None, *, http: Any = None, **more: Any) -> str:
    """One round. A part that does not work never stops the others. When nothing worked, a ValueError says why, and it is tried again later."""
    with _only_one() as mine:
        if not mine:
            return "The daily round runs already."
        if not on(conn) or not _set_up() or approval.to_read(conn):
            return ""
        was = _tried(conn)
        _remember(conn, n=was["n"] + 1, at=clock.epoch())
        said, bad = [], []
        _halt.clear()

        def say(label: str, who: str) -> None:
            if _halt.is_set():
                raise Halted
            tell(label, who)

        def part(who: str, work: Callable[[], str]) -> None:
            try:
                if words := work():
                    said.append(words)
            except Halted:
                raise
            except ValueError as exc:
                bad.append(str(exc))
                db.step(conn, who, str(exc), "stuck")
            except Exception as exc:
                log.exception("A part of the daily round failed")
                share.failed(who, exc)
                bad.append("Something broke. See app.log in the logs folder.")
                db.step(conn, who, bad[-1], "stuck")

        try:
            exclusions.sync(conn)
        except ValueError as exc:  # nobody knows who must not be written to
            db.step(conn, "Scout", str(exc), "stuck")
            raise
        with _with_ai(conn) as asks:
            start = asks["left"]
            _works.set()
            try:
                say("Writing the follow-ups", "Writer")
                if n := followups(conn):
                    said.append(f"{_many(n, 'follow-up')} {'waits' if n == 1 else 'wait'} for you.")
                part("Writer", lambda: answers(conn, say, http=http))
                part("Scout", lambda: clients(conn, say, http=http, **more))
                part("Auditor", lambda: finish(conn, say, http=http))
            except Halted:
                bad.clear()
                said.append("You stopped it before the end.")
            finally:
                _works.clear()
            _remember(conn, asked=_tried(conn)["asked"] + start - asks["left"])
        if bad and not said:
            raise ValueError(f"The daily round could not work. {bad[0]}")
        db.note(conn, "daily_day", clock.today())
        return " ".join(["The daily round is done.", *said])


def later(conn: sqlite3.Connection, tell: Tell = lambda label, who: None, *, http: Any = None) -> str:
    """After the round: an AI that was busy may be ready again."""
    with _only_one() as mine:
        if not mine or not on(conn) or approval.to_read(conn):
            return ""
        with _with_ai(conn) as asks:
            start = asks["left"]
            said = finish(conn, tell, http=http)
            _remember(conn, asked=_tried(conn)["asked"] + start - asks["left"])
        return said


# While the app is open -------------------------------------------------------------------------------------------------


class Daily:
    """Looks each minute if something is due. Slow work goes through the same list as your buttons, so only one thing runs at a time."""

    def __init__(self, jobs: Any, busy: Callable[[], bool] = lambda: False) -> None:
        self._jobs, self._busy = jobs, busy
        self._end, self._thread, self._looked = threading.Event(), None, 0

    def start(self) -> None:
        if self._thread is None and finder.alone():
            self._thread = threading.Thread(target=self._run, name="daily", daemon=True)
            self._thread.start()

    def _run(self) -> None:
        wait = FIRST
        while not self._end.wait(wait):
            wait = EVERY
            try:
                with contextlib.closing(db.connect()) as conn:
                    self.turn(conn)
            except Exception:
                log.exception("The daily work could not look")

    def stop(self) -> None:
        self._end.set()
        if self._thread is not None:
            self._thread.join(2)

    def turn(self, conn: sqlite3.Connection) -> None:
        """This Mac may have little memory, so nothing slow starts during a call or next to other slow work."""
        if self._jobs.label or self._busy() or call.open_call(conn):
            return
        backup.daily(conn)
        if not _set_up():
            return
        followups(conn)
        if taken():
            return
        if due(conn):
            self._jobs.start("The daily round", lambda c: run(c, self._jobs.tell), "Scout", parts=True)
        elif on(conn) and not 0 <= clock.epoch() - self._looked < AFTER:
            self._looked = clock.epoch()
            if _no_ai_read(conn) or _simple(conn):
                self._jobs.start("Finishing what waited for an AI", lambda c: later(c, self._jobs.tell), "Auditor", parts=True)


# While the app is closed -----------------------------------------------------------------------------------------------


def main() -> int:
    """What the helper does each time. `./sales-sq daily` starts it only while the app is closed."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if not paths.database().is_file():  # nobody used the app here yet, or its data is gone
        return 0
    with contextlib.closing(db.connect()) as conn:
        if not login.on(conn):
            return 0
        backup.daily(conn)
        if db.note(conn, "sending_on"):  # you started the sending, and it is not done yet
            sender.go_on(conn)
        if not _set_up():
            return 0
        followups(conn)
        try:
            said = run(conn) if due(conn) else later(conn)
        except ValueError as exc:
            said = str(exc)
        if said:
            log.info("%s", said)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
