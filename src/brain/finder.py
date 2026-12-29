"""Start finding clients. One press looks for new companies on the internet, reads their websites, and then writes the first email to those that
you marked as a good fit. Companies that you add yourself are read first. It never decides who fits, never gives a yes and never sends.
Scout and the Writer do the work, with all their checks."""

from __future__ import annotations

import contextlib
import logging
import os
import re
import sqlite3
import time
from collections.abc import Callable, Iterable
from typing import Any

from . import approval, clock, db, exclusions, lanes, mailcheck, profile, scout, search, share, signals, size, web, writer

log = logging.getLogger("brain.finder")
MOST = 20  # companies in one press
NEW = 6  # companies that one press finds on the internet. For each one the app opens up to twelve more pages, slowly
OPENED = 3  # so many websites are opened for each company that is wanted, because some do not work
READ_A_DAY = 20  # websites that the app reads by itself in one day, without a press
AGAIN, AGAIN_SOON = 30, 7  # days until a good brand is read again, and while an email to it waits
OFFLINE = 3  # so many websites in a row that do not answer mean that your internet may be off
OFF = "Three websites in a row did not answer, so your internet may be off. The app tries them again later."
MOST_LINES = 50  # names or websites in one paste
MOST_WORDS = 400  # letters of the last sentence. The list of steps keeps no more
NOTHING = "The app does not know yet who you want as a client. Answer that in Ask Brain. Then press Start finding clients, and it searches the internet for you."
_SITE = re.compile(r"(?:https?://\S+|(?:[\w\-]+\.)+[a-z]{2,24}(?:[/?#]\S*)?)\Z")  # J.Crew is a name, and jcrew.example.com is a website


def _many(n: int, one: str, more: str = "") -> str:
    return f"{n} {one if n == 1 else more or f'{one}s'}"


# What is left to do ----------------------------------------------------------------------------------------------------


