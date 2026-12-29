"""The Live page: what each agent does right now, what it waits for, and what waits for you. The page asks for it every 2 seconds. So nothing
here opens the Keychain, a mailbox or the internet, starts a program or changes the database. The database is even opened for reading only."""

from __future__ import annotations

import contextlib
import hashlib
import json
import sqlite3
from collections.abc import Callable, Iterator
from datetime import datetime, time, timedelta
from pathlib import Path
from typing import Any

from . import agent, approval, call, clock, connect, daily, db, exclusions, paths, profile, scout, sender, today

LONG = 300  # seconds. Slow work that takes longer than this is not normal
FRESH = 15  # seconds in which a Sender that was just started may still be on its way
STAYS = 600  # seconds after which a problem of the Sender does not go away by itself
LOOKS = 60  # seconds. When nobody looked for longer than this, nobody knows if a problem was there all the time
LAST, OLDER = 6, 60  # steps in the list, and behind Older steps
PROBLEMS_FOR = 30  # days
HIDDEN = "hidden_problems"
GAP = "There are always 3 to 7 minutes between two emails."
_known: dict[Path, tuple[tuple[int, ...], tuple[Any, str]]] = {}  # the settings and the do-not-contact list, as they were read last


class Watch:
    """What only the running app knows. It is gone when the app closes."""

    def __init__(self) -> None:
        self._start, self._thinking, self._problem = clock.epoch(), [], ("", 0, 0)

    def started(self) -> None:
        """The Sender was started just now. It needs a moment before it works."""
        self._start = clock.epoch()

    def fresh(self) -> bool:
        return clock.epoch() - self._start < FRESH

    @contextlib.contextmanager
    def thinking(self) -> Iterator[None]:
        """Ask your Brain waits for an AI."""
        self._thinking.append(1)
        try:
            yield
        finally:
            self._thinking.pop()

    def asked(self) -> bool:
        return bool(self._thinking)

    def since(self, problem: str) -> int:
        """When the page saw this same problem for the first time, without a break."""
        now, (was, first, last) = clock.epoch(), self._problem
        first = first if problem == was and now - last <= LOOKS else now
        self._problem = (problem, first, now)
        return first


# Reading ---------------------------------------------------------------------------------------------------------------


@contextlib.contextmanager
def _reading() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(f"{paths.database().absolute().as_uri()}?mode=ro", uri=True, timeout=2, isolation_level=None)
    try:
        conn.row_factory = sqlite3.Row
        yield conn
    finally:
        conn.close()


def _once(file: Path, read: Callable[[], Any]) -> tuple[Any, str]:
    """(what is in the file, why it cannot be read). The file is read again only when it changed."""
    try:
        at = file.stat()
        mark = (at.st_mtime_ns, at.st_ctime_ns, at.st_size, at.st_ino)
    except OSError:
        mark = ()  # it is gone, so it is asked each time
    if mark and (known := _known.get(file)) and known[0] == mark:
        return known[1]
    try:
        found = (read(), "")
    except ValueError as exc:
        found = (None, str(exc))
    _known[file] = (mark, found)
    return found


def reading() -> contextlib.AbstractContextManager[sqlite3.Connection]:
    """The database, only to look at. The page of an open call uses it too."""
    return _reading()


def settings() -> profile.Profile:
    """Your settings, read again only when the file changed. Empty ones when it cannot be read."""
    return _once(paths.settings(), profile.load)[0] or profile.Profile()


def _many(n: int, one: str, more: str = "") -> str:
    return f"{n} {one if n == 1 else more or f'{one}s'}"


def _hour(at: int) -> str:
    return clock.iso(at)[11:16]


def _unread(conn: sqlite3.Connection) -> dict[str, Any]:
    """The answers of an AI agent that you did not read, as in approval.to_read, but without the mark for the button."""
    note = db.note(conn, approval.AGENT_WROTE)
    return approval._noted(note) if note else {}


