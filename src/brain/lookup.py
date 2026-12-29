"""Everything that Ask your Brain finds: your notes and answers, and what the app knows about your brands. The words about brands are read fresh
from the database for each question and lie only in the memory of this Mac, so a deleted brand is gone here too. What a website says about a
brand is open. The person, the replies, your sent texts and your calls are private: you find them here, and no AI gets them.

The help in a call and the commands for AI agents never look here. They use memory.find, which knows only notes and answers."""

from __future__ import annotations

import contextlib
import re
import sqlite3
from collections import defaultdict
from collections.abc import Iterator
from typing import Any

from . import alike, db, exclusions, memory, paths, profile, replies, rules, sender

MOST_FACTS, MOST_TEXTS, MOST = 12, 5, 8
_ASKING = frozenset("know knows known about tell show give find any some there much many".split())  # they ask, and say nothing about what is asked
_WROTE = frozenset("write wrote written send sent say said tell told answer reply".split())
_ALSO_WORDS = frozenset("art april bill dawn faith frank grace hope iris jack joy june lily mark may mason max olive penny ray rich rose ruby sky summer sunny will".split())  # names that are usual words too
BESIDE = 4  # so many pieces about brands stand under your own answers when the question names no brand
STATES = {"new": "New, you did not decide yet", "good": "Good fit", "no": "Not a fit", "stopped": "Stopped. No email goes there"}
FIELDS = ("brand_id", "title", "text", "tags", "private", "source", "day", "to")


def _reading() -> sqlite3.Connection:
    conn = sqlite3.connect(f"{paths.database().absolute().as_uri()}?mode=ro", uri=True, timeout=5, isolation_level=None)
    conn.row_factory = sqlite3.Row
    return conn


def _by_brand(conn: sqlite3.Connection, sql: str, most: int) -> dict[int, list[sqlite3.Row]]:
    out: dict[int, list[sqlite3.Row]] = defaultdict(list)
    for r in conn.execute(sql):
        if len(out[r["brand_id"]]) < most:
            out[r["brand_id"]].append(r)
    return out


def _barred(b: dict[str, Any], listed: list[dict[str, str]] | None) -> bool:
    """A stopped brand and one of your do-not-contact list stay on this Mac. When the list cannot be read, every brand does."""
    return b["status"] == "stopped" or listed is None or bool(exclusions.hit(b, listed=listed))


