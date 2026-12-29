"""Small questions about one company that only you can answer: is this website still theirs, is the shop still open, is it one company or two? The app
asks each one time and remembers what you said. Some of them stop all writing to this company until you answered. No command of an AI agent answers one."""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from typing import Any

from . import clock, db

STOPS = ("moved", "dead", "names", "twin")  # before your answer nothing is written to this company
WAITS = "Scout has a question about this company. Open its page and answer it."
ALL = {  # the question, and the words of the two buttons
    "moved": ("The website of {name} now leads to {candidate}. Is that the same company?", "Yes, the same company", "No, somebody else"),
    "dead": ("{context} Is {name} still open?", "Yes, it is open", "No, it closed"),
    "names": ('The website of {name} says: "{context}" {who} stands on your do-not-contact list. Are they the same company?', "Yes, never write to them", "No, another company"),
    "twin": ("{who} is on your list too. Is {name} the same company?", "Yes, the same", "No, two companies"),
    "instagram": ("The website shows the Instagram name @{candidate}. Does it belong to {name}?", "Yes, use it", "No"),
}


def ask(conn: sqlite3.Connection, brand_id: int, kind: str, candidate: str, context: str = "", source: str = "") -> bool:
    """Writes the question down. False when you answered the same one before."""
    if said(conn, brand_id, kind, candidate):
        return False
    conn.execute(
        "INSERT INTO doubts(brand_id,kind,candidate,context,source,at) VALUES (?,?,?,?,?,?) ON CONFLICT(brand_id,kind,candidate) DO UPDATE SET"
        " context=excluded.context, source=excluded.source", (brand_id, kind, candidate, context[:400], source, clock.iso()),
    )  # fmt: skip
    return True


def said(conn: sqlite3.Connection, brand_id: int, kind: str, candidate: str) -> str:
    """yes, no, or nothing when you did not answer this one."""
    return db.scalar(conn, "SELECT answer FROM asks WHERE brand_id=? AND kind=? AND candidate=?", brand_id, kind, candidate) or ""


def remember(conn: sqlite3.Connection, brand_id: int, kind: str, candidate: str, answer: str) -> None:
    conn.execute("INSERT OR REPLACE INTO asks(brand_id,kind,candidate,answer,at) VALUES (?,?,?,?,?)", (brand_id, kind, candidate, answer, clock.iso()))
    conn.execute("DELETE FROM doubts WHERE brand_id=? AND kind=? AND candidate=?", (brand_id, kind, candidate))


def drop(conn: sqlite3.Connection, brand_id: int, *kinds: str) -> None:
    """Scout looked again, so an old doubt without an answer goes. When it is still there, it is asked again."""
    conn.executemany("DELETE FROM doubts WHERE brand_id=? AND kind=?", [(brand_id, k) for k in kinds])


def _who(conn: sqlite3.Connection, d: Mapping[str, Any]) -> str:
    """The other company of this question, as you know it."""
    if d["kind"] == "twin":
        return db.scalar(conn, "SELECT name FROM brands WHERE id=?", int(d["candidate"])) or ""
    return next((x for x in d["candidate"].split("|") if x), "")


def open_for(conn: sqlite3.Connection, brand_id: int) -> list[dict[str, Any]]:
    """The questions about this company that wait for you, each with its words, its page and its two buttons."""
    name, out = db.scalar(conn, "SELECT name FROM brands WHERE id=?", brand_id), []
    for d in db.rows(conn, "SELECT * FROM doubts WHERE brand_id=? ORDER BY id", brand_id):
        words, yes, no = ALL[d["kind"]]
        if d["kind"] == "twin" and not _who(conn, d):  # the other one is gone
            continue
        out.append({"id": d["id"], "say": words.format(name=name, candidate=d["candidate"], context=d["context"], who=_who(conn, d)), "yes": yes, "no": no,
                    "source": d["source"], "stops": d["kind"] in STOPS})  # fmt: skip
    return out


def waits(conn: sqlite3.Connection, brand_id: int) -> str:
    """Why nothing may be written to this company now, or an empty string."""
    return WAITS if any(q["stops"] for q in open_for(conn, brand_id)) else ""


def waiting(conn: sqlite3.Connection) -> set[int]:
    """The companies with an open question, but not those that you decided against."""
    found = db.rows(conn, "SELECT DISTINCT d.brand_id FROM doubts d JOIN brands b ON b.id=d.brand_id WHERE b.status IN ('new','good')")
    return {r[0] for r in found if open_for(conn, r[0])}


def answer(conn: sqlite3.Connection, brand_id: int, doubt_id: int, yes: bool) -> str:
    """Only your two buttons on the page of a brand come here. It says what happened."""
    from . import approval, messages, never, scout  # late, because they ask this file

    d, b = db.one(conn, "SELECT * FROM doubts WHERE id=? AND brand_id=?", doubt_id, brand_id), db.one(conn, "SELECT * FROM brands WHERE id=?", brand_id)
    if not d or not b:
        raise ValueError("This question is gone. Look again.")
    kind, name, who = d["kind"], b["name"], _who(conn, d)
    if kind == "names" and yes:
        never.shut_out(conn, brand_id, "same")
        remember(conn, brand_id, kind, d["candidate"], "yes")
        return f"{name} is on your do-not-contact list now. No email goes there."
    with approval._together(conn):
        remember(conn, brand_id, kind, d["candidate"], "yes" if yes else "no")
        if kind == "moved" and yes:
            scout.moved_to(conn, brand_id, d["source"])
            return f"Saved. The website of {name} is {d['candidate']} now."
        if kind == "dead" and yes:
            conn.execute("UPDATE brands SET scouted_at=NULL, scout_say='', next_try='' WHERE id=?", (brand_id,))
            return f"Saved. {name} is open."
        if kind == "instagram":
            if yes:
                messages.save_names(conn, brand_id, d["candidate"], messages.to(conn, b, "linkedin"))
            return f"Saved. The Instagram name is @{d['candidate']}." if yes else "Saved. This name is not used."
        if closed := {"moved": "The website leads to another company now.", "dead": "It closed."}.get(kind) if not yes else f"The same company as {who}." if kind == "twin" else "":
            conn.execute("UPDATE brands SET status='no', scout_say=? WHERE id=?", (closed, brand_id))
            return f"Saved. {closed} {name} is marked as not a fit, so nobody writes to it."
    return f"Saved. {name} is another company."