def _counts(conn: sqlite3.Connection, tables: set[str], me: profile.Profile) -> dict[str, int]:
    """How many things wait. The replies and the brands are counted by the same code as for Today and for an AI agent."""
    count = lambda sql: int(db.scalar(conn, sql) or 0)
    answer, read = agent.open_replies(conn)
    return {
        "new": count("SELECT count(*) FROM brands WHERE status='new'"),
        "ready": count("SELECT count(*) FROM drafts WHERE status='ready' AND kind<>'reply'"),
        "unread": count("SELECT count(*) FROM drafts WHERE status='ready' AND kind<>'reply' AND audit_json=''"),
        "replies": len(answer), "read": len(read), "drafted": len(agent.drafted_replies(conn)),
        "messages": count("SELECT count(*) FROM messages WHERE status='ready'") if "messages" in tables else 0,
        "copy": count("SELECT count(*) FROM messages WHERE status='approved'") if "messages" in tables else 0,
        "look": scout.held_back(conn, me)["all"] if {"sizes", "size_looks", "followers"} <= tables else 0,
    }  # fmt: skip


# The Sender ------------------------------------------------------------------------------------------------------------


def _opens(me: profile.Profile, at: datetime) -> datetime:
    """The first moment from `at` on in which emails may go out."""
    for n in range(8):
        day = at.date() + timedelta(days=n)
        start = max(at, datetime.combine(day, time(me.opens)).astimezone())
        if day.weekday() in me.weekdays and start.date() == day and start.hour < me.closes:
            return start
    return at


def _at(when: datetime) -> str:
    """Like: today at 14:05, tomorrow at 10:00, on Monday at 10:00."""
    days = (when.date() - clock.now().date()).days
    day = "today" if days == 0 else "tomorrow" if days == 1 else f"on {sender.DAYS[when.weekday()]}" if days < 7 else f"on {when.date().isoformat()}"
    return f"{day} at {when:%H:%M}"


def _shut(conn: sqlite3.Connection, me: profile.Profile, unread: dict[str, Any], no_list: str) -> str:
    """Why no email can leave at all, or an empty string. It does not look into the Keychain, so a missing password shows only on Sender."""
    if sender.switched_off():
        return sender.SWITCHED_OFF
    if why := approval.paused(conn):
        return f"Email is stopped: {why}"
    if no_list:
        return "The do-not-contact list cannot be read, so no email goes out."
    if gaps := me.missing():
        return f"Set up is not finished: {', '.join(gaps)}."
    if not me.accounts:
        return "There is no Gmail account yet. Add one in Settings."
    good = {r[0] for r in db.rows(conn, "SELECT account FROM test WHERE ok=1")}
    if not any(a.address in good for a in me.accounts):
        return "No Gmail account passed its test yet. Press Test in Settings."
    if blind := next((a.address for a in me.accounts if a.address not in good and db.note(conn, f"inbox:{a.address}")), ""):
        return f"Sender cannot look into {blind} now, and an answer may lie there. So no email goes out. Press Test for it in Settings."
    if not any(a.address in good and a.daily_limit for a in me.accounts):
        return "Every Gmail account that works is off. Give one a daily limit above 0 in Settings."
    return "You did not read the answers of an AI agent yet. Until then no email goes out." if unread else ""


def _full(conn: sqlite3.Connection, me: profile.Profile) -> bool:
    """Is the limit of today reached, over all accounts or in each one that works?"""
    good = {r[0] for r in db.rows(conn, "SELECT account FROM test WHERE ok=1")}
    return sender._sent_today(conn) >= me.daily_total or not any(
        sender._sent_today(conn, a.address) < a.daily_limit for a in me.accounts if a.address in good)  # fmt: skip


