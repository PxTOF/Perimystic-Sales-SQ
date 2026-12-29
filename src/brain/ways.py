"""Other ways to ask one of your common questions. The assistant in a call says a saved answer only when somebody asks exactly the saved question.
Here you give it more wordings of the same question, also in Hindi. An AI may suggest some, and only what you save counts. The answer stays the
same, word for word, and each wording is compared as strictly as the question itself."""

from __future__ import annotations

import re
import sqlite3

import httpx

from . import approval, call, clock, db, exclusions, lanes, memory, profile, replies, rules, teach
from .profile import Profile

MOST = 12  # wordings for one question
MOST_WORDS = 14


def load(conn: sqlite3.Connection) -> dict[str, list[str]]:
    """{your question: its other wordings}. The question is written as memory._same writes it."""
    out: dict[str, list[str]] = {}
    for r in db.rows(conn, "SELECT ask, way FROM answer_ways ORDER BY rowid"):
        out.setdefault(r["ask"], []).append(r["way"])
    return out


def listed(conn: sqlite3.Connection, ask: str) -> list[str]:
    return load(conn).get(memory._same(ask), [])


def _asks(me: Profile) -> set[str]:
    return {memory._same(memory._split(x)[0]) for x in me.faqs}


def _wrong(way: str, ask: str, me: Profile, taken: set[str]) -> str:
    """Why this cannot be a wording of this question, or an empty string."""
    if not 2 <= len(re.findall(r"\w+", way)) <= MOST_WORDS:
        return f"needs 2 to {MOST_WORDS} words"
    if memory._same(way) in taken - {memory._same(ask)}:
        return "belongs to another question already"
    if call.points(way):
        return "asks for a price, a day or a deal, and only you decide that"
    return "names somebody from your do-not-contact list" if exclusions.named_in(way) else ""


def save(conn: sqlite3.Connection, ask: str, typed: str) -> str:
    """Your list for one question takes the place of the old one. Nothing is saved when one line does not fit."""
    me = profile.load()
    if not memory.known(ask, me):
        raise ValueError("Save an answer to this question first.")
    key = memory._same(ask)
    lines = list({memory._same(x): x for x in profile._clean_lines(typed) if memory._same(x) != key}.values())
    if len(lines) > MOST:
        raise ValueError(f"These are {len(lines)} ways to ask. Keep at most {MOST}.")
    taken = _asks(me) | {memory._same(w) for k, some in load(conn).items() if k != key for w in some}
    for x in lines:
        if why := _wrong(x, ask, me, taken):
            raise ValueError(f'Nothing was saved. This line {why}: "{x[:200]}"')
    with approval._together(conn):
        conn.execute("DELETE FROM answer_ways WHERE ask=?", (key,))
        conn.executemany("INSERT INTO answer_ways(ask, way, at) VALUES (?,?,?)", [(key, x, clock.iso()) for x in lines])
    tidy(conn)
    return "Saved. In a call, your answer counts for these words too." if lines else "Now only your own question counts."


def tidy(conn: sqlite3.Connection) -> None:
    """The wordings of a question that you took off your list go too."""
    there = _asks(profile.load())
    for ask in load(conn).keys() - there:
        conn.execute("DELETE FROM answer_ways WHERE ask=?", (ask,))


def suggest(conn: sqlite3.Connection, ask: str, *, http: httpx.BaseTransport | None = None) -> list[str]:
    """New wordings from the AI that you connected. Nothing is saved here. Raises ValueError with plain words."""
    me, there = profile.load(), listed(conn, ask)
    answer = memory.known(ask, me)
    if not answer:
        raise ValueError("Save an answer to this question first.")
    if teach.priced(f"{ask} = {answer}", me) or call._stays_here(f"{ask} {answer}", me):
        raise ValueError("This question or its answer holds something private, so no AI gets it. Write the other ways yourself.")
    try:
        said = lanes.ask("ask_ways", "ask_ways.v1", {"brand_name": me.brand_name or "a small company", "question": lanes.masked(ask), "answer": lanes.masked(answer)}, http=http)
    except lanes.LanesOff:
        raise ValueError("No AI is ready now. You can write other ways to ask yourself.") from None
    found = said.get("ways")
    if lanes.orders(said) or not isinstance(found, list):
        return []
    taken = _asks(me) | {memory._same(w) for some in load(conn).values() for w in some}
    out: dict[str, str] = {}
    for x in found[: 2 * MOST]:
        way = " ".join(lanes._safe(x).split()) if isinstance(x, str) else ""
        fine = way and memory._same(way) not in taken and not _wrong(way, ask, me, taken) and not replies.ORDERS.search(rules.fold(way))
        if fine and not rules.numbers(way) - rules.numbers(ask):
            out.setdefault(memory._same(way), way)
    return list(out.values())[: max(0, MOST - len(there))]