def _pieces(conn: sqlite3.Connection, brands: list[dict[str, Any]]) -> Iterator[tuple[Any, ...]]:
    """One row of FIELDS for each thing that the app knows. `tags` are words that you may ask with and that do not stand in the text."""
    try:
        listed = exclusions.read()
    except ValueError:
        listed = None
    facts = _by_brand(conn, "SELECT * FROM facts WHERE active=1 AND kind<>'email' ORDER BY brand_id, id", MOST_FACTS)
    size = _by_brand(conn, "SELECT * FROM sizes WHERE active=1", 1)
    fans = _by_brand(conn, "SELECT * FROM followers", 1)
    wrote = _by_brand(conn, "SELECT * FROM replies ORDER BY id DESC", MOST_TEXTS)
    mails = _by_brand(conn, "SELECT * FROM drafts WHERE kind<>'reply' AND status IN ('sent','approved') ORDER BY id DESC", MOST_TEXTS)
    texts = _by_brand(conn, "SELECT * FROM messages WHERE status IN ('sent','approved') AND body<>'' ORDER BY id DESC", MOST_TEXTS)
    calls = _by_brand(conn, "SELECT c.brand_id, c.id, c.started_at, s.text FROM call_sums s JOIN calls c ON c.id=s.call_id WHERE c.brand_id>0 ORDER BY c.id DESC", MOST_TEXTS)
    odd = lambda text: bool(replies.ORDERS.search(rules.fold(text)))  # a website that gives orders to an AI. You see its words, and no AI does
    for b in brands:
        n, name, shut, page = b["id"], b["name"], _barred(b, listed), f"/brands/{b['id']}"
        about = [f"{label}: {b[key]}" for label, key in (("Website", "website"), ("What they do", "category"), ("City", "city")) if b[key]]
        yield n, name, "\n".join([*about, f"In the app: {STATES[b['status']]}"]), "website what do they sell where city place status fit company", shut, "", b["created_at"][:10], page
        for f in facts[n]:
            yield n, name, f["text"], f"fact {f['kind']}", shut or odd(f["text"]), f["source"], f["created_at"][:10], page
        for s in size[n]:
            yield n, name, s["evidence"], "size big large revenue sales turnover year", shut or odd(s["evidence"]), s["source"], s["at"][:10], f"{page}#size"
        for f in fans[n]:
            yield n, name, f"{f['number']:,} followers on Instagram", "instagram followers audience", shut, f["source"], f["day"][:10], f"{page}#followers"
        if person := ", ".join(x for x in (b["contact_name"], b["contact_role"], b["contact_email"]) if x):
            yield n, name, f"Person: {person}", "who contact person name role email address founder owner", True, "", "", page
        if b["notes"]:
            yield from ((n, name, part, "note notes", True, "", "", page) for part in memory._cut(b["notes"]))
        for r in wrote[n]:
            yield from ((n, name, f"They wrote: {part}", "they reply replied answer answered write back say said feedback", True, "", r["created_at"][:10], page) for part in list(memory._cut(r["text"]))[:3])
        for d in mails[n]:
            said = "Your email" if d["status"] == "sent" else "Your email with a yes, not sent yet"
            yield n, name, f"{said}: {d['subject']}\n\n{d['body']}", "we email mail sent send write", True, "", (d["sent_at"] or d["created_at"])[:10], page
        for t in texts[n]:
            said = "Your message" if t["status"] == "sent" else "Your message with a yes, not sent yet"
            yield n, name, f"{said} for {t['channel'].title()}: {t['body']}", "we message dm sent send write", True, "", (t["sent_at"] or t["created_at"])[:10], f"{page}#messages"
        for c in calls[n]:
            yield from ((n, name, part, "call talk said meeting summary", True, "", c["started_at"][:10], f"/meet?over={c['id']}#summary") for part in memory._cut(c["text"]))
    for c in conn.execute("SELECT c.id, c.started_at, s.text FROM call_sums s JOIN calls c ON c.id=s.call_id WHERE c.brand_id IS NULL ORDER BY c.id DESC LIMIT 50"):
        yield from ((0, f"Call on {c['started_at'][:10]}", part, "call talk said meeting summary", True, "", c["started_at"][:10], f"/meet?over={c['id']}#summary") for part in memory._cut(c["text"]))


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", rules.fold(text).casefold())


def _named(q: str, brands: list[dict[str, Any]]) -> tuple[dict[int, set[str]], set[int]]:
    """(the brands that the question is about with the words that name them, those of them whose person it names). A first name that is
    also a usual word, like Will or May, counts only with a big letter."""
    said, folded, out, people = set(_words(q)), rules.fold(q), {}, set()
    for b in brands:
        name = {w for w in _words(b["name"]) if w not in memory._SMALL}
        first = next((w for w in re.findall(r"\w+", rules.fold(b["contact_name"])) if len(w) > 2), "")
        whole = set(_words(b["contact_name"]))
        if first and re.search(rf"\b{re.escape(first)}\b", folded) or len(whole) > 1 and whole <= said or first and first.casefold() in said - _ALSO_WORDS - memory._SMALL:
            people.add(b["id"])
        if name and name <= said or b["domain"] and b["domain"] in folded.casefold():
            out[b["id"]] = name | set(_words(b["domain"]))
        elif b["id"] in people:
            out[b["id"]] = set()
    return out, people


