"""Tell your Brain about your company with a text that you paste, like the page About us of your website. The AI that you connected looks for answers in it, and
code keeps only an answer whose exact proof stands in your text. Each one waits for your Save. The text itself is not kept."""

from __future__ import annotations

import re
import sqlite3
from dataclasses import replace
from typing import Any

import httpx

from . import after, approval, call, clock, db, exclusions, lanes, memory, onboard, profile, replies, rules, teach
from .profile import Profile

MOST_TEXT = 60_000  # letters of one paste
PART = 6000
MOST_ANSWER = 600
# Your prices, names, rules and links are not here. You type these yourself.
BOXES = ("sells", "service_area", "languages", "offer", "target_client", "skip_clients", "problem", "why_us", "proof", "objections", "faqs")
PAIRS = ("objections", "faqs")
OF = {b.name: q for q in teach.QUESTIONS for b in q.boxes if b.name in BOXES}
NO_AI = "No AI is connected that may read this. Pick one on Connect your brain first, or answer the questions yourself."


def goes_to() -> str:
    """Who gets the text when you press the button, or an empty string when nobody can."""
    return " or to ".join(call.readers("teach_facts"))


def _parts(text: str, me: Profile) -> tuple[list[str], int]:
    """(the text in parts for the AI, how many sentences stay on this Mac). A sentence with a name of your do-not-contact list, a number of your
    price range or orders for an AI is left out."""
    parts, held, kept = [], "", 0
    for piece in (" ".join(x.split()) for x in re.split(r"(?<=[.!?])\s+|\n+", text)):
        if not re.search(r"\w", piece):
            continue
        if call._stays_here(piece, me) or replies.ORDERS.search(rules.fold(piece)):
            kept += 1
            continue
        for one in (piece[n : n + PART] for n in range(0, len(piece), PART)):
            if held and len(held) + len(one) >= PART:
                parts.append(held)
                held = ""
            held = f"{held}\n{lanes.masked(one)}".strip()
    return parts + ([held] if held else []), kept


def _good(x: Any, part: str, me: Profile, listed: list[dict[str, str]]) -> tuple[str, str, str] | None:
    """(box, answer, proof), or None when the proof does not stand in the text, when it says more than its proof, when it
    holds a name or an address that is not in the text, or when you have it already."""
    if not isinstance(x, dict) or x.get("box") not in BOXES or not isinstance(x.get("text"), str) or not isinstance(x.get("quote"), str):
        return None
    box, text, quote = x["box"], call._clean(x["text"]), " ".join(lanes._safe(x["quote"]).split())
    flat = " ".join(after._flat(quote))
    if not text or len(text) > MOST_ANSWER or len(flat.split()) < 2 or f" {flat} " not in f" {' '.join(after._flat(part))} ":
        return None
    if rules.numbers(text) - rules.numbers(quote) or replies.ORDERS.search(rules.fold(text)) or exclusions.named_in(text, listed):
        return None
    if box in PAIRS:
        ask, answer = memory._split(text)
        if not ask or not answer or teach.priced(text, me) or call.points(text) or memory.known(ask, me):
            return None
        text = f"{ask} = {answer}"
    elif rules.money(text, replace(me, price_words=[])):
        return None
    # Another language has other names for a place and a language, so there only an address counts.
    if after.strange(text, {*after._flat(part), *after._flat(f"{me.brand_name} {me.owner_name}")}, names=box not in ("languages", "service_area")):
        return None
    there = getattr(me, box)
    same = memory._same(text)
    return None if same in ([memory._same(y) for y in there] if isinstance(there, list) else [memory._same(there)]) else (box, text, quote)