def unread(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Companies with a website that nobody read yet, the oldest first. One whose website was down waits for its next try."""
    now = clock.iso()
    return [b for b in db.rows(conn, "SELECT * FROM brands WHERE status IN ('new','good') AND website<>'' AND coalesce(scouted_at,'')='' ORDER BY id")
            if not clock.before(now, b["next_try"])]  # fmt: skip


def good(conn: sqlite3.Connection, me: profile.Profile) -> tuple[list[sqlite3.Row], list[sqlite3.Row]]:
    """Good companies that never got an email or a message: those that can get a first email now, and those where an address or a fact is missing."""
    free, short = [], []
    for b in db.rows(conn, "SELECT * FROM brands b WHERE status='good' AND NOT EXISTS (SELECT 1 FROM drafts WHERE brand_id=b.id AND kind='first')"
                           " AND NOT EXISTS (SELECT 1 FROM messages WHERE brand_id=b.id) ORDER BY id"):  # fmt: skip
        if db.wrote_back(conn, b["id"]):
            continue
        held = size.waits(conn, b["id"], me)
        if [x for x in scout.standing(conn, b, me) if x not in held]:
            short.append(b)
        elif not held:
            free.append(b)
    free.sort(key=lambda b: (-moment(conn, b)[0], b["id"]))  # who has a reason now comes first
    return free, short


def moment(conn: sqlite3.Connection, b: sqlite3.Row) -> tuple[float, list[str]]:
    """(how good this moment is, the reasons in plain words) from what the website of a company says now."""
    facts = db.rows(conn, "SELECT kind, text, day, created_at FROM facts WHERE brand_id=? AND active=1 AND kind IN ('job','creators','launch','news')", b["id"])
    return signals.score(facts, bool(b["contact_email"])), signals.why(facts)


def to_read_again(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Good companies that got no email and no message yet, and whose website was read some weeks ago. One with a waiting text comes sooner."""
    now, out = clock.iso(), []
    for b in db.rows(conn, "SELECT b.*, EXISTS (SELECT 1 FROM drafts WHERE brand_id=b.id AND status IN ('ready','approved')) AS waits FROM brands b WHERE status='good' AND website<>''"
                           " AND coalesce(scouted_at,'')<>'' AND NOT EXISTS (SELECT 1 FROM drafts WHERE brand_id=b.id AND status='sent')"
                           " AND NOT EXISTS (SELECT 1 FROM messages WHERE brand_id=b.id AND status='sent') ORDER BY scouted_at"):  # fmt: skip
        if clock.days_since(b["scouted_at"]) >= (AGAIN_SOON if b["waits"] else AGAIN) and not clock.before(now, b["next_try"]) and not db.wrote_back(conn, b["id"]):
            out.append(b)
    return out


def left(conn: sqlite3.Connection, me: profile.Profile) -> dict[str, Any]:
    """What one press can do: websites to read, first emails to write, and if it can look for new companies."""
    return {"read": len(unread(conn)), "write": 0 if me.missing() else len(good(conn, me)[0]), "search": search.ready(me)}


# One press -------------------------------------------------------------------------------------------------------------


class _Round:
    """One company after the other. One that fails does not stop the others, and what did not work is written down."""

    def __init__(self, conn: sqlite3.Connection, tell: Callable[[str, str], None], http: Any, resolver: Any) -> None:
        self.conn, self.tell, self.http, self.resolver = conn, tell, http, resolver
        self.read = self.wrote = 0
        self.by_hand, self.note = False, ""
        self.failed: list[tuple[str, str]] = []
        self.down: list[int] = []  # websites that did not answer, one after the other

    def _one(self, b: sqlite3.Row, who: str, work: Callable[[], str]) -> bool:
        down = False
        try:
            db.step(self.conn, who, work(), brand=b["name"])
            return True
        except (writer.Rests, web.Enough):
            raise
        except ValueError as exc:
            down = getattr(exc, "again", False)
            self.failed.append((b["name"], str(exc)))
            db.step(self.conn, who, str(exc), "stuck", b["name"])
        except Exception as exc:
            log.exception("The work for one company failed")
            share.failed(who, exc)
            self.failed.append((b["name"], "Something broke. See app.log in the logs folder."))
        finally:
            self.down = [*self.down, b["id"]] if down else []
        return False

    def websites(self, most: int) -> set[int]:
        """Reads until no website is left, also those that you added a moment ago. Three in a row that do not answer end it."""
        seen: set[int] = set()
        while len(seen) < most and (b := next((b for b in unread(self.conn) if b["id"] not in seen), None)):
            seen.add(b["id"])
            self.tell(f"Reading the website of {b['name']}", "Scout")
            if not self._look(b):
                break
            if len(self.down) >= OFFLINE:
                scout.not_counted(self.conn, self.down)
                self.note = OFF
                break
        return seen

    def _look(self, b: sqlite3.Row) -> bool:
        """False when the app opened enough pages for today."""
        try:
            self.read += self._one(b, "Scout", lambda: scout.look(self.conn, b["id"], http=self.http, resolver=self.resolver)["say"])
        except web.Enough as enough:
            self.note = str(enough)
        return not self.note

    def again(self, most: int) -> int:
        """Reads the websites of good companies once more, so an old piece of news opens no email. It gives back how many."""
        n = 0
        for b in to_read_again(self.conn)[: max(0, most)] if not self.note else ():
            self.tell(f"Reading the website of {b['name']} again", "Scout")
            n += 1
            if not self._look(b):
                break
            if len(self.down) >= OFFLINE:
                self.note = OFF
                break
        return n

    def emails(self, brands: Iterable[sqlite3.Row], *, patient: bool = False) -> None:
        """First emails, each for your yes or no. `patient` stops when your AI only rests, and the others are written later."""
        for b in brands:
            self.tell(f"Writing the first email to {b['name']}", "Writer")

            def write(b: sqlite3.Row = b) -> str:
                made = db.scalar(self.conn, "SELECT made_by FROM drafts WHERE id=?", writer.write_first(self.conn, b["id"], http=self.http, patient=patient))
                self.by_hand = self.by_hand or made == writer.SIMPLE
                return f"A first email for {b['name']} waits for your yes or no."

            try:
                self.wrote += self._one(b, "Writer", write)
            except writer.Rests:
                self.note = "Your AI rests now, so the app writes the other emails later."
                return


def run(conn: sqlite3.Connection, tell: Callable[[str, str], None] = lambda label, who: None, *, http: Any = None, resolver: Any = None,
        sleep: Callable[[float], None] = time.sleep) -> str:  # fmt: skip
    """Reads, searches and writes, one company after the other. One that fails does not stop the others. It gives back what was done and what you
    do next. When nothing worked, a ValueError says why."""
    me, work = profile.load(), _Round(conn, tell, http, resolver)
    exclusions.read()  # a broken list stops everything with one message
    first = work.websites(MOST)
    work.again(MOST - len(first))  # good ones that were read some weeks ago
    found, note = (0, work.note) if work.note else _look_for(conn, me, min(NEW, MOST - len(first)), tell, http, resolver, sleep)
    room, now = MOST - len(first), []
    for b in [] if me.missing() or work.note else good(conn, me)[0]:
        if b["id"] not in first:
            if not room:
                continue
            room -= 1
        now.append(b)
    work.emails(now)
    said = _words(conn, me, work.read, work.wrote, work.failed, work.by_hand, found, note)
    if (work.failed or note and (note == OFF or not search.waiting(conn))) and not work.read and not work.wrote and not found:
        raise ValueError(said)
    return said


# Without a press -------------------------------------------------------------------------------------------------------


def alone() -> bool:
    """May the app begin work by itself? Tests and a second copy for a look switch it off, so nothing goes online that nobody asked for."""
    return os.environ.get("BRAIN_NO_AUTO") != "1"


def _read_today(conn: sqlite3.Connection, more: int = 0) -> int:
    """How many websites the app read by itself today."""
    day, _, n = db.note(conn, "read_alone").partition(" ")
    n = (int(n) if day == clock.today() and n.isdigit() else 0) + more
    if more:
        db.note(conn, "read_alone", f"{clock.today()} {n}")
    return n


def read_new(conn: sqlite3.Connection, tell: Callable[[str, str], None] = lambda label, who: None, *, http: Any = None, resolver: Any = None) -> str:
    """The first look at the brands that you just added. More than the day allows wait for the next day, or for your press."""
    me, work = profile.load(), _Round(conn, tell, http, resolver)
    exclusions.read()
    _read_today(conn, len(work.websites(max(0, READ_A_DAY - _read_today(conn)))))
    said = _words(conn, me, work.read, 0, work.failed, False, 0, work.note)
    if work.failed and not work.read:
        raise ValueError(said)
    return said


def write_one(conn: sqlite3.Connection, brand_id: int, *, http: Any = None) -> str:
    """The first email to a brand that you just marked as a good fit."""
    name = db.scalar(conn, "SELECT name FROM brands WHERE id=?", brand_id)
    writer.write_first(conn, brand_id, http=http, patient=True)
    return f"A first email for {name} waits for your yes or no."


def daily(conn: sqlite3.Connection, tell: Callable[[str, str], None] = lambda label, who: None, *, http: Any = None, resolver: Any = None,
          sleep: Callable[[float], None] = time.sleep) -> str:  # fmt: skip
    """The round of each day, without a press: websites that nobody read yet or that were down, new companies while few wait for your word, and
    first emails to the good ones, not more than you may send in a day. It asks only your free keys, never Claude. While your settings or your list
    cannot be read, or answers of an AI agent wait for you, it does nothing. It never decides who fits, never gives a yes and never sends."""
    try:
        me = profile.load()
        exclusions.read()
    except ValueError:  # every page says it already
        return ""
    if approval.to_read(conn):
        return ""
    work = _Round(conn, tell, http, resolver)
    found, note = 0, ""
    with lanes.by_itself():
        _read_today(conn, len(work.websites(max(0, READ_A_DAY - _read_today(conn)))))
        _read_today(conn, work.again(READ_A_DAY - _read_today(conn)))
        undecided = int(db.scalar(conn, "SELECT count(*) FROM brands WHERE status='new'") or 0)
        if not work.note and undecided < NEW:
            found, note = _look_for(conn, me, NEW - undecided, tell, http, resolver, sleep)
        mailcheck.waiting(conn)  # an address that stopped to work is seen before the email leaves
        if not me.missing():
            with contextlib.suppress(writer.Rests):
                writer.review_waiting(conn, http=http)
        if not work.note and not me.missing():
            waits = int(db.scalar(conn, "SELECT count(*) FROM drafts WHERE kind='first' AND status IN ('ready','approved')") or 0)
            work.emails(good(conn, me)[0][: max(0, min(MOST, me.daily_total - waits))], patient=True)
    if not (work.read or work.wrote or found):
        return work.note or (f"The app could not read {_many(len(work.failed), 'website')} today." if work.failed else "")
    return _words(conn, me, work.read, work.wrote, work.failed, work.by_hand, found, work.note or note)


def _look_for(conn: sqlite3.Connection, me: profile.Profile, room: int, tell: Callable[[str, str], None], http: Any, resolver: Any,
              sleep: Callable[[float], None]) -> tuple[int, str]:  # fmt: skip
    """Finds up to `room` new companies on the internet: (how many came on your list, one sentence about the search)."""
    if room < 1 or not search.ready(me):
        return 0, ""
    try:
        note = search.fill(conn, me, room * 2, tell, http=web._mock(http), sleep=sleep)
        if note:
            db.step(conn, "Scout", note, "found")
    except search.Nothing as exc:
        note = str(exc)
        db.step(conn, "Scout", note, "stuck")
    found, opened, down = 0, 0, []
    while found < room and opened < room * OPENED and (lead := search.next_lead(conn)):
        opened += 1
        tell(f"Reading the website of {lead['name']}", "Scout")
        try:
            got = scout.add_found(conn, lead, http=http, resolver=resolver)
        except exclusions.ListBroken:
            raise
        except web.Enough as enough:
            search.done(conn, lead["domain"], "waits")
            return found, str(enough)
        except ValueError as exc:
            search.done(conn, lead["domain"], "left", str(exc))
            down = [*down, lead["domain"]] if getattr(exc, "again", False) else []
            if len(down) >= OFFLINE:
                for site in down:
                    search.done(conn, site, "waits")
                return found, OFF
            continue
        except Exception as exc:
            log.exception("The work for one found company failed")
            share.failed("Scout", exc)
            search.done(conn, lead["domain"], "left", "Something broke.")
            continue
        found, down = found + 1, []
        search.done(conn, lead["domain"], "added", "", got["id"])
        db.step(conn, "Scout", got["say"], brand=got["name"])
    if opened and not found:
        note = f"The app opened {_many(opened, 'website')} that the search found, and none of them was right. On Brands you see why."
    return found, note


def _words(conn: sqlite3.Connection, me: profile.Profile, read: int, wrote: int, failed: list[tuple[str, str]], by_hand: bool,
           found: int = 0, note: str = "") -> str:  # fmt: skip
    done = listed(x for x in (f"found {_many(found, 'new brand')} on the internet" if found else "", f"read {_many(read, 'website')}" if read else "", f"wrote {_many(wrote, 'first email')}" if wrote else "") if x)
    new = int(db.scalar(conn, "SELECT count(*) FROM brands WHERE status='new' AND (website='' OR coalesce(scouted_at,'')<>'')") or 0)
    ready = int(db.scalar(conn, "SELECT count(*) FROM drafts WHERE status='ready' AND kind<>'reply'") or 0)
    short, still = len(good(conn, me)[1]), left(conn, me)
    next_ = [f"say which of the {new} new brands fit" if new > 1 else "say if the new brand fits"] if new else []
    next_ += [f"read {_many(ready, 'email')} and say yes or no"] if ready else []
    next_ += [f"add what is missing for {_many(short, 'good brand')}"] if short and not next_ else []
    out = [f"The app {done}." if done else "The app could not finish anything." if failed else "" if note else "There was nothing left to do."]
    out += [f"Next: {' and '.join(next_)}."] if next_ else []
    out += [note] if note and not found else []
    out += ["No AI was ready, so the app made simple texts."] if by_hand else []
    more = still["read"] + still["write"]
    out += [f"More brands wait, so press Start finding clients again ({more} left)."] if more and done else []
    if failed:
        name, why = failed[0]
        others = f" {len(failed) - 1} more did not work. Open Brands to see why." if len(failed) > 1 else ""
        out.append(f"{_short(name, 60)} did not work: {_short(why, 170)}{others}")
    return _short(" ".join(x for x in out if x), MOST_WORDS)


def listed(parts: Iterable[str]) -> str:
    """a, b and c"""
    *most, last = list(parts) or [""]
    return f"{', '.join(most)} and {last}" if most else last


def _short(text: str, most: int) -> str:
    return text if len(text) <= most else f"{text[: most - 3].rsplit(' ', 1)[0].rstrip(' ,;:')}..."


# Many names or websites at once ----------------------------------------------------------------------------------------


def _called(site: str) -> str:
    """A name for a company of which you gave only the website: claymoon.example.com becomes Claymoon."""
    parts = [p for p in exclusions.domain(site).split(".")[:-1] if p not in ("www", "shop", "store")]
    return (parts or [""])[0].replace("-", " ").title()


def _line(line: str) -> tuple[str, str]:
    """(name, website) of one line. The website may stand alone, or before or after the name."""
    words = line.replace(",", " , ").replace(";", " ; ").replace("\t", " ").split()
    sites = [w for w in words if _SITE.fullmatch(w)]
    if len(sites) > 1:
        raise ValueError("There are two websites in this line. Write one brand on each line.")
    if any("@" in w for w in words) and not sites:
        raise ValueError("Write the name or the website here. An email or an Instagram name goes into the form for one brand.")
    if not sites:
        return line.strip(" ,;"), ""
    return " ".join(w for w in words if w != sites[0]).replace(" ,", ",").replace(" ;", ";").strip(" ,;:|-"), sites[0]


def paste(conn: sqlite3.Connection, text: str) -> dict[str, Any]:
    """Adds one company for each line. {"added", "guessed", "skipped"}: the names, those that were made from a website, and each line that
    was not added with the reason. The checks are those of Scout, also the do-not-contact list."""
    lines = [(n, " ".join(x.split())) for n, x in enumerate((text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"), 1) if x.strip()]
    if not lines:
        raise ValueError("Paste at least one name or website.")
    if len(lines) > MOST_LINES:
        raise ValueError(f"These are {len(lines)} lines. Paste at most {MOST_LINES} at once. Nothing was added.")
    exclusions.read()  # a broken list stops all of it with one message
    added, guessed, skipped = [], [], []
    for n, line in lines:
        try:
            name, site = _line(line)
            called = name or _called(site)
            scout.add_brand(conn, name=called, website=site)
            added.append(called)
            guessed += [] if name else [called]
        except ValueError as exc:
            skipped.append({"line": n, "text": line, "why": str(exc)})
    return {"added": added, "guessed": guessed, "skipped": skipped}