def _moment(conn: sqlite3.Connection, me: profile.Profile, todo: list[sqlite3.Row]) -> tuple[datetime | None, str]:
    """When the next email may go, and why not before. No time when the Sender holds back every one."""
    now, held = clock.now(), {r[0] for r in db.rows(conn, "SELECT draft_id FROM held")}
    if all(d["id"] in held for d in todo):
        return None, ""
    morning = lambda day: datetime.combine(day, time()).astimezone()
    at, why, gap = now, "", 0
    first = min(d["send_on"][:10] for d in todo if d["id"] not in held)
    if first > clock.today():
        at, why = morning(datetime.fromisoformat(first).date()), "That is the day of the next follow-up."
    elif _full(conn, me):
        at, why = morning(now.date() + timedelta(days=1)), "The limit of today is reached."
    elif (gap := int(db.note(conn, "next") or 0)) > clock.epoch():
        at, why = datetime.fromtimestamp(gap).astimezone(), GAP
    if (opens := _opens(me, at)) != at:
        hours = f"Emails go out from {me.opens}:00 to {me.closes}:00, {sender.days_text(me.weekdays)}."
        at, why = opens, hours if gap > clock.epoch() else f"{why} {hours}".strip()  # after a night the minutes between two do not matter
    return at, why


def _next(conn: sqlite3.Connection, me: profile.Profile, todo: list[sqlite3.Row], on: bool) -> str:
    at, why = _moment(conn, me, todo)
    if at is None:
        return "The Sender holds back every email that waits. Open Sender to see why."
    may = f"The next email may go {'now' if at <= clock.now() else _at(at)}."
    return " ".join(x for x in (may if on else f"Nothing goes out until you press Start sending. Then: {may}", why) if x)


def _sender(conn: sqlite3.Connection, me: profile.Profile, watch: Watch, unread: dict[str, Any], no_list: str) -> dict[str, Any]:
    """{"on", "now", "waits", "todo", "held", "trouble"}"""
    todo, approved = sender.waiting(conn), {(d["id"], d["approved_at"]) for d in sender.approved(conn)}
    held = sum((r["draft_id"], r["approved_at"]) in approved for r in db.rows(conn, "SELECT draft_id, approved_at FROM held"))
    on = (paths.home() / "sender.lock").exists() and sender.running()
    way = db.one(conn, "SELECT brand, state FROM mail WHERE state IN ('trying','accepted') ORDER BY id DESC LIMIT 1")
    begun, trouble = bool(db.note(conn, "sending_on")), []
    shut = _shut(conn, me, unread, no_list)
    if on and way:
        now = f"{'Sends the email' if way['state'] == 'trying' else 'Looks into Sent for the email'} to {way['brand']}."
    elif on and approval.paused(conn):  # its program ends at its next turn
        now = "Email is stopped, so nothing goes out."
    elif on:
        now = "Works, and waits for the next moment to send." if todo else "All is sent. It still looks for emails that came back, and then it rests."
    else:
        now = "Starts." if begun and todo and not shut and watch.fresh() else "Rests."
    if on and (problem := db.note(conn, "problem")):
        since = watch.since(problem)
        stays = f" It has been like this since {_hour(since)} or longer." if clock.epoch() - since >= STAYS else ""
        trouble.append(f"The Sender has a problem. {problem}{stays}")
    if not on and not watch.fresh():
        if way:
            trouble.append(f"The Sender ended while the email to {way['brand']} was on its way. It is never sent a second time by itself. "
                           "At its next start the Sender looks into Sent first.")  # fmt: skip
        if begun and todo and not shut:
            trouble.append(f"The Sender was started, but it does not work any more. {_many(len(todo), 'email')} with your yes still "
                           f"{'waits' if len(todo) == 1 else 'wait'}. Open Sender and press Start sending.")  # fmt: skip
    waits = shut or (_next(conn, me, todo, on) if todo else "No email with your yes waits, so nothing goes out.")
    return {"on": on, "now": now, "waits": waits, "todo": len(todo), "held": held, "trouble": trouble}


# The page --------------------------------------------------------------------------------------------------------------