def read(conn: sqlite3.Connection, text: str, *, http: httpx.BaseTransport | None = None) -> str:
    """Asks the AI and keeps what stands the checks as proposals. Only your own button does this. Raises ValueError with plain words."""
    if why := refused(text):
        raise ValueError(why)
    me, listed = profile.load(), exclusions.read()
    parts, kept = _parts(text, me)
    if not parts:
        raise ValueError("Each sentence of this text names something private, so no AI reads it.")
    boxes = "\n".join(f"- {name}: {OF[name].ask}" for name in BOXES)
    found: dict[tuple[str, str], tuple[str, str, str]] = {}
    smelled = False
    for part in parts:
        try:
            said = lanes.ask("teach_facts", "teach_facts.v1", {"owner_name": me.owner_name or "the owner", "brand_name": me.brand_name or "a small company", "boxes": boxes, "text": part}, http=http)
        except lanes.LanesOff:
            raise ValueError("No AI is ready now, so nobody read your text. Try again later, or answer the questions yourself.") from None
        if lanes.orders(said):
            smelled = True
            continue
        some = said.get("answers")
        for x in some[:20] if isinstance(some, list) else []:
            if one := _good(x, part, me, listed):
                found.setdefault((one[0], memory._same(one[1])), one)
    with approval._together(conn):
        there = {(r["box"], memory._same(r["text"])) for r in db.rows(conn, "SELECT box, text FROM teach_ideas")}
        new = [(*one, clock.iso()) for key, one in found.items() if key not in there]
        conn.executemany("INSERT INTO teach_ideas(box, text, quote, at) VALUES (?,?,?,?)", new)
    n = len(new)
    out = f"{n} answer{' was' if n == 1 else 's were'} found in your text. Read {'it' if n == 1 else 'each one'} on Ask your Brain. Nothing is saved before you press Save." if n else "Nothing new was found in your text."
    out += " One part of the text may hold orders for an AI, so it was left out." if smelled else ""
    return out + (f" {kept} sentence{'' if kept == 1 else 's'} stayed on this Mac, because of a private name, a private number or orders for an AI." if kept else "")


def refused(text: str) -> str:
    """Why this text cannot be read, or an empty string."""
    if len(re.findall(r"\w+", text)) < 5:
        return "Paste a text about your company first."
    if len(text) > MOST_TEXT:
        return f"This text is too long. Paste at most {MOST_TEXT:,} letters at once."
    return "" if goes_to() else NO_AI


def listed(conn: sqlite3.Connection, me: Profile) -> list[dict[str, Any]]:
    """The proposals that wait for you. `old` is the answer that a Save takes away. A list only gets one more line."""
    out = []
    for r in db.rows(conn, "SELECT * FROM teach_ideas ORDER BY id"):
        if r["box"] in OF:
            old = "" if r["box"] in profile.LINES else teach._given(me, r["box"])
            out.append({"id": r["id"], "short": OF[r["box"]].short, "ask": OF[r["box"]].ask, "text": r["text"], "quote": r["quote"], "old": old, "adds": r["box"] in profile.LINES, "was": onboard.shown({"old": old})})
    return out


def save(conn: sqlite3.Connection, idea_id: int, text: str, was: str = "") -> str:
    """Your Save for one proposal, with the words that stand in the box now. It goes the same way as an answer that you type."""
    r = db.one(conn, "SELECT * FROM teach_ideas WHERE id=?", idea_id)
    if not r or r["box"] not in OF:
        raise ValueError("This proposal is gone.")
    box, text = r["box"], text.replace("\r\n", "\n").strip()
    if not re.search(r"\w", text):
        raise ValueError("Write the answer first, or press No.")
    with onboard._LOCK:
        me = profile.load()
        if box in profile.LINES:
            line, there = " ".join(text.split()), getattr(me, box)
            ask, answer = memory._split(line)
            if box in PAIRS and not (ask and answer):
                raise ValueError("Write it as one line: what they say, then = and your answer.")
            if box in PAIRS and any(memory._same(memory._split(x)[0]) == memory._same(ask) for x in there):
                raise ValueError("You have an answer to this already. Change it on the page of the question, or press No here.")
            if len(there) >= onboard.MOST_LINES:
                raise ValueError(f"This list is full. It holds {onboard.MOST_LINES} lines.")
            text = "\n".join([*there, line] if line not in there else there)
        elif was != onboard.shown({"old": teach._given(me, box)}):
            raise ValueError("Your answer to this question changed since you opened the page. Look at it again.")
        teach.take(conn, OF[box].name, {box: text})
        conn.execute("DELETE FROM teach_ideas WHERE id=?", (idea_id,))
    return f"Saved under {OF[box].short}."


def drop(conn: sqlite3.Connection, idea_id: int = 0) -> str:
    """Your No to one proposal, or to all of them."""
    conn.execute("DELETE FROM teach_ideas WHERE id=?1 OR ?1=0", (idea_id,))
    return "Put away. Nothing was saved." if idea_id else "All proposals are gone. Nothing was saved."