def _brands(q: str) -> tuple[list[dict[str, Any]], bool]:
    """(the best pieces about your brands, does the question name one of them). Each word counts by itself: a piece with more of your words
    comes first, and another word for the same thing counts a bit less."""
    with contextlib.closing(_reading()) as conn, contextlib.closing(sqlite3.connect(":memory:")) as index:
        brands = [dict(r) for r in conn.execute("SELECT * FROM brands")]
        rows = list(_pieces(conn, brands))
        index.execute("CREATE VIRTUAL TABLE pieces USING fts5(title, text, tags, tokenize='porter unicode61')")
        index.executemany("INSERT INTO pieces(rowid, title, text, tags) VALUES (?,?,?,?)", ((n, r[1], r[2], r[3]) for n, r in enumerate(rows)))
        (named, people), score = _named(q, brands), defaultdict(float)
        ask = [w for w in memory.words(q) if w not in _ASKING and not any(w in names for names in named.values())]
        hits = lambda some: {r[0] for r in index.execute("SELECT rowid FROM pieces WHERE pieces MATCH ?", (memory.query(some),))} if some else set()
        for word in ask:
            own = hits([word])
            for n in own:
                score[n] += 1.0
            for n in hits(alike.also(word)) - own:
                score[n] += 0.6
        for who in {"they", "we"} & set(_words(q)) if _WROTE & set(_words(q)) else ():  # "What did they write?" is not "What did we write?"
            for n, r in enumerate(rows):
                score[n] += 0.5 * (r[3].split()[:1] == [who])
    for n, r in enumerate(rows):
        if r[0] in people and r[2].startswith("Person: "):
            score[n] += 100  # a question with the name of a person is about this person, so it stays on this Mac
    if named:
        ids = [n for n, r in enumerate(rows) if r[0] in named]
    else:
        ids = [n for n, points in score.items() if points >= max(0.6, len(ask) / 2)]
    ids.sort(key=lambda n: (-score[n], rows[n][4], n))  # what is open comes first when nothing else decides
    return [_shown(dict(zip(FIELDS, rows[n], strict=True))) for n in ids], bool(named)


def _shown(r: dict[str, Any]) -> dict[str, Any]:
    title = r["title"] if r["brand_id"] else f"{r['title']}, with nobody from your list"
    return {"id": 0, "title": f"Brand: {title}" if r["brand_id"] else title, "text": r["text"], "file": "", "private": bool(r["private"]),
            "to": r["to"], "brand": True, "source": r["source"], "day": r["day"]}  # fmt: skip


# How the app works, and what makes a good text. Each text is made from your settings of right now, so it never tells an old number.
_MAILS = r"(?:e-?mails?|messages?|mails?)"
_APP = tuple((name, re.compile(rx, re.I)) for name, rx in (
    ("limit", rf"\bhow many {_MAILS}\b.*\b(?:day|daily|send|sent|goes?)\b|\b(?:daily|sending|e-?mail) limits?\b|\blimit\b.*\b{_MAILS}\b|\b(?:most|maximum) {_MAILS}\b"),
    ("hours", rf"\b(?:when|what time|which days?|what days?|what hours)\b.*\b(?:{_MAILS}|app)\b.*\b(?:sends?|sent|go|goes|leaves?|out)\b|\b(?:when|what time|which days?|what days?|what hours)\b.*\bsend(?:s|ing)?\b.*\b{_MAILS}\b|\bsending (?:hours|times?|days)\b"),
    ("followups", rf"\bfollow[- ]?ups?\b(?! calls?\b)|\bnobody (?:answers|replies|writes back)\b|\b(?:do|does) not (?:answer|reply|write back)\b.*\b{_MAILS}\b"),
    ("length", rf"\bhow (?:long|short|many words)\b.*\b{_MAILS}\b|\b(?:length|words) (?:of|in) (?:an?|each|the|my|our) {_MAILS}\b"),
    ("checks", rf"\bwhat\b.*\bcheck(?:s|ed)?\b|\bhow\b.*\b{_MAILS}\b.*\bchecked\b|\bwhich rules\b.*\b{_MAILS}\b"),
    ("never", r"\b(?:can|does|will|may) (?:the|this) app\b.*\b(?:send|agree|book|promise|write|by itself|alone)\b|\bwhat (?:does|can|will) (?:the|this) app (?:never|not)\b|\bwithout my yes\b"),
    ("email", rf"\bhow (?:do|does|can|should|to)\b.*\b(?:write|look|start|begin)\b.*\b{_MAILS}\b|\bhow (?:do|does|should)\b.*\b(?:first|good) {_MAILS}\b.*\blook\b|\bwhat (?:makes|is) an? good (?:first )?(?:e-?mail|mail)\b|\b(?:tips?|rules) for (?:an? |my |the )?(?:first |good )?{_MAILS}\b"),
    ("message", r"^(?=.*\b(?:instagram|linkedin|dms?)\b)(?=.*\b(?:write|good|looks?|tips?|rules)\b).*\b(?:how|what|tips?|rules)\b"),
    ("reply", r"\bhow\b.*\b(?:answer|reply|respond|react)\b.*\b(?:worry|worries|doubts?|objections?|reply|replies|no|too expensive|not interested|somebody|someone|they|client)\b"),
))  # fmt: skip