def _last(conn: sqlite3.Connection) -> dict[str, sqlite3.Row]:
    """The newest step of each agent. A step of the Sender that only says what it starts or waits for is not finished work."""
    return {r["who"]: r for r in db.rows(
        conn, "SELECT * FROM steps WHERE id IN (SELECT max(id) FROM steps WHERE NOT (who='Sender' AND state='done' AND (say LIKE 'Waiting.%'"
              " OR say LIKE 'Testing %' OR say LIKE 'Sending the %' OR say LIKE 'The Sender has started%')) GROUP BY who)")}  # fmt: skip


def _talk(conn: sqlite3.Connection, tables: set[str]) -> dict[str, str]:
    """What Meet does in an open call. It names the brand, and never a word of the call."""
    if not {"calls", "call_says"} <= tables or not (c := call.open_call(conn)):
        return {}
    n = int(db.scalar(conn, "SELECT count(*) FROM call_says WHERE call_id=? AND status='ready'", c["id"]))
    if "joins" in tables and (j := db.one(conn, "SELECT * FROM joins WHERE call_id=?", c["id"])):
        there = "is in your call" if j["state"] == "in_call" else "is on its way into your call"
        return {"now": f"The assistant {there}{f' with {c['brand']}' if c['brand'] else ''}{', and it is muted' if j['muted'] else ''}.",
                "waits": f"Your yes to {_many(n, 'suggestion')}." if n and j["talks"] == "first" else "The next words of the call."}  # fmt: skip
    return {"now": f"Helps you in your call{f' with {c['brand']}' if c['brand'] else ''}.",
            "waits": f"Your yes to {_many(n, 'suggestion')}." if n else "The next words of the call."}  # fmt: skip


def _agents(n: dict[str, int], mail: dict[str, Any], work: dict[str, Any], asked: bool, followed: bool, talk: dict[str, str], round_: str) -> list[dict[str, Any]]:
    """What each agent does, what it waits for, and what makes it start. `starts` says only what the program really does. `round_` is when the
    next daily round begins, and empty while you did not switch it on."""
    now = lambda who: f"{work['label']}." if work and work["who"] == who else ""
    press = f"When you press a button, and in the daily round. The next one is {round_}." if round_ else "Only when you press a button."
    texts = " and ".join(_many(n[k], one) for k, one in (("ready", "email"), ("messages", "message")) if n[k])
    return [
        {"name": "Scout", "to": "/scout", "now": now("Scout"), "starts": f"By itself after you add a brand with a website. Else: {press[0].lower()}{press[1:]}",
         "waits": f"Your decision about {_many(n['new'], 'new brand')}." if n["new"] else "A new brand, or your next button."},
        {"name": "Writer", "to": "/writer", "now": now("Writer"),
         "waits": f"Your yes or no to {texts}." if texts else "You pick a brand and press Write a first email.",
         "starts": "It writes the first email by itself after you press Good fit. Follow-ups that are due are written by themselves one time a day. "
                   f"{'That is done for today' if followed else 'That is not done yet today'}. All other work: {press[0].lower()}{press[1:]}"},
        {"name": "Auditor", "to": "/auditor", "now": now("Auditor"),
         "waits": f"{_many(n['unread'], 'email')} that it did not read yet. Press Ask the Auditor in Messages." if n["unread"]
                  else f"{_many(n['replies'], 'reply', 'replies')} without an answer. Press Draft an answer." if n["replies"]
                  else f"Your look at {_many(n['read'], 'reply', 'replies')}. The app drafts no answer there now." if n["read"] else "The next email or reply.",
         "starts": f"By itself after the Writer wrote a first email, after new follow-ups, and after you change an email. Else: {press[0].lower()}{press[1:]}"},
        {"name": "Sender", "to": "/sender", "now": mail["now"], "waits": mail["waits"], "on": mail["on"],
         "starts": "Only when you start it: with Start sending, with Yes, send on Home, or with one yes to the ticked emails. Then it goes on by itself, "
                   "also after a restart of the Mac, until every email with your yes is out."},
        {"name": "Meet", "to": "/meet", "now": now("Meet") or talk.get("now", ""), "waits": talk.get("waits") or "Your next call. Open Meet and send the assistant into it, or press Start the call helper.",
         "starts": "Only when you press Send the assistant into the call, or Start the call helper. The assistant answers with your saved answers, and the helper only suggests. Price, time and deal stay with you."},
        {"name": "Ask your Brain", "to": "/ask", "now": "Waits for the short answer of an AI." if asked else "", "waits": "Your question.",
         "starts": "Only when you ask."},
    ]  # fmt: skip


