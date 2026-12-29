"""Messages for Instagram and LinkedIn. The Writer drafts one, you say yes to the exact text, you copy it and you send it yourself.
Nothing here opens Instagram or LinkedIn, and nothing here sends. The messages have their own table, so the Sender never sees them."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from typing import Any
from urllib.parse import unquote

import httpx

from . import approval, asks, auditor, clock, db, exclusions, lanes, near, ownwords, profile, replies, rules, size, writer
from .approval import Refused
from .profile import Meet, Profile
from .wording import FINE, SHORT_CALL, uses
from .wording import content as _content
from .wording import flat as _flat
from .wording import names as _names
from .wording import without_own as _without_own
from .wording import words as _words

CHANNELS = {"instagram": "Instagram", "linkedin": "LinkedIn"}
FEWEST_WORDS, MOST_WORDS = 25, 80  # of a message on Instagram
MOST_LETTERS = 300  # of a note on LinkedIn
MOST_ASK = 20  # words in the question at the end
REPEAT_DAYS = 90  # so long the words of a first email count for the emails to other companies
GAP_DAYS = 4  # between an email and a message, or between two messages, to one company
UNREAD = "An AI agent wrote answers for your Brain. Read them on the page Ask your Brain first."
MISSING = {"instagram": "Add the Instagram name of this brand.", "linkedin": "Add the LinkedIn profile name of the person."}
NO_LINK = "Waiting: add your booking link in Meet options."
LIKE_ANOTHER = "This is nearly the same as another message. Use another fact and other words."
LIKE_THE_EMAIL = "This repeats the email to this brand. Use another fact and other words."

# The rules for a message -----------------------------------------------------------------------------------------------

_LETTER = re.compile(
    r"\A\W*(?:dear|greetings|to whom|good (?:morning|afternoon|evening|day)|sir|madam)\b|\A[^\n]{0,30}\b(?:hi|hello|hey)\b[^\n.!?]{0,60}[,!:]?[ \t]*\n"
    r"|(?:^|\n)[ \t]*(?:subject|re)[ \t]*:",
    re.I,
)
_SIGN_OFF = re.compile(
    r"(?:^|[\n.!?])\s*(?:(?:(?:with )?(?:my )?(?:best|kind|kindest|warm|warmest|many) )?(?:regards|wishes)|sincerely|yours(?: (?:truly|faithfully|sincerely))?"
    r"|best|cheers|thanks|thank you|many thanks)[,.!]?[ \t]*(?:\n[^\n]{0,60}){0,5}\s*\Z",
    re.I,
)
_GIFT = re.compile(r"\b(?:gifts?|presents?|goodies) (?:for|to) you\b|\bgive ?aways?\b", re.I)
_CALL = re.compile(rf"\b{writer._A_CALL}", re.I)
_A_WAY_OUT = re.compile(r"\bif (?:this|that|it) is not (?:right |a fit )?for you, (?:this|that|it) is (?:fine|ok|okay|good)\b", re.I)  # it agrees to nothing
_WEEKDAY = re.compile(r"\b(?:mon|tues|wednes|thurs|fri|satur|sun)days?\b", re.I)


def _angle(text: str, brand: Mapping[str, Any], me: Profile) -> frozenset[str]:
    """What makes this message special: its words without your offer, your question and all names."""
    return _content(_without_own(text, me), _content(f"{me.offer} {me.call_to_action} {SHORT_CALL} {me.owner_name} {me.brand_name} {_names(brand)}"))


def _like_another(conn: sqlite3.Connection, brand: Mapping[str, Any], channel: str, body: str, me: Profile, m: Mapping[str, Any] | None = None,
                  angles: dict[int, frozenset[str]] | None = None) -> bool:  # fmt: skip
    """Is it nearly the same as a message to another brand, or as an older one to this person? Of two that wait, the older one goes first.
    `angles` remembers the other messages while one page is made."""
    angles = {} if angles is None else angles
    mine, (n, waiting) = _angle(body, brand, me), (m["id"], m["status"] == "ready") if m else (10**15, True)
    names = _content(_names(brand))
    for o in db.rows(
        conn, "SELECT m.id, m.body, b.name, b.contact_name FROM messages m JOIN brands b ON b.id=m.brand_id WHERE m.body<>'' AND m.id<>?1"
        " AND (m.brand_id<>?2 OR m.channel=?3) AND (m.status IN ('approved','sent') OR ?4 AND m.status='ready' AND m.id<?1)",
        n, brand["id"], channel, waiting,
    ):  # fmt: skip
        if o["id"] not in angles:
            angles[o["id"]] = _angle(o["body"], o, me)
        ours, theirs = mine - _content(_names(o)), angles[o["id"]] - names
        same, least = len(ours & theirs), min(len(ours), len(theirs))
        if same and (same >= 0.6 * len(ours | theirs) or least >= 2 and same >= 0.8 * least):  # a few more words make no new angle
            return True
    return False


def _runs(text: str, brand: Mapping[str, Any], me: Profile) -> set[tuple[str, ...]]:
    """Each row of six words, but never over a name or over one of your own sentences."""
    text = _without_own(text, me)
    people = {n for full in (me.owner_name, brand["contact_name"]) for n in (full, full.partition(" ")[0])}  # a greeting has only the first name
    for name in sorted({*people, me.brand_name, brand["name"]} - {""}, key=len, reverse=True):
        text = re.sub(rf"(?<!\w){re.escape(_flat(name))}(?!\w)", " | ", text, flags=re.I)
    return {tuple(w[n : n + 6]) for part in text.split("|") if (w := _words(part)) for n in range(len(w) - 5)}


def _like_the_email(conn: sqlite3.Connection, brand: Mapping[str, Any], body: str, me: Profile) -> bool:
    mine, runs = _angle(body, brand, me), _runs(body, brand, me)
    for d in db.rows(
        conn, "SELECT subject, body FROM drafts WHERE brand_id=? AND kind<>'reply' AND status IN ('ready','approved','parked','sent')", brand["id"]
    ):  # fmt: skip
        email = f"{d['subject']}\n{d['body']}"
        if mine and len(mine & _angle(email, brand, me)) >= 0.7 * len(mine) or runs & _runs(email, brand, me):
            return True
    return False


def email_like_another(conn: sqlite3.Connection, brand: Mapping[str, Any], me: Profile) -> Callable[[str], bool]:
    """Asks if the text of a first email says nearly the same as one to another company, waiting or sent in the last months."""
    names, others = _content(_names(brand)), db.rows(
        conn, "SELECT d.body, d.status, coalesce(d.sent_at, d.created_at) AS at, b.name, b.contact_name FROM drafts d JOIN brands b ON b.id=d.brand_id"
        " WHERE d.kind='first' AND d.brand_id<>? AND d.status IN ('ready','approved','sent') ORDER BY d.id DESC LIMIT 400", brand["id"],
    )  # fmt: skip
    angles = [(_content(_names(o)), _angle(o["body"], o, me)) for o in others if o["status"] != "sent" or clock.days_since(o["at"]) < REPEAT_DAYS]

    def like(body: str) -> bool:
        mine = _angle(body, brand, me)
        return any((same := len((ours := mine - own) & (theirs := angle - names))) and same >= 0.6 * len(ours | theirs) for own, angle in angles)

    return like


def _names_a_time(text: str) -> bool:
    text = rules.fold(text)
    return bool(writer._AGREED.search(text) or _WEEKDAY.search(text))


def _own_ask(me: Profile) -> str:
    """Your question from Set up, when it is one short question without a link, a price, a day or a clock time. Else nothing."""
    ask = writer._tidy(me.call_to_action).strip()
    bad = ask.count("?") > 1 or rules.count(ask) > MOST_ASK or _names_a_time(ask) or rules.money(ask, _strict(me)) or rules.links(ask, _strict(me))
    return "" if bad else ask


def question(me: Profile) -> str:
    """The one question at the end of a message."""
    return _own_ask(me) or SHORT_CALL


def _ask_wrong(body: str, me: Profile) -> str:
    """Why the question is not right. There is one: your own next step, or a short call without a time."""
    text, own = _flat(body), _flat(_own_ask(me))
    if own and own.casefold() in text.casefold():
        rest = re.sub(re.escape(own), " ", text, count=1, flags=re.I)
        return "Ask only one question." if re.search(r"[?\u061f]", rest) else ""
    asks = re.findall(r"[^.!?\u061f\n]*[?\u061f]+", text)
    if len(asks) != 1:
        return f"There are {len(asks)} questions. Ask one: \"{question(me)}\"" if asks else f'Ask one short question at the end: "{question(me)}"'
    if rules.count(asks[0]) > MOST_ASK:
        return f"The question is long. Use at most {MOST_ASK} words."
    if not _CALL.search(asks[0]):
        return f'Ask only for your own next step or for a short call: "{question(me)}"'
    return ""


def _time_wrong(body: str, me: Profile) -> str:
    own = _own_ask(me)
    rest = re.sub(re.escape(_flat(own)), " ", _flat(body), flags=re.I) if own else _flat(body)
    for said in re.split(r"(?<=[.!?])\s+", rest):
        if _CALL.search(said) and (_names_a_time(said) or writer._FIXED.search(said)):
            return "Do not name a day or a time for a call. You agree a time yourself, later."
    return ""


def _without_names(text: str, brand: Mapping[str, Any], me: Profile) -> str:
    """A person can be called June, and a brand Friday Studio. A first name alone counts only where somebody is spoken to or named."""
    for name in filter(None, map(_flat, (me.brand_name, me.owner_name, brand["name"], brand["contact_name"]))):
        text = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", " | ", text, flags=re.I)
    for first in filter(None, (_flat(x).partition(" ")[0].strip(",.") for x in (me.owner_name, brand["contact_name"]))):
        text = re.sub(rf"\b(?:hi|hello|hey|i am|i'm|name is),? {re.escape(first)}\b|\b{re.escape(first)}(?=,|'s\b)", " | ", text, flags=re.I)
    return text


def _fixed_wrong(body: str, me: Profile, brand: Mapping[str, Any], facts: Sequence[str]) -> str:
    """A day, a time, a promise or a deal anywhere in the message. Your own sentences may hold one, and so may a sentence about a saved fact
    that holds the same words. So "you are open every Sunday" can stay, and "Sunday suits me" cannot."""
    run = lambda text: f" {' '.join(_words(text))} "
    for said in re.split(r"(?<=[.!?])\s+", _without_names(_A_WAY_OUT.sub(" | ", _without_own(body, me)), brand, me)):
        for found in (m[0] for rx in (writer._FIXED, writer._AGREED) for m in rx.finditer(said)):
            if not any(run(found) in run(f) and (uses(said, f, brand, me) or run(said) in run(f)) for f in facts):
                return f'This fixes a day, a promise or a deal: "{found}". Take it out. Only you decide this, later.'
    return ""


def _strict(me: Profile) -> Profile:
    """No price sentence and no link of yours goes into a message."""
    return replace(me, price_words=[], website="", social_links=[], meet=Meet(), accounts=[])


def _ends_with_name(body: str, me: Profile) -> bool:
    names = {me.owner_name, me.owner_name.partition(" ")[0], me.brand_name, *me.closing.splitlines()} - {""}
    return any(re.search(rf"[.!?,\n]\s*{re.escape(rules.fold(n).strip())}[.!]?\s*\Z", rules.fold(body), re.I) for n in names if n.strip())


def _length_wrong(channel: str, body: str) -> str:
    if channel == "linkedin":
        letters = len(body.encode("utf-16-le", "replace")) // 2  # an emoji counts as two there
        return f"The note has {letters} letters. Use {MOST_LETTERS} or fewer." if letters > MOST_LETTERS else ""
    words = rules.count(body)
    return f"The message has {words} words. Use {MOST_WORDS} or fewer." if words > MOST_WORDS else ""


def _short_wrong(channel: str, body: str) -> str:
    words = rules.count(body)
    return f"The message has {words} words. {FEWEST_WORDS} or more sound better." if channel == "instagram" and words < FEWEST_WORDS else ""


def check(channel: str, body: str, me: Profile, brand: Mapping[str, Any], facts: Sequence[str]) -> list[dict[str, Any]]:
    """One row for each rule, like rules.check. `facts` are the saved facts of this brand."""
    body, row = (body or "").replace("\r\n", "\n"), rules._row
    if len(body) > rules.MOST_LETTERS:
        return [row("Length", "The message is too long.")]
    linked, gift = rules.links(body, _strict(me)), _GIFT.search(rules.fold(body))
    mail = "This looks like an email. Take out the greeting line and the subject." if _LETTER.search(body) else (
        "This ends like an email. Take out the last greeting and the name." if _SIGN_OFF.search(body) or _ends_with_name(body, me) else "")  # fmt: skip
    own = (brand["name"], brand["contact_name"], *facts)
    return [
        row("Text", "" if body.strip() else "The message is empty."),
        row("Length", _length_wrong(channel, body)),
        row("Not too short", _short_wrong(channel, body), hard=False),
        row("Not like an email", mail),
        row("One saved fact", "" if any(uses(body, f, brand, me) for f in facts) else "Use one saved fact about this brand."),
        row("One short question", _ask_wrong(body, me)),
        row("No day and no time", _time_wrong(body, me) or _fixed_wrong(body, me, brand, facts)),
        *(r for r in rules._both(body, _strict(me)) if r["label"] != "No strange link"),
        row("No gift", f'This looks like a gift: "{gift[0]}". Take it out.' if gift else ""),
        row("No link", f'No link may stand in a message: "{linked[0][:80]}".' if linked else ""),
        *rules.loud(body, me, own), *rules.invented(body, me, own),
        rules._easy(body, me)[0],
    ]


def _hard(rows: Sequence[Mapping[str, Any]]) -> list[str]:
    return [r["why"] for r in rows if r["hard"] and not r["ok"]]


# Who gets it, and what stops it ------------------------------------------------------------------------------------------


def _brand(conn: sqlite3.Connection, brand_id: int) -> sqlite3.Row:
    if not (b := db.one(conn, "SELECT * FROM brands WHERE id=?", brand_id)):
        raise ValueError("This brand is gone.")
    return b


def _channel(channel: str) -> str:
    if channel not in CHANNELS:
        raise ValueError("Pick Instagram or LinkedIn.")
    return channel


def to(conn: sqlite3.Connection, b: Mapping[str, Any], channel: str) -> str:
    """The Instagram name of the brand, or the LinkedIn profile name of the person. Empty when nobody saved one."""
    if channel == "instagram":
        return b["instagram"]
    return db.scalar(conn, "SELECT name FROM linkedin WHERE brand_id=?", b["id"]) or ""


def asked(conn: sqlite3.Connection) -> dict[str, Any]:
    """What each check needs and what is the same for all brands: the do-not-contact list, or why it cannot be read, and if answers of an
    agent wait for you. A page with many rows asks this one time and hands it on. `angles` is for _like_another."""
    try:
        listed: Any = exclusions.read()
    except ValueError as broken:
        listed = broken
    return {"listed": listed, "unread": bool(approval.to_read(conn)), "angles": {}}


def _listed(b: Mapping[str, Any], names: Sequence[str], listed: Any) -> bool:
    """Is this brand, or one of these profile names, on the do-not-contact list? A list that cannot be read is raised."""
    if isinstance(listed, ValueError):
        raise listed
    return bool(exclusions.hit(dict(b), listed=listed)) or any(
        exclusions.hit({"name": n, "contact_name": n}, listed=listed) or exclusions.named_in(n, listed) for n in names if n
    )


def _stops(conn: sqlite3.Connection, b: Mapping[str, Any], me: Profile, name: str = "", now: Mapping[str, Any] | None = None) -> str:
    """What stops every word to this brand: the list, your no, or answers of an agent that you did not read."""
    now = now or asked(conn)
    if missing := me.missing():
        return f"Set up is not finished: {', '.join(missing)}."
    if now["unread"]:
        return UNREAD
    if b["status"] == "stopped" or _listed(b, [name], now["listed"]):
        return "This brand is on your do-not-contact list or was stopped."
    if near.question(conn, b, now["listed"]):
        return near.WAITS
    if waiting := asks.waits(conn, b["id"]):
        return waiting
    return "You said that this brand is not a fit." if b["status"] == "no" else ""


def _twin(conn: sqlite3.Connection, brand_id: int, insta: str) -> str:
    """Why this Instagram name may get no message, when another brand on your list has the same one. One account gets no second message and
    no word after a stop, also when it stands on your list two times."""
    for o in db.rows(conn, "SELECT id, name, status FROM brands WHERE instagram=? AND instagram<>'' AND id<>? ORDER BY id", insta, brand_id):
        why = "is stopped" if o["status"] == "stopped" else "wrote back" if db.wrote_back(conn, o["id"]) else (
            "got a message there, or may have got one" if taken(conn, o["id"], "instagram") in ("sent", "maybe") else "")  # fmt: skip
        if why:
            return f"{o['name']} has the same Instagram name and {why}. So no message goes there."
    return ""


def waits(conn: sqlite3.Connection, b: Mapping[str, Any], channel: str, me: Profile, now: Mapping[str, Any] | None = None) -> list[str]:
    """What is still missing before a message may be written here. Empty means that the Writer may start. `now` comes from asked."""
    try:
        name = to(conn, b, channel)
        if stop := _stops(conn, b, me, name, now):
            return [stop]
    except ValueError as broken:  # the list cannot be read, so nothing is written
        return [str(broken)]
    if db.wrote_back(conn, b["id"]):
        return ["This brand wrote back. Answer by hand."]
    if channel == "instagram" and (twin := _twin(conn, b["id"], name)):
        return [twin]
    out = [] if b["status"] == "good" else ["Mark it as a good fit."]
    out += [] if name else [MISSING[channel]]
    out += [] if writer._facts(conn, b["id"]) else ["Add one fact about the brand."]
    return out + size.waits(conn, b["id"], me)


def too_soon(conn: sqlite3.Connection, brand_id: int, channel: str) -> str:
    """Why a message has to wait a few days: one company does not hear from you in two places at once. Your own click says go on, and it counts for
    these days. `channel` is instagram, linkedin or email."""
    recent = lambda at: bool(at) and clock.days_since(at) < GAP_DAYS
    if recent(db.scalar(conn, "SELECT at FROM asks WHERE brand_id=? AND kind='soon' AND candidate=?", brand_id, channel)):
        return ""
    if channel != "email" and any(d["status"] == "approved" or recent(d["sent_at"]) for d in db.rows(
            conn, "SELECT status, sent_at FROM drafts WHERE brand_id=? AND kind<>'reply' AND status IN ('approved','sent')", brand_id)):  # fmt: skip
        return f"This brand gets or got an email in these days. Wait {GAP_DAYS} days, so it does not hear from you in two places at once."
    for m in db.rows(conn, "SELECT channel, sent_at FROM messages WHERE brand_id=? AND channel<>? AND status='sent'", brand_id, channel):
        if recent(m["sent_at"]):
            return f"This brand got a message on {CHANNELS[m['channel']]} in these days. Wait {GAP_DAYS} days, so it does not hear from you in two places at once."
    return ""


def go_on(conn: sqlite3.Connection, brand_id: int, channel: str) -> None:
    """Your click: write now, also when it is soon after the last one."""
    asks.remember(conn, brand_id, "soon", channel if channel == "email" else _channel(channel), "yes")


STOPPED = "messages_stopped"  # the note with the time when you stopped all messages
STOP_SAYS = "You stopped all messages for Instagram and LinkedIn. Open them again in Messages."


def stop_all(conn: sqlite3.Connection, on: bool) -> None:
    """One switch for all messages, like the one for email. Nothing is written and nothing can be copied while it is on."""
    db.note(conn, STOPPED, clock.iso() if on else "")


def _today_full(conn: sqlite3.Connection, channel: str, me: Profile) -> str:
    n = int(db.scalar(conn, "SELECT count(*) FROM messages WHERE channel=? AND status='sent' AND substr(sent_at,1,10)=?", channel, clock.today()) or 0)
    return f"You sent {n} message{'' if n == 1 else 's'} on {CHANNELS[channel]} today. That is your limit for one day, so copy this one tomorrow." if n >= me.messages_per_day else ""


def not_now(conn: sqlite3.Connection, m: Mapping[str, Any], me: Profile) -> str:
    """Why a message with your yes gets no Copy button in this moment. The yes stays."""
    return (STOP_SAYS if db.note(conn, STOPPED) else "") or too_soon(conn, m["brand_id"], m["channel"]) or _today_full(conn, m["channel"], me)


def taken(conn: sqlite3.Connection, brand_id: int, channel: str) -> str:
    """'waits' when a message is there that did not go out yet, 'sent' after one went out, 'maybe' when one with your yes was stopped and you
    never said if you sent it, or nothing."""
    found = {r[0] for r in db.rows(conn, "SELECT DISTINCT CASE WHEN status='blocked' AND approved_mark IS NOT NULL THEN 'maybe' ELSE status END"
                                         " FROM messages WHERE brand_id=? AND channel=?", brand_id, channel)}  # fmt: skip
    return "waits" if found & {"ready", "approved"} else next((x for x in ("sent", "maybe") if x in found), "")


def save_names(conn: sqlite3.Connection, brand_id: int, instagram: str, linkedin: str) -> None:
    """Your own words for both. When a name changes, a yes for the old one does not count any more."""
    b = _brand(conn, brand_id)
    insta = exclusions.handle(instagram or "")
    if (instagram or "").strip() and not insta:
        raise ValueError("The Instagram name is not right. Write it like @fakebrand, or leave it empty.")
    person = " ".join((linkedin or "").split())
    if found := re.search(r"linkedin\.com/(?:in|company)/([^/?#\s]+)", person, re.I):
        person = unquote(found[1])
    if len(person) > 120 or re.search(r"[<>@/\\\"]|\w\.\w{2,}\.\w{2,}", person) or person and not re.search(r"\w", person) or any(
        not c.isprintable() and c not in "\u200c\u200d" for c in person  # the joiners stand in names of some languages, and J.R.R. in others
    ):
        raise ValueError("Write the LinkedIn name as it stands on the profile, like Mira Sample, or leave it empty.")
    new = {"instagram": insta, "linkedin": person}
    old = {c: to(conn, b, c) for c in CHANNELS}
    if any(v and v != old[k] for k, v in new.items()) and _listed(dict(b) | {"instagram": insta}, [person], exclusions.read()):
        raise ValueError("This is on your do-not-contact list. Nothing was saved.")
    if insta and insta != old["instagram"] and (other := db.scalar(conn, "SELECT name FROM brands WHERE instagram=? AND id<>?", insta, brand_id)):
        raise ValueError(f"This Instagram name is already on your list for {other}. Nothing was saved.")
    with approval._together(conn):
        conn.execute("UPDATE brands SET instagram=? WHERE id=?", (insta, brand_id))
        conn.execute("DELETE FROM linkedin WHERE brand_id=?", (brand_id,))
        if person:
            conn.execute("INSERT INTO linkedin(brand_id,name,at) VALUES (?,?,?)", (brand_id, person, clock.iso()))
        for channel, name in new.items():
            where = (brand_id, channel, name)
            conn.execute("UPDATE messages SET status='ready', approved_mark=NULL, approved_at=NULL WHERE brand_id=? AND channel=? AND to_name<>?"
                         " AND status='approved'", where)  # fmt: skip
            conn.execute("UPDATE messages SET to_name=?3 WHERE brand_id=?1 AND channel=?2 AND to_name<>?3 AND status IN ('ready','rejected')", where)


def stop(conn: sqlite3.Connection, brand_id: int, why: str) -> int:
    """Blocks every message to this brand that did not go out, also one with a yes. Returns how many. The mark of a yes stays, because you may
    have sent that one already. It gives no Copy button any more."""
    return conn.execute("UPDATE messages SET status='blocked', why=? WHERE brand_id=? AND status IN ('ready','approved')", (why, brand_id)).rowcount


def stop_listed(conn: sqlite3.Connection, listed: list[dict[str, str]]) -> int:
    """The same for every brand and every profile name on the do-not-contact list."""
    n = 0
    for b in db.rows(conn, "SELECT * FROM brands WHERE id IN (SELECT brand_id FROM messages WHERE status IN ('ready','approved'))"):
        name = to(conn, b, "linkedin")
        if b["status"] == "stopped" or exclusions.hit(dict(b), listed=listed) or name and (
            exclusions.hit({"name": name, "contact_name": name}, listed=listed) or exclusions.named_in(name, listed)
        ):  # fmt: skip
            n += stop(conn, b["id"], "On the do-not-contact list.")
    return n


def forget(conn: sqlite3.Connection, brand_id: int) -> None:
    """Deletes the words about a person. Of a message that went out, or that had your yes and may have gone out, only the brand, the channel and
    the day stay, so nobody gets a second one."""
    conn.execute("DELETE FROM messages WHERE brand_id=? AND status<>'sent' AND approved_mark IS NULL", (brand_id,))
    conn.execute("UPDATE messages SET status='blocked' WHERE brand_id=? AND status='approved'", (brand_id,))
    conn.execute("UPDATE messages SET to_name='', body='', why='', audit_json='', fact_ids='[]', approved_mark='deleted' WHERE brand_id=?", (brand_id,))
    conn.execute("DELETE FROM linkedin WHERE brand_id=?", (brand_id,))


# The Writer ------------------------------------------------------------------------------------------------------------


def _wrong(conn: sqlite3.Connection, b: Mapping[str, Any], channel: str, body: str, facts: Sequence[Mapping[str, Any]], me: Profile) -> list[str]:
    """Every hard point of a new draft, in words that also help an AI. They never say who is on the do-not-contact list."""
    out = _hard(check(channel, body, me, b, [f["text"] for f in facts]))
    if len(body) > rules.MOST_LETTERS:
        return out
    out += [why for why in [_short_wrong(channel, body)] if why]
    out += [writer.NO_NAMES] if exclusions.named_in(body) else []
    out += [LIKE_THE_EMAIL] if _like_the_email(conn, b, body, me) else []
    return out + ([LIKE_ANOTHER] if _like_another(conn, b, channel, body, me) else [])


def _fresh_first(conn: sqlite3.Connection, b: Mapping[str, Any], facts: Sequence[Mapping[str, Any]], me: Profile) -> list[Mapping[str, Any]]:
    """Facts that no other text to this brand used come first."""
    said = "\n".join(r[0] for r in db.rows(
        conn, "SELECT body FROM drafts WHERE brand_id=?1 AND kind<>'reply' UNION ALL SELECT body FROM messages WHERE brand_id=?1", b["id"]))  # fmt: skip
    return sorted((f for f in facts if f["kind"] != "rating"), key=lambda f: (uses(said, f["text"], b, me), writer._rank(f)))


def simple(
    conn: sqlite3.Connection, b: Mapping[str, Any], channel: str, facts: Sequence[Mapping[str, Any]], me: Profile
) -> tuple[str, list[int]]:  # fmt: skip
    """(text, ids of the facts) made without an AI, from your own words and one fact. When one fact gives no good text, the next one is tried."""
    first = (writer._line(b["contact_name"]).split() or [""])[0].strip(",.")
    hi, name, bad = f"Hi {first}, " if first else "Hi, ", writer._line(b["name"]), ""
    who, offer = f"I am {writer._line(me.owner_name)} from {writer._line(me.brand_name)}.", writer._first_sentence(me.offer)
    why, fine = writer._first_sentence(me.why_us), FINE
    if channel == "instagram":
        shapes = [[who, offer], [who, offer, why], [who, offer, fine], [who, offer, why, fine], [who, fine], [who, why, fine], [offer]]
    else:
        shapes = [[who, offer], [offer], [who], []]
    for fact in _fresh_first(conn, b, facts, me):
        for shape in shapes:
            said = f"{hi}I read this about {name}: {writer._sentence(fact['text'])}"
            text = " ".join(x for x in (said, *shape, question(me)) if x)
            if not (wrong := _wrong(conn, b, channel, text, facts, me)):
                return text, [int(fact["id"])]
            bad = bad or wrong[0]
    raise ValueError(f"The Writer found no good message with the facts of this brand. {bad} You can add one more short fact.")


def _size_words(channel: str) -> str:
    if channel == "linkedin":
        return f"at most {MOST_LETTERS} letters in all, with the spaces counted in. That is about 40 words."
    return f"{FEWEST_WORDS} to {MOST_WORDS} words."


def values(conn: sqlite3.Connection, b: Mapping[str, Any], channel: str, facts: Sequence[Mapping[str, Any]], me: Profile) -> dict[str, Any]:
    """What an AI gets to see to write a message."""
    email = db.one(conn, "SELECT body FROM drafts WHERE brand_id=? AND kind='first' AND status IN ('ready','approved','parked','sent') ORDER BY id DESC LIMIT 1", b["id"])
    return {
        "brand_name": me.brand_name, "owner_name": me.owner_name, "channel": CHANNELS[channel], "channel_key": channel, "sells": me.sold, "offer": me.offer,
        "problem": me.problem or "not known", "why_us": me.why_us or "not known", "voice": me.voice, "question": question(me), "size": _size_words(channel),
        "rules": "\n".join(f"- {r}" for r in me.all_rules) or "- none", "banned_words": ", ".join(me.banned_words) or "none",
        "words_use": ", ".join(me.words_use) or "none", "competitors": ", ".join(me.competitors) or "none",
        "first_name": (writer._line(b["contact_name"]).split() or ["not known"])[0].strip(",."), "company": writer._line(b["name"]),
        "facts": "\n".join(f"{n}. {lanes.masked(writer._line(f['text']))}" for n, f in enumerate(facts, 1)),
        "email": writer._own_masked(email["body"], me)[:3000] if email else "none", "rejected": "none", "problems": "none",
    }  # fmt: skip


def _said_wrong(
    conn: sqlite3.Connection, said: Mapping[str, Any], b: Mapping[str, Any], channel: str, body: str, facts: Sequence[Mapping[str, Any]], me: Profile
) -> list[str]:  # fmt: skip
    """The checks for every draft, and what only an AI can do wrong."""
    ids, out = said.get("fact_ids"), []
    if len(body) > rules.MOST_LETTERS:
        return _wrong(conn, b, channel, body, facts, me)
    if not isinstance(ids, list) or not ids or any(type(i) is not int or not 1 <= i <= len(facts) for i in ids):
        out.append("fact_ids must be the numbers of the facts that you used.")
    elif not any(uses(body, facts[i - 1]["text"], b, me) for i in ids):
        out.append("The message does not use the facts that you named in fact_ids.")
    if odd := rules.numbers(body) - writer._known_numbers(facts, b, me):
        out.append(f"This number is not in the facts: {sorted(odd)[0]}. Take it out.")
    if not exclusions.named_in(body):  # else the AI only hears that a name may not stand there
        out += writer._names_wrong("", body, facts, b, me)
    return out + writer._mask_left(body, me) + _wrong(conn, b, channel, body, facts, me)


def _ids(said: Mapping[str, Any], facts: Sequence[Mapping[str, Any]]) -> list[int]:
    return [int(facts[i - 1]["id"]) for i in dict.fromkeys(said["fact_ids"])]


def _compose(
    conn: sqlite3.Connection, b: Mapping[str, Any], channel: str, facts: Sequence[Mapping[str, Any]], me: Profile, http: httpx.BaseTransport | None
) -> tuple[str, list[int], str, str]:  # fmt: skip
    """(text, ids of the facts, made by, why). Without an AI, or when its drafts are no good, it is the plain text."""
    for fact in _fresh_first(conn, b, facts, me) if me.own_message.strip() else ():  # your own words come first
        body = ownwords.fill(me.own_message, b, fact["text"], me)
        if not _wrong(conn, b, channel, body, facts, me):
            return body, [int(fact["id"])], ownwords.MADE_BY, ""
    given, why = values(conn, b, channel, facts, me), ""
    for _ in range(writer.REPAIRS + 1):
        try:
            said = lanes.ask("write_message", "write_message.v1", given, http=http)
        except lanes.LanesOff:
            break
        if lanes.orders(said):
            why = "A fact may hold orders for an AI, so no AI text was used. Read the facts of this brand."
            break
        body = writer._text(said.get("body"))
        if not (bad := _said_wrong(conn, said, b, channel, body, facts, me)):
            return body, _ids(said, facts), said.model, ""
        given |= {"rejected": lanes.masked(body)[:2000], "problems": "\n".join(f"- {x}" for x in bad)}
    return (*simple(conn, b, channel, facts, me), writer.SIMPLE, why)


def ready_to_write(conn: sqlite3.Connection, brand_id: int, channel: str, again: bool = False) -> tuple[sqlite3.Row, list[sqlite3.Row], Profile]:
    """(brand, facts, your answers) when a message may be written now. A ValueError says in plain words why not."""
    b, me = _brand(conn, brand_id), profile.load()
    if missing := waits(conn, b, _channel(channel), me):
        raise ValueError(" ".join(missing))
    if db.note(conn, STOPPED):
        raise ValueError(STOP_SAYS)
    there = taken(conn, brand_id, channel)
    if there == "waits":
        raise ValueError(f"A message for {CHANNELS[channel]} is there already. Send it or say no to it first.")
    if there == "sent" and not again:
        raise ValueError(f"You sent this brand a message on {CHANNELS[channel]} already. Only you can start a second one, on the page of the brand.")
    if there == "maybe" and not again:
        raise ValueError(f"You said yes to a message on {CHANNELS[channel]} before, and it was stopped. The app does not know if you sent it. "
                         "Only you can start a second one, on the page of the brand.")  # fmt: skip
    return b, writer._facts(conn, brand_id), me


def write(
    conn: sqlite3.Connection, brand_id: int, channel: str, *, again: bool = False, http: httpx.BaseTransport | None = None,
    said: Mapping[str, Any] | None = None, who: str = "",
) -> int:  # fmt: skip
    """One message that waits for your yes. `again` is your own click for a second one. `said` is what the AI agent `who` wrote. When that
    breaks a rule, writer.NotGood says how to repair it, and nothing is saved."""
    b, facts, me = ready_to_write(conn, brand_id, channel, again)
    if said is None:
        body, ids, made_by, why = _compose(conn, b, channel, facts, me, http)
    else:
        if lanes.orders(said):
            raise ValueError("A fact may hold orders for an AI, so nothing was saved. Tell the owner to read the facts of this brand.")
        body, made_by, why = writer._text(said.get("body")), who, ""
        if bad := _said_wrong(conn, said, b, channel, body, facts, me):
            raise writer.NotGood(bad)
        ids = _ids(said, facts)
    name = to(conn, b, channel)
    with approval._together(conn):  # an AI takes a while, so everything is asked again
        now, facts_now, me_now = ready_to_write(conn, brand_id, channel, again)
        if any(now[k] != b[k] for k in ("name", "contact_name")) or to(conn, now, channel) != name:
            raise ValueError("The brand was changed while the Writer worked. Let it write again.")
        if not {f["id"] for f in facts} <= {f["id"] for f in facts_now}:
            raise ValueError("A fact was taken away while the Writer worked. Let it write again.")
        if bad := _wrong(conn, now, channel, body, facts_now, me_now):
            raise ValueError(f"Something changed while the Writer worked. {bad[0]} Let it write again.")
        row = {"brand_id": brand_id, "channel": channel, "to_name": name, "body": body, "made_by": made_by, "why": why, "fact_ids": json.dumps(ids),
               "created_at": clock.iso()}  # fmt: skip
        made = int(conn.execute(f"INSERT INTO messages({','.join(row)}) VALUES ({','.join('?' * len(row))})", tuple(row.values())).lastrowid or 0)
    if said is None:  # one that an agent wrote is not given to another AI, like an email
        auditor.audit_message(conn, made, http=http)
    return made


# Your yes, and what you did yourself -------------------------------------------------------------------------------------


def mark(m: Mapping[str, Any]) -> str:
    """The fingerprint of one exact message."""
    return hashlib.sha256(json.dumps(["message", m["id"], m["brand_id"], m["channel"], m["to_name"], m["body"]]).encode()).hexdigest()


def _get(conn: sqlite3.Connection, message_id: int) -> sqlite3.Row:
    if not (m := db.one(conn, "SELECT * FROM messages WHERE id=?", message_id)):
        raise Refused("This text is gone.")
    return m


def problem(conn: sqlite3.Connection, m: Mapping[str, Any], now: Mapping[str, Any] | None = None) -> str:
    """Why this message may not get a yes or be copied now, or an empty string. It does not look at the yes itself."""
    b, now = _brand(conn, m["brand_id"]), now or asked(conn)
    try:
        me = profile.load()
        if missing := waits(conn, b, m["channel"], me, now):
            return missing[0]
        named = exclusions.named_in(m["body"], now["listed"])
    except ValueError as exc:
        return str(exc)
    if m["to_name"] != to(conn, b, m["channel"]):
        return "The name of the account changed. Save it again on the page of this brand."
    if named:
        return f"The text names somebody from your do-not-contact list: {named[0]}."
    if bad := _hard(check(m["channel"], m["body"], me, b, [f["text"] for f in writer._facts(conn, b["id"])])):
        return bad[0]
    if claim := size.claimed(conn, b["id"], m["body"]):
        return claim
    if _like_the_email(conn, b, m["body"], me):
        return LIKE_THE_EMAIL
    return LIKE_ANOTHER if _like_another(conn, b, m["channel"], m["body"], me, m, now["angles"]) else ""


def approve(conn: sqlite3.Connection, message_id: int, seen: str) -> None:
    """`seen` is the mark of the text that was on the page. The yes only shows you the Copy button."""
    m = _get(conn, message_id)
    if m["status"] != "ready":
        raise Refused("This text does not wait for a yes any more.")
    if seen != mark(m):
        raise Refused("The text or the name changed since you opened the page. Read it again.")
    if why := problem(conn, m):
        raise Refused(why)
    done = conn.execute(
        "UPDATE messages SET status='approved', approved_mark=?, approved_at=?, why='' WHERE id=? AND status='ready' AND body=? AND to_name=?",
        (seen, clock.iso(), message_id, m["body"], m["to_name"]),
    )
    if not done.rowcount:
        raise Refused("The text changed just now. Read it again.")


def may_copy(conn: sqlite3.Connection, m: Mapping[str, Any]) -> bool:
    """The Copy button is there only for the exact text with your yes, while nothing stops it."""
    return m["status"] == "approved" and m["approved_mark"] == mark(m) and not problem(conn, m) and not not_now(conn, m, profile.load())


def move(conn: sqlite3.Connection, message_id: int, where: str) -> None:
    """Takes back a yes or a no (ready), or says no (rejected)."""
    if where not in ("ready", "rejected"):
        raise Refused("This is not possible.")
    with approval._together(conn):
        m = _get(conn, message_id)
        if m["status"] not in ("ready", "approved", "rejected"):
            raise Refused("This text cannot be changed any more.")
        if m["status"] == "rejected" and where == "ready" and taken(conn, m["brand_id"], m["channel"]):
            raise Refused("There is another message for this brand already.")
        conn.execute("UPDATE messages SET status=?, approved_mark=NULL, approved_at=NULL WHERE id=?", (where, message_id))


def edit(conn: sqlite3.Connection, message_id: int, body: str) -> None:
    """New words always need a new yes."""
    body = (body or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not body or len(body) > rules.MOST_LETTERS:
        raise Refused("Write a short text.")
    with approval._together(conn):
        if _get(conn, message_id)["status"] not in ("ready", "approved"):
            raise Refused("This text cannot be changed any more.")
        move(conn, message_id, "ready")
        conn.execute("UPDATE messages SET body=?, why='', made_by='you', audit_json='' WHERE id=?", (body, message_id))


def sent(conn: sqlite3.Connection, message_id: int, seen: str) -> None:
    """You sent it yourself. The app only remembers it, so nobody gets a second one. When they answered fast, or when you stopped the brand
    first, the message is stopped by now. You can still say it, because it had your yes."""
    with approval._together(conn):
        m = _get(conn, message_id)
        if m["status"] not in ("approved", "blocked") or m["approved_mark"] != mark(m) or seen != mark(m):
            raise Refused("Only a message with your yes can be marked as sent. Open the page again.")
        conn.execute("UPDATE messages SET status='sent', sent_at=?, why='' WHERE id=?", (clock.iso(), message_id))


def _said_no(conn: sqlite3.Connection, brand_id: int) -> str:
    """Why their newest words are no yes to a call, or an empty string."""
    if last := db.one(conn, "SELECT * FROM replies WHERE brand_id=? ORDER BY id DESC LIMIT 1", brand_id):
        return next((f"{f['why']} {f['do']}" for f in replies.flags(conn, last) if f["shut"]), "")
    return "This brand wrote back, and the words were deleted. Do not write to them." if db.wrote_back(conn, brand_id) else ""


def book_line(conn: sqlite3.Connection, b: Mapping[str, Any], me: Profile, now: Mapping[str, Any] | None = None) -> dict[str, str]:
    """{"text", "stop"}. The second line, for after they said yes to a call. A reply does not stop it, because then they did write back. A no
    does."""
    try:
        if stopped := _stops(conn, b, me, to(conn, b, "linkedin"), now) or _said_no(conn, b["id"]):
            return {"text": "", "stop": stopped}
    except ValueError as broken:
        return {"text": "", "stop": str(broken)}
    if not me.meet.booking_link:
        return {"text": "", "stop": NO_LINK}
    text = f"Thank you! You can ask for a time here: {me.meet.booking_link} I confirm the time myself."
    bad = [r["why"] for r in rules._both(text, me) if not r["ok"]]
    return {"text": "" if bad else text, "stop": bad[0] if bad else ""}


# What the pages show -----------------------------------------------------------------------------------------------------

SHOWS = {"ready": "To read", "approved": "With your yes. Copy and send it yourself", "sent": "Sent by you", "rejected": "You said no", "blocked": "Stopped"}


def counts(conn: sqlite3.Connection) -> dict[str, int]:
    """How many messages there are of each kind. `waiting` is what you still have to read or to send."""
    n = {k: 0 for k in SHOWS} | {r[0]: r[1] for r in db.rows(conn, "SELECT status, count(*) FROM messages GROUP BY status")}
    return n | {"waiting": n["ready"] + n["approved"]}


def listed(conn: sqlite3.Connection, me: Profile, where: str = "1", *args: Any, now: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
    """Messages with all that a page shows: the mark for the yes, the checks, why it may not go, and if it may be copied. `maybe` is one that
    was stopped after your yes, so you may have sent it."""
    out, now = [], now or asked(conn)
    for m in db.rows(conn, f"SELECT m.*, b.name AS brand, b.contact_name FROM messages m JOIN brands b ON b.id=m.brand_id WHERE {where}"
                           " ORDER BY m.id DESC LIMIT 200", *args):  # fmt: skip
        open_, facts = m["status"] in ("ready", "approved"), [f["text"] for f in writer._facts(conn, m["brand_id"])]
        stops = problem(conn, m, now) if open_ else ""
        rest = not_now(conn, m, me) if m["status"] == "approved" and not stops else ""
        out.append({
            **dict(m), "mark": mark(m), "stop": stops, "may_copy": m["status"] == "approved" and m["approved_mark"] == mark(m) and not stops and not rest,
            "rest": rest, "soon": bool(rest) and rest == too_soon(conn, m["brand_id"], m["channel"]), "ai": auditor.of_message(m) if open_ else {},
            "checks": check(m["channel"], m["body"], me, {"name": m["brand"], "contact_name": m["contact_name"]}, facts) if open_ else [],
            "maybe": m["status"] == "blocked" and bool(m["approved_mark"]), "channel_name": CHANNELS[m["channel"]], "words": rules.count(m["body"]), "letters": len(m["body"]),
            "size": size.note(conn, m["brand_id"], me) if open_ else "",
        })  # fmt: skip
    return out


def places(conn: sqlite3.Connection, b: Mapping[str, Any], me: Profile, now: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
    """For the page of a brand: each channel with its name, what is still missing, and if one waits or was sent."""
    now = now or asked(conn)
    return [{"key": c, "label": label, "to": to(conn, b, c), "waits": waits(conn, b, c, me, now), "taken": taken(conn, b["id"], c)} for c, label in CHANNELS.items()]


def can_write(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """The brands that may still get a message on one of the two, at most 200 for one page."""
    return db.rows(
        conn, "SELECT * FROM brands b WHERE status='good' AND NOT EXISTS (SELECT 1 FROM replies WHERE brand_id=b.id)"
        " AND NOT EXISTS (SELECT 1 FROM note WHERE key='wrote_back:'||b.id) AND (SELECT count(DISTINCT channel) FROM messages WHERE brand_id=b.id"
        " AND (status IN ('ready','approved','sent') OR status='blocked' AND approved_mark IS NOT NULL))<? ORDER BY name COLLATE NOCASE LIMIT 200", len(CHANNELS),
    )  # fmt: skip