def _app(q: str) -> list[dict[str, Any]]:
    """What the app does with your settings of now, when the question is about that."""
    asked = [name for name, rx in _APP if rx.search(rules.fold(q))]
    if not asked:
        return []
    try:
        me = profile.load()
    except ValueError:  # the page says on top that the settings cannot be read
        return []
    each = "\n".join(f"{a.address}: at most {a.daily_limit} a day." for a in me.accounts)
    days = [str(d) for d in me.followup_days]
    says = {
        "limit": ("How many emails go out", f"At most {me.daily_total} emails a day from all your accounts together.{chr(10) if each else ''}{each}", "/setup#sending"),
        "hours": ("When emails go out", f"From {me.opens}:00 to {me.closes}:00, {sender.days_text(me.weekdays)}, in the time of this Mac. There are always 3 to 7 minutes between two emails.", "/setup#sending"),
        "followups": ("Follow-ups", (f"When nobody writes back, the app writes a follow-up {' and '.join([', '.join(days[:-1]), days[-1]] if len(days) > 1 else days)} days after the first email." if days else "You switched follow-ups off.")
                      + " Each one needs your yes. When somebody writes back, all waiting emails to this brand stop.", "/setup#sending"),  # fmt: skip
        "length": ("How long an email is", f"An email has {me.words_min} to {me.words_max} words.", "/setup#company"),
        "checks": ("What is checked before your yes", "Fixed rules look for a price, a gift, a day, a promise, a link that is not yours, a word that you never want, a competitor, and a name from your do-not-contact list. "
                   "An email that breaks one of them gets no yes. The rules cannot see everything, so read each email.", "/auditor"),
        "never": ("What the app never does", "It sends no email without your yes. It never sends anything on Instagram or LinkedIn. It never agrees a price, a day, a time or a deal, also not in a call.", "/setup"),
        "email": ("What a good first email looks like", "1. Start with one true detail about this company, and know where it stands. 2. Say what may help them, tied to this detail. Write may or might when you guess. "
                  "3. Say who you are and what you offer in one or two short sentences. 4. End with one easy question. Leave prices, links and promises out, and say nothing that you cannot prove.", "/writer"),
        "message": ("What a good message on Instagram or LinkedIn looks like", "It sounds like one person who talks to another, and it is no small email. Start with one true detail about them. Say in one short sentence who you are and what you offer. "
                    "End with one short question. No subject, no link, no price. You copy it and send it yourself.", "/writer"),
        "reply": ("How to answer somebody who wrote back", "Thank them, and show that you read what they wrote. When they have a doubt, take it seriously and answer it with one true thing that you can prove. Do not argue. "
                  "When they say no or stop, thank them and write no more. A price, a day or a deal comes only from you.", "/scout"),
    }  # fmt: skip
    return [{"id": 0, "title": says[n][0], "text": says[n][1], "file": "", "private": False, "to": says[n][2], "app": True} for n in asked]


def find(q: str) -> list[dict[str, Any]]:
    """The best pieces of all that the app knows, each with an id of its own. When the question names a brand or its person, what the app knows
    about it comes first. Else your own notes and answers do. How the app works comes last, so what is private still keeps its place."""
    if not memory.words(q):
        return []
    own, (brands, named) = memory.find(q, wide=True), _brands(q)
    found = [*brands[:MOST], *own[:BESIDE]] if named else [*own, *brands[:BESIDE]]
    found += _app(q)
    return [f | {"id": n} for n, f in enumerate(found, 1)]


def count() -> int:
    """How many brands the page Ask your Brain can search."""
    with contextlib.closing(_reading()) as conn:
        return int(db.scalar(conn, "SELECT count(*) FROM brands") or 0)