def _waiting(n: dict[str, int], mail: dict[str, Any], unread: dict[str, Any]) -> list[dict[str, Any]]:
    """How many things wait, each with the page where you find them. When nobody knows which answers an agent wrote, all have to be read."""
    names = unread.get("names", [])
    rows = [
        ("Brands that you decide about", n["new"], "/scout?show=new"),
        ("Emails that wait for your yes or no", n["ready"], "/writer"),
        ("Emails with your yes that wait to go out", mail["todo"], "/writer?show=approved"),
        ("Replies without an answer", n["replies"], "/auditor"),
        ("Replies with a drafted answer that you send", n["drafted"], "/auditor"),
        ("Replies to read, no answer now", n["read"], "/auditor"),
        ("Answers of an AI agent that you did not read", len(names) or ("all" if unread else 0), "/ask"),
        ("Messages for Instagram and LinkedIn that wait for your yes", n["messages"], "/writer?show=messages"),
        ("Messages with your yes that you copy and send", n["copy"], "/writer?show=messages"),
    ]
    if mail["held"]:
        rows.insert(3, ("Emails that the Sender holds back", mail["held"], "/sender"))
    if n["look"]:
        rows.insert(1, ("Brands where the Writer waits for your look", n["look"], "/scout?show=good"))
    return [{"say": say, "n": count, "to": to} for say, count, to in rows]


def _stuck(last: dict[str, sqlite3.Row], stopped: str, problem: str) -> list[str]:
    """The newest step of an agent, when it did not work. After a day it stands only on the card of the agent."""
    out = []
    for r in sorted(last.values(), key=lambda r: -r["id"]):
        old = clock.before(r["at"], clock.iso(clock.epoch() - 86_400))
        if r["state"] == "stuck" and not old and not (r["who"] == "Sender" and (stopped or r["say"] in problem)):
            out.append(f"{r['who']} had a problem{' with ' + r['brand'] if r['brand'] else ''}. {r['say']}")
    return out


