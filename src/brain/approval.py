"""Your yes. A yes counts only for the exact letters that were on the page: the subject, the text and the address. Every gate
is asked again right before an email leaves. While there are answers that an AI agent wrote and you did not read, no email gets a yes."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from typing import Any

from . import asks, clock, db, exclusions, mailcheck, near, profile, rules, signals, size, wording

AGENT_WROTE = "agent_answers"  # the note that remembers which answers an agent wrote
SOME_AGENT = "AI agent"  # when two of them wrote, or when nobody knows who
NEW_ADDRESS = "The email address of this brand changed after this text was written. Save the right address on the page of the brand, then read this text again."


NOBODY = "First say who you never write to, or say that there is nobody."
FACT_GONE = "A fact behind this email was removed, or it is too old now. Change the text, or let the app write a new one."


class Refused(ValueError):
    """Its words go on the page."""


# Answers that an AI agent wrote -----------------------------------------------------------------------------------------


def _noted(note: str) -> dict[str, Any]:
    """Who wrote which answers, and what stood there before. When the note cannot be read, nobody knows which ones, and that must not
    open the gate."""
    try:
        found = json.loads(note)
        who, names, was = found["who"], found["names"], found.get("was", {})
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return {"who": SOME_AGENT, "names": [], "was": {}}
    fine = isinstance(who, str) and who and isinstance(names, list) and names and all(isinstance(n, str) for n in names) and isinstance(was, dict)
    return {"who": who, "names": names, "was": {n: str(was[n]) for n in names if was.get(n)}} if fine else {"who": SOME_AGENT, "names": [], "was": {}}


def to_read(conn: sqlite3.Connection) -> dict[str, Any]:
    """{"who": "Claude", "names": ["offer"], "was": {"offer": "We film."}, "mark"}. The questions about your company that an agent answered since you
    last looked, and your words from before. Empty when none. `names` is empty when the note about them cannot be read. Then all answers
    have to be read."""
    if not (note := db.note(conn, AGENT_WROTE)):
        return {}
    try:
        now = json.dumps(asdict(profile.load()), sort_keys=True)
    except ValueError:
        now = ""  # the page says that the settings cannot be read
    return _noted(note) | {"mark": hashlib.sha256(f"{note}{now}".encode()).hexdigest()}


def agent_wrote(conn: sqlite3.Connection, who: str, name: str, was: str = "") -> None:
    """`was` is what stood there before. The oldest one is kept, because that is the one you know."""
    with _together(conn):
        old = to_read(conn)
        if old and not old["names"]:
            return  # you have to read all of them anyway
        if names := [n for n in old.get("names", []) if n != name]:
            who = who if who == old["who"] else SOME_AGENT
        before = old["was"] if name in old.get("names", []) else old.get("was", {}) | {name: was}
        db.note(conn, AGENT_WROTE, json.dumps({"who": who, "names": [*names, name], "was": before}))


def owner_wrote(conn: sqlite3.Connection, name: str) -> None:
    """You answered this one yourself now, so there is nothing left to read about it."""
    with _together(conn):
        if name in (old := to_read(conn)).get("names", []):
            names = [n for n in old["names"] if n != name]
            db.note(conn, AGENT_WROTE, json.dumps({"who": old["who"], "names": names, "was": old["was"]}) if names else "")


def owner_read(conn: sqlite3.Connection, seen: str) -> None:
    """You read all of them. `seen` is the mark of the answers that were on the page."""
    with _together(conn):
        profile.load()  # when this cannot be read, no page could show you the answers. It says so in plain words
        if (new := to_read(conn)) and seen != new["mark"]:
            raise Refused("The answers changed since you opened the page. Read them again.")
        db.note(conn, AGENT_WROTE, "")


# The yes ---------------------------------------------------------------------------------------------------------------


def mark(d: Any) -> str:
    """The fingerprint of one exact email."""
    return hashlib.sha256(json.dumps([d["id"], d["brand_id"], d["kind"], d["to_email"], d["subject"], d["body"]]).encode()).hexdigest()


def nobody_said(me: profile.Profile, listed: list[dict[str, str]]) -> bool:
    """Is the do-not-contact list empty, and you never said that this is right? An empty list by mistake protects nobody."""
    return not (listed or me.contact_rules or "contact" in me.nothing_for)


def strangers(conn: sqlite3.Connection, brand_id: int, text: str, me: profile.Profile) -> list[str]:
    """Names of other companies and people on your list that stand in a text to this one. A name counts only as it is written there, and not when it stands in
    a saved fact, in the names of this company or in your own answers."""
    text, own = wording.without_own(text, me), "\n".join([*rules.known(conn, brand_id), me.brand_name, me.owner_name, me.closing])
    out = []
    for b in db.rows(conn, "SELECT name, contact_name FROM brands WHERE id<>?", brand_id):
        for name, least in ((b["name"], 1), (b["contact_name"], 2)):
            name = " ".join(name.split())
            if len(name) < 5 or len(name.split()) < least or not any(c.isupper() for c in name) or name not in text:
                continue
            if re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text) and not exclusions.says(own, name):
                out.append(name)
    return list(dict.fromkeys(out))


def outdated(conn: sqlite3.Connection, d: Any, me: profile.Profile) -> str:
    """Why these words are not right any more: a fact behind them is gone, or they break a rule of today."""
    text = f"{d['subject']}\n{d['body']}"
    b = db.one(conn, "SELECT name, contact_name FROM brands WHERE id=?", d["brand_id"])
    for f in db.rows(conn, "SELECT f.* FROM json_each(?) j JOIN facts f ON f.id=j.value WHERE f.brand_id=?", d["fact_ids"] or "[]", d["brand_id"]):
        if (not f["active"] or signals.too_old(f)) and wording.uses(text, f["text"], b, me):
            return FACT_GONE
    return next((r["why"] for r in rules.check(d["subject"], d["body"], d["kind"], me, rules.known(conn, d["brand_id"])) if r["hard"] and not r["ok"]), "")


def problem(conn: sqlite3.Connection, draft_id: int) -> str:
    """Why this email may not get a yes or leave now, or an empty string. It does not look at the yes itself."""
    d = db.one(conn, "SELECT * FROM drafts WHERE id=?", draft_id)
    if not d:
        return "This text is gone."
    if d["kind"] == "reply":
        return "An answer to a person is a draft only. Copy it and send it yourself."
    b = db.one(conn, "SELECT * FROM brands WHERE id=?", d["brand_id"])
    try:
        me = profile.load()
        listed = exclusions.read()
        who = exclusions.hit(dict(b), d["to_email"], listed)
        named = exclusions.named_in(f"{d['subject']}\n{d['body']}", listed)
    except ValueError as exc:
        return str(exc)
    if missing := me.missing():
        return f"Set up is not finished: {', '.join(missing)}."
    if new := to_read(conn):
        who_wrote = "An AI agent" if new["who"] == SOME_AGENT else new["who"]
        return f"{who_wrote} wrote answers for your Brain. Read them on the page Ask your Brain first."
    if nobody_said(me, listed):
        return NOBODY
    if who or b["status"] == "stopped":
        return "This brand is on your do-not-contact list or was stopped."
    if b["status"] == "no":
        return "You said that this brand is not a fit."
    if near.question(conn, b, listed):
        return near.WAITS
    if waits := asks.waits(conn, b["id"]):
        return waits
    if named:
        return f"The text names somebody from your do-not-contact list: {named[0]}."
    if d["made_by"] != "you" and (other := strangers(conn, b["id"], f"{d['subject']}\n{d['body']}", me)):
        return f"The text names somebody else on your list of brands: {other[0]}."
    if not profile.ADDRESS.fullmatch(d["to_email"]):
        return "There is no right email address."
    if bad := mailcheck.known_bad(conn, d["to_email"]):
        return bad
    if exclusions.mailbox(b["contact_email"]) != exclusions.mailbox(d["to_email"]):
        return NEW_ADDRESS if d["kind"] == "first" else "This follow-up goes to an older address of this brand. Say no to it, or save the old address again."
    if db.wrote_back(conn, d["brand_id"]):
        return "This brand wrote back. Answer by hand."
    if d["kind"] == "first" and (missing := size.waits(conn, d["brand_id"], me)):  # a follow-up is not stopped by it
        return missing[0]
    if claim := size.claimed(conn, d["brand_id"], f"{d['subject']}\n{d['body']}"):
        return claim
    return outdated(conn, d, me)


def too_soon(conn: sqlite3.Connection, d: Any) -> str:
    """Why a first email waits a few days for its yes: a message went to this company just now. While an email has your yes, no message can be copied."""
    from . import messages  # late, because it needs this file

    return messages.too_soon(conn, d["brand_id"], "email") if d["kind"] == "first" else ""


def approve(conn: sqlite3.Connection, draft_id: int, seen: str) -> None:
    """`seen` is the mark of the text that was on the page."""
    d = db.one(conn, "SELECT * FROM drafts WHERE id=?", draft_id)
    if not d or d["status"] != "ready":
        raise Refused("This text does not wait for a yes any more.")
    if seen != mark(d):
        raise Refused("The text or the address changed since you opened the page. Read it again.")
    if why := problem(conn, draft_id) or too_soon(conn, d):
        raise Refused(why)
    done = conn.execute(
        "UPDATE drafts SET status='approved', approved_mark=?, approved_at=?, why='' WHERE id=? AND status='ready' AND subject=? AND body=? AND to_email=?",
        (seen, clock.iso(), draft_id, d["subject"], d["body"], d["to_email"]),
    )
    if not done.rowcount:
        raise Refused("The text changed just now. Read it again.")


def good(conn: sqlite3.Connection, draft_id: int) -> str:
    """The last check before sending: the yes is there, it fits every letter, and all gates are open. Empty means go."""
    d = db.one(conn, "SELECT * FROM drafts WHERE id=?", draft_id)
    if not d or d["status"] != "approved" or d["sent_at"]:
        return "It has no yes."
    if d["approved_mark"] != mark(d):
        return "The text is not the one you said yes to."
    return problem(conn, draft_id)


def _in_flight(conn: sqlite3.Connection, draft_id: int) -> bool:
    """The Sender writes its row before the email leaves. From then on nobody may change or repeat this text."""
    has = db.one(conn, "SELECT 1 FROM sqlite_master WHERE name='mail'")
    return bool(has and db.one(conn, "SELECT 1 FROM mail WHERE draft_id=? AND state<>'refused'", draft_id))


@contextmanager
def _together(conn: sqlite3.Connection) -> Iterator[None]:
    """All or nothing. The Sender cannot start this email between the look and the change."""
    if conn.in_transaction:
        yield
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def move(conn: sqlite3.Connection, draft_id: int, to: str) -> None:
    """Takes back a yes (ready), puts aside (parked) or says no (rejected)."""
    if to not in ("ready", "parked", "rejected"):
        raise Refused("This is not possible.")
    with _together(conn):
        if _in_flight(conn, draft_id):
            raise Refused("This email already left, or it may have left.")
        done = conn.execute(
            "UPDATE drafts SET status=?, approved_mark=NULL, approved_at=NULL WHERE id=? AND status IN ('ready','approved','parked','rejected')",
            (to, draft_id),
        )
        if not done.rowcount:
            raise Refused("This text cannot be changed any more.")


def edit(conn: sqlite3.Connection, draft_id: int, subject: str, body: str) -> None:
    """New words always need a new yes."""
    subject, body = " ".join(subject.split()), body.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not subject or not body:
        raise Refused("Write a subject and a text.")
    with _together(conn):
        d = db.one(conn, "SELECT status FROM drafts WHERE id=?", draft_id)
        if not d or d["status"] not in ("ready", "parked", "approved"):
            raise Refused("This text cannot be changed any more.")
        move(conn, draft_id, "ready")
        conn.execute("UPDATE drafts SET subject=?, body=?, audit_json='', why='', made_by='you' WHERE id=?", (subject, body, draft_id))


def readdress(conn: sqlite3.Connection, brand_id: int, to: str) -> int:
    """The person got another address. A first email that waits goes there now, and it needs a new yes. Returns how many. A follow-up
    stays with the address of its first email, and loses its yes too."""
    n = 0
    with _together(conn):
        for d in db.rows(conn, "SELECT id, to_email, status FROM drafts WHERE brand_id=? AND kind='first' AND status IN ('ready','approved','parked')", brand_id):
            if d["to_email"].strip().casefold() == to.strip().casefold() or _in_flight(conn, d["id"]):
                continue
            if d["status"] == "approved":
                move(conn, d["id"], "ready")
            conn.execute("UPDATE drafts SET to_email=? WHERE id=?", (to, d["id"]))
            n += 1
        for d in older(conn, brand_id, to):
            if d["status"] == "approved":
                move(conn, d["id"], "ready")
    return n


def older(conn: sqlite3.Connection, brand_id: int, to: str) -> list[sqlite3.Row]:
    """Follow-ups that wait and still have an older address of this brand."""
    waits = db.rows(conn, "SELECT id, to_email, status FROM drafts WHERE brand_id=? AND kind='followup' AND status IN ('ready','approved')", brand_id)
    return [d for d in waits if exclusions.mailbox(d["to_email"]) != exclusions.mailbox(to) and not _in_flight(conn, d["id"])]


def paused(conn: sqlite3.Connection) -> str:
    """Why all email is stopped, or an empty string."""
    return db.note(conn, "paused")


def pause(conn: sqlite3.Connection, reason: str) -> None:
    db.note(conn, "paused", (reason.strip() or "You pressed stop.")[:300])
    db.step(conn, "Sender", f"All email is stopped. {reason}", "stuck")


def resume(conn: sqlite3.Connection) -> None:
    """Only a button that you press calls this."""
    db.note(conn, "paused", "")