def view(jobs: Any, watch: Watch) -> dict[str, Any]:
    """Everything the page shows, as it is right now. `jobs` is the slow work of the app."""
    now, label, (who, since) = clock.epoch(), jobs.label, jobs.about
    work = {"label": label, "who": who, "at": _hour(since), "minutes": max(0, now - since) // 60} if label else {}
    no_list = _once(paths.exclusions(), lambda: bool(exclusions.read()))[1]  # only if it can be read. No name of it is kept here
    me, broken = _once(paths.settings(), profile.load)
    me = me or profile.Profile()
    with _reading() as conn:
        tables = {r[0] for r in db.rows(conn, "SELECT name FROM sqlite_master WHERE type='table'")}
        n, unread, last, stopped = _counts(conn, tables, me), _unread(conn), _last(conn), approval.paused(conn)
        talk = _talk(conn, tables)
        if {"mail", "held", "test"} <= tables:
            mail = _sender(conn, me, watch, unread, no_list)
        else:  # the Sender was never opened, so it has remembered nothing yet
            todo = len(sender.approved(conn))
            mail = {"on": False, "now": "Rests.", "todo": todo, "held": 0, "trouble": [], "waits": "Open Sender to see if it is ready." if todo
                    else "No email with your yes waits, so nothing goes out."}  # fmt: skip
        steps = [dict(r) for r in db.rows(conn, "SELECT * FROM steps ORDER BY id DESC LIMIT ?", OLDER)]
        followed, visitor = db.note(conn, "followups_day") == clock.today(), connect.seen(conn)
        round_ = daily.next_round(conn)
    agents = _agents(n, mail, work, watch.asked(), followed, talk, round_)
    for a in agents:
        a["last"] = dict(found) if (found := last.get("Ask" if a["name"] == "Ask your Brain" else a["name"])) else {}
    trouble = [x for x in (f"{no_list} Until then no email gets a yes and none is sent." if no_list else "", broken, f"Email is stopped. {stopped}" if stopped else "") if x]
    broke = jobs.ended()
    if broke.get("kind") == "bad" and broke["text"][:400] not in {s["say"] for s in steps[:LAST]}:  # an error that nobody expected leaves no step
        trouble.append(f"The last work of {who} ended with an error. {broke['text']}")
    if work and now - since >= LONG:
        trouble.append(f"This work takes much longer than normal: {label}. It began at {work['at']}. If it does not end, close the app and open it again.")
    trouble += [*mail["trouble"], *_stuck(last, stopped, " ".join(mail["trouble"]))]
    waits = _waiting(n, mail, unread)
    open_ = sum(bool(w["n"]) for w in waits)
    says = [f"{label}." if label else "No slow work runs.", "The Sender rests." if not mail["on"] else "Email is stopped." if stopped else "The Sender works.",
            f"{_many(open_, 'kind of work waits', 'kinds of work wait')}." if open_ else "Nothing waits."]  # fmt: skip
    return {
        "at": clock.iso()[11:19], "say": " ".join([*says, *trouble[:1]]), "trouble": trouble, "work": work, "agents": agents, "waits": waits,
        "steps": steps[:LAST], "older": steps[LAST:], "visitor": visitor.get("say", ""),
    }  # fmt: skip


# What did not work -----------------------------------------------------------------------------------------------------


def _hidden(conn: sqlite3.Connection) -> list[int]:
    return [int(n) for n in db.note(conn, HIDDEN).split()]


def problems(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """What a helper could not do and what nobody did since then, the newest first. When the same helper did something for the same company later,
    the problem is over. `brand_id` is 0 when no company or more than one has this name. `again` is the work that a button can start once more."""
    found, hidden = [], set(_hidden(conn))
    for r in db.rows(
        conn, "SELECT s.*, b.id AS brand_id, b.status, b.website FROM steps s LEFT JOIN brands b ON b.name=s.brand AND s.brand<>''"
        " AND (SELECT count(*) FROM brands WHERE name=s.brand)=1"
        " WHERE s.state='stuck' AND s.id IN (SELECT max(id) FROM steps GROUP BY who, brand) ORDER BY s.id DESC LIMIT 100",
    ):  # fmt: skip
        if r["id"] in hidden or clock.days_since(r["at"]) > PROBLEMS_FOR:
            continue
        again = {"Scout": "look" if r["website"] else "", "Writer": "write" if r["status"] == "good" else ""}.get(r["who"], "") if r["status"] not in (None, "stopped") else ""
        found.append(dict(r) | {"brand_id": r["brand_id"] or 0, "again": again})
    return found


def hide(conn: sqlite3.Connection, step_id: int) -> None:
    """You know it. It stays in the list of steps."""
    if not db.one(conn, "SELECT 1 FROM steps WHERE id=? AND state='stuck'", step_id):
        raise ValueError("This line is gone.")
    db.note(conn, HIDDEN, " ".join(str(n) for n in sorted({*_hidden(conn), step_id})[-200:]))


# Home ------------------------------------------------------------------------------------------------------------------

DOING = (  # how the name of slow work begins, and what Home says for it. The rest is the name of a company, and it stays as it is
    ("Scout reads the website of ", "Reading the website of "), ("Writer writes to ", "Writing the first email to "),
    ("Writer writes a message to ", "Writing a message to "), ("Writer drafts answers", "Drafting an answer to a reply"),
    ("The Writer makes a sample email", "Writing a sample email"), ("The Auditor reads the new follow-ups", "Checking the new follow-ups"),
    ("The Auditor reads the new words", "Checking your new words"), ("The Auditor reads the text", "Checking the text"),
)  # fmt: skip


def doing(label: str) -> str:
    """The slow work in plain words, without the name of a helper."""
    return next((new + label.removeprefix(old) for old, new in DOING if label.startswith(old)), label)


def next_one(conn: sqlite3.Connection, me: profile.Profile) -> str:
    """When the next email with your yes goes, in one line for Home. Empty when none waits."""
    if not (todo := sender.waiting(conn)):
        return ""
    at, why = _moment(conn, me, todo)
    if at is None:
        return "The app holds back every email that waits. Open More tools, then Sending, to see why."
    now = clock.now()
    when = "in a moment" if at <= now else f"at about {at:%H:%M}" if at.date() == now.date() else _at(at)
    return " ".join(x for x in (f"The next one goes {when}.", "" if why == GAP else why) if x)


def _sending(conn: sqlite3.Connection, me: profile.Profile, mail: dict[str, Any], shut: str) -> str:
    if not mail["on"]:
        return "Sending starts." if mail["now"] == "Starts." else ""
    if way := db.one(conn, "SELECT brand, state FROM mail WHERE state IN ('trying','accepted') ORDER BY id DESC LIMIT 1"):
        return f"Sending the email to {way['brand']}." if way["state"] == "trying" else f"Looking for the email to {way['brand']} in your Sent folder."
    if approval.paused(conn):
        return "Email is stopped, so nothing goes out."
    if not mail["todo"]:
        return "All emails are sent. The app still looks for emails that come back."
    return f"Sending slowly. {_many(mail['todo'], 'email')} {'is' if mail['todo'] == 1 else 'are'} left. {today.plain(shut) or next_one(conn, me)}"


def home(jobs: Any, watch: Watch) -> dict[str, Any]:
    """{"lines", "trouble", "mark", "checks"}: what happens right now in plain words, a mark that changes when the rest of Home is old, and
    one that changes when a check of a text ended. Like the page above it only reads."""
    label, (_, since) = jobs.label, jobs.about
    no_list = _once(paths.exclusions(), lambda: bool(exclusions.read()))[1]
    me, lines, trouble = settings(), [], []
    with _reading() as conn:
        tables = {r[0] for r in db.rows(conn, "SELECT name FROM sqlite_master WHERE type='table'")}
        unread, talk, sends, busy = _unread(conn), _talk(conn, tables), "", False
        if {"mail", "held", "test"} <= tables:
            mail = _sender(conn, me, watch, unread, no_list)
            sends, busy = _sending(conn, me, mail, _shut(conn, me, unread, no_list)), mail["on"] or mail["now"] == "Starts."
            trouble = [today.plain(x) for x in mail["trouble"]]
        read = [tuple(r) for r in db.rows(conn, "SELECT id, audit_json FROM drafts WHERE status='ready' AND kind<>'reply'")]
        old = [*today.seen(conn), read, bool(label), busy, trouble, no_list]
        round_ = daily.next_round(conn)
    lines = [x for x in (f"{doing(label)}." if label else "", sends, "Looking for the answer to your question." if watch.asked() else "", talk.get("now", "")) if x]
    if label and clock.epoch() - since >= LONG:
        trouble.append(f"This takes much longer than normal. It began at {_hour(since)}. If it does not end, close the app and open it again.")
    return {"lines": lines or [f"Nothing is running.{f' The next daily round is {round_}.' if round_ else ''}"], "trouble": trouble, "mark": _hash(old), "checks": _hash(read)}


def _hash(what: list[Any]) -> str:
    return hashlib.sha256(json.dumps(what).encode()).hexdigest()[:16]
