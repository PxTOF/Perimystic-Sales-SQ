"""Reads every text before you do. Code checks the rules, and an AI looks for weak or untrue lines. It never gives a yes."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections.abc import Mapping, Sequence
from typing import Any

import httpx

from . import approval, clock, db, lanes, profile, replies, rules

NO_REASON = "The email names no real reason to write to this brand."
PARTS = {  # what a first email should hold, and what the page says when a part is missing. It is only a hint
    "seen": "It does not say what you saw at this company.", "problem": "It names no problem that this company may have.",
    "solution": "It does not say how you can help.", "what_we_do": "It does not say what you do.",
}  # fmt: skip
SAME_DAYS = 7
READ = "agent_seen:"  # with the id of an email: the mark of what an AI agent got to read about it


def _flat(text: str) -> str:
    return " ".join(rules.fold(text).casefold().split())


def _quotes(value: Any, email: str) -> list[dict[str, str]]:
    """Only words that really stand in the email count. An AI sometimes quotes what nobody wrote."""
    out: list[dict[str, str]] = []
    for x in value if isinstance(value, list) else []:
        if not isinstance(x, dict) or not isinstance(x.get("text"), str):
            continue
        text, why = " ".join(x["text"].split()).strip("\"'"), x.get("why")
        if len(text) > 5 and _flat(text) in email and text not in [o["text"] for o in out]:
            why = re.sub(r"\s*[\u2012-\u2015]+\s*", ", ", " ".join(why.split()))[:300] if isinstance(why, str) else ""
            out.append({"text": text[:300], "why": why})
    return out[:10]


def _broken(value: Any, own: list[str]) -> list[str]:
    """Your own rules that the AI calls broken, in your own words. A rule that you never wrote does not count."""
    out = []
    for x in value if isinstance(value, list) else []:
        if type(x) is int or isinstance(x, str) and re.fullmatch(r"\d{1,3}", x.strip()):
            n = int(x)
            rule = own[n - 1] if 1 <= n <= len(own) else ""
        else:
            rule = next((r for r in own if isinstance(x, str) and _flat(r) == _flat(x)), "")
        if rule and rule not in out:
            out.append(rule)
    return out


def _missing(parts: Any, email: str, me: profile.Profile) -> list[str]:
    """The parts that a first email does not hold. An AI names the words for each part, and only words that really stand there count."""
    if not isinstance(parts, dict) or not set(PARTS) <= set(parts):
        return []  # it did not look at the parts, so nobody knows
    there = lambda said: isinstance(said, str) and len(_flat(said)) > 5 and _flat(said).strip("\"'") in email
    return [say for name, say in PARTS.items() if not there(parts[name]) and (name != "problem" or me.problem)]  # you named no problem, so the Writer names none


def _true(me: profile.Profile) -> str:
    """What the email may say about your work, one line for each answer."""
    return "\n".join([
        f"- Proof: {' '.join(me.proof) or 'none'}", f"- What often hurts our customers: {me.problem or 'not known'}", f"- Why we win: {me.why_us or 'not known'}",
        f"- Where we work: {me.service_area or 'not known'}", f"- Languages we work in: {me.languages or 'not known'}",
    ])  # fmt: skip


def _values(conn: sqlite3.Connection, d: Mapping[str, Any], me: profile.Profile) -> dict[str, Any]:
    """What an AI gets to see to check this email."""
    facts = db.rows(
        conn, "SELECT text FROM facts WHERE brand_id=? AND active=1 AND trim(source)<>'' AND kind NOT IN ('email','person') ORDER BY id LIMIT 20", d["brand_id"]
    )
    return {
        "brand_name": me.brand_name, "owner_name": me.owner_name, "sells": me.sold, "offer": me.offer, "proof": _true(me),
        "rules": "\n".join(f"{n}. {r}" for n, r in enumerate(me.all_rules, 1)) or "none",
        "company": db.scalar(conn, "SELECT name FROM brands WHERE id=?", d["brand_id"]),
        "facts": "\n".join(f"{n}. {lanes.masked(' '.join(f['text'].split()))}" for n, f in enumerate(facts, 1)) or "none",
        "subject": lanes.masked(d["subject"]), "body": lanes.masked(d["body"]),
    }  # fmt: skip


def _mark(given: Mapping[str, Any]) -> str:
    return hashlib.sha256(json.dumps(given, sort_keys=True).encode()).hexdigest()


def values(conn: sqlite3.Connection, d: Mapping[str, Any], me: profile.Profile) -> dict[str, Any]:
    """The same for an AI agent. The Brain remembers a mark of it, because an agent hands in what it found much later."""
    given = _values(conn, d, me)
    db.note(conn, f"{READ}{d['id']}", _mark(given))
    return given


def _ask(conn: sqlite3.Connection, d: Mapping[str, Any], me: profile.Profile, http: httpx.BaseTransport | None) -> dict[str, Any] | None:
    try:
        said = lanes.ask("audit_email", "audit_email.v1", _values(conn, d, me), http=http)
    except lanes.LanesOff:
        return None
    return _found(said, d, me, said.model)


def read_pasted(conn: sqlite3.Connection, brand_id: int, subject: str, body: str, me: profile.Profile, *, http: httpx.BaseTransport | None = None) -> dict[str, Any] | None:
    """The same look at a whole email that you pasted, next to what is known about this brand. Nothing is saved. None when no AI was ready."""
    return _ask(conn, {"kind": "first", "subject": subject, "body": body, "brand_id": brand_id}, me, http)


def _found(said: Mapping[str, Any], d: Mapping[str, Any], me: profile.Profile, model: str) -> dict[str, Any] | None:
    if not isinstance(said.get("real_reason"), bool) or not all(isinstance(said.get(k), list) for k in ("unsupported", "too_generic")):
        return None  # half an answer is no audit
    email = _flat(f"{d['subject']}\n{d['body']}")
    generic = _quotes(said.get("too_generic"), email)
    if not said["real_reason"] and d["kind"] == "first":
        generic.insert(0, {"text": d["subject"], "why": NO_REASON})
    return {
        "unsupported": _quotes(said.get("unsupported"), email), "too_generic": generic, "real_reason": said["real_reason"],
        "broken_rules": _broken(said.get("broken_rules"), me.all_rules), "missing": _missing(said.get("parts"), email, me) if d["kind"] == "first" else [],
        "injection_suspected": lanes.orders(said), "model": model,
    }  # fmt: skip


def _by_agent(conn: sqlite3.Connection, said: Mapping[str, Any], d: Mapping[str, Any], me: profile.Profile, who: str) -> dict[str, Any]:
    """What an AI agent found. It can repair its answer, so a ValueError says what is wrong with it."""
    if d["kind"] == "reply":
        raise ValueError("An answer to a person cannot be checked like this.")
    read = db.note(conn, f"{READ}{d['id']}")
    if read and read != _mark(_values(conn, d, me)):  # its points and rule numbers belong to what stood there before
        raise ValueError("The email, its facts or the rules were changed after you read it. Take a new brief, and look at the new words.")
    if not (found := _found(said, d, me, who)):
        raise ValueError('Give the whole JSON object. "real_reason" must be true or false, and "unsupported" and "too_generic" must be lists.')
    for part in ("unsupported", "too_generic", "broken_rules"):
        if said.get(part) and not found[part]:  # it did find something, so the owner may not read that all is fine
            raise ValueError(f'Nothing in "{part}" counts. Copy each "text" word for word from the email, and name a rule by its number.')
    return found


def audit(
    conn: sqlite3.Connection, draft_id: int, *, http: httpx.BaseTransport | None = None, said: Mapping[str, Any] | None = None, who: str = ""
) -> dict[str, Any]:  # fmt: skip
    """{"rules", "ai", "ok", "at"}. `ai` is None when no AI was ready, and always for an answer to a person. `said` is what the AI agent
    `who` found, and then no other AI is asked."""
    d = db.one(conn, "SELECT * FROM drafts WHERE id=?", draft_id)
    if not d:
        raise ValueError("This text is gone.")
    me = profile.load()
    found = rules.check(d["subject"], d["body"], d["kind"], me, rules.known(conn, d["brand_id"]))
    ai = _by_agent(conn, said, d, me, who) if said is not None else _ask(conn, d, me, http) if d["kind"] != "reply" else None
    bad = ai and (ai["unsupported"] or ai["too_generic"] or ai["broken_rules"] or ai["injection_suspected"])
    ok = all(r["ok"] or not r["hard"] for r in found) and not bad
    done = {"rules": found, "ai": ai, "ok": ok, "at": clock.iso()}
    # An AI takes a while. When the words changed in the meantime, this audit is about an old text and is not kept.
    kept = conn.execute(
        "UPDATE drafts SET audit_json=? WHERE id=? AND subject=? AND body=?", (json.dumps(done, ensure_ascii=False), draft_id, d["subject"], d["body"])
    )
    if not kept.rowcount:
        raise ValueError("The text was changed while the Auditor read it. Ask again.")
    return done


def audit_message(conn: sqlite3.Connection, message_id: int, *, http: httpx.BaseTransport | None = None) -> None:
    """The same second look for a message on Instagram or LinkedIn. What it finds stands next to the text. It stops nothing, and without an AI nothing is said."""
    m = db.one(conn, "SELECT * FROM messages WHERE id=?", message_id)
    if m and (ai := _ask(conn, {**dict(m), "subject": "", "kind": "message"}, profile.load(), http)):
        conn.execute("UPDATE messages SET audit_json=? WHERE id=? AND body=?", (json.dumps(ai, ensure_ascii=False), message_id, m["body"]))


def of_message(m: Mapping[str, Any]) -> dict[str, Any]:
    """What the page shows of it: {"model", "points"}, or nothing when no AI read it."""
    if not m["audit_json"]:
        return {}
    ai = json.loads(m["audit_json"])
    points = [f'"{q["text"]}" {why}{f" {q["why"]}" if q["why"] else ""}' for part, why in (("unsupported", "has no proof."), ("too_generic", "fits every company.")) for q in ai[part]]
    points += [] if ai["real_reason"] else ["The message names no real reason to write to this brand."]
    return {"model": ai["model"], "points": points + [f"It may break your rule: {r}" for r in ai["broken_rules"]]}


def _same(one: str, other: str) -> bool:
    return " ".join(one.split()).casefold() == " ".join(other.split()).casefold()


def _saved_before(conn: sqlite3.Connection, brand_id: int, text: str) -> int:
    """The newest reply of this brand when it has the same words and still waits for you. After your answer the same words are a new reply."""
    r = db.one(conn, "SELECT * FROM replies WHERE brand_id=? ORDER BY id DESC LIMIT 1", brand_id)
    return r["id"] if r and not r["done_at"] and _same(r["text"], text) and clock.days_since(r["created_at"]) < SAME_DAYS else 0


def add_reply(conn: sqlite3.Connection, brand_id: int, text: str, channel: str = "email") -> int:
    """Saves what they wrote and stops all waiting emails and messages to this brand, also those with a yes. The same words again are saved one time."""
    from . import messages  # late, because it needs the Writer, and the Writer needs this file

    text = (text or "").replace("\r\n", "\n").strip()
    if not text:
        raise ValueError("Paste what they wrote first.")
    if channel not in replies.CHANNELS:
        raise ValueError("Pick where they answered.")
    with approval._together(conn):
        if not db.one(conn, "SELECT 1 FROM brands WHERE id=?", brand_id):
            raise ValueError("This brand is gone.")
        reply_id = _saved_before(conn, brand_id, text) or conn.execute(
            "INSERT INTO replies(brand_id, text, created_at, channel) VALUES (?,?,?,?)", (brand_id, text, clock.iso(), channel)
        ).lastrowid
        for d in db.rows(conn, "SELECT id FROM drafts WHERE brand_id=? AND kind<>'reply' AND status IN ('ready','approved','parked')", brand_id):
            if not approval._in_flight(conn, d["id"]):  # the Sender still has to write down how that one ended
                conn.execute(
                    "UPDATE drafts SET status='blocked', approved_mark=NULL, approved_at=NULL, why='This brand wrote back.' WHERE id=?", (d["id"],)
                )
        messages.stop(conn, brand_id, "This brand wrote back.")
    _said_no(conn, brand_id, int(reply_id or 0), text)
    return int(reply_id or 0)


_NOT_ME = r"\b(?! (?:me|us|my|our|this)\b)"
_BELOW = re.compile(
    rf"^[ \t]*to unsubscribe{_NOT_ME}[^\n]*|\b(?:click(?: here| below| the link)?|you (?:can|may)) (?:to )?unsubscribe{_NOT_ME}[^\n]*|\bif you (?:no longer |do not |don't )?(?:want|wish)\b[^\n]{{0,60}} unsubscribe{_NOT_ME}[^\n]*"
    r"|\bunsubscribe (?:here|link|at any time)\b[^\n]*|\bunsubscribe ?(?:\||:? ?<?https?:)[^\n]*|\| ?unsubscribe\b ?(?=\||$)"
    r"|^[ \t]*(?:our )?(?:gdpr|dsgvo|data (?:protection|privacy))(?: (?:policy|notice|officer|statement|information))? ?(?:[:|]|<?https?:)[^\n]*", re.I | re.M,
)  # fmt: skip
_ASKS = re.compile(r"where|how|who", re.I)  # "How did you get my address?" is a question that you answer. It is no request to stop yet


def _own_words(text: str) -> str:
    """Many people have "click here to unsubscribe" or "data protection" below each email. That is no word to you."""
    return _BELOW.sub(" ", rules.fold(text))


def _clear(said: str, sent: Sequence[str] = ()) -> list[dict[str, Any]]:
    """The flags that leave no doubt."""
    return [f for f in replies.read(said, sent) if f["shut"] and not (f["name"] == "delete" and _ASKS.match(f["words"]))]


def _said_no(conn: sqlite3.Connection, brand_id: int, reply_id: int, text: str) -> None:
    """A clear no puts them on your do-not-contact list. An automatic answer, a "not now" and a text in doubt do not. The reply is saved already, so
    trouble with the list never loses it."""
    from . import never  # late, because it needs the Writer, and the Writer needs this file

    said, sent = _own_words(text), replies.sent_texts(conn, brand_id)
    names = {f["name"] for f in _clear(said, sent)}
    if why := next((x for x in ("delete", "stop", "no") if x in names), ""):
        if why in never.HARD and ("auto" in names or replies.keen(replies.theirs(said, sent))):
            why = "maybe"  # it also sounds friendly, or like a machine. The company is on the list, and you can take it back
        try:
            never.shut_out(conn, brand_id, why, reply_id)
            db.step(conn, "Auditor", f"{never.SAYS[why]}. This brand is on your do-not-contact list now.", brand=db.scalar(conn, "SELECT name FROM brands WHERE id=?", brand_id))
        except ValueError as exc:
            db.step(conn, "Auditor", f"They said no, but they could not go on your do-not-contact list. {exc}", "stuck", db.scalar(conn, "SELECT name FROM brands WHERE id=?", brand_id))


# A reply when you do not know the company yet -----------------------------------------------------------------------------


def add_loose(conn: sqlite3.Connection, text: str, channel: str = "email") -> tuple[int, bool]:
    """Saves a reply without a company: its number, and if it is new. It stops nothing, because nobody knows yet whose emails to stop."""
    text = (text or "").replace("\r\n", "\n").strip()
    if not text:
        raise ValueError("Paste what they wrote first.")
    if channel not in replies.CHANNELS:
        raise ValueError("Pick where they answered.")
    with approval._together(conn):
        for r in db.rows(conn, "SELECT * FROM loose_replies WHERE channel=? ORDER BY id DESC", channel):
            if _same(r["text"], text) and clock.days_since(r["at"]) < SAME_DAYS:
                return r["id"], False
        return int(conn.execute("INSERT INTO loose_replies(text, channel, at) VALUES (?,?,?)", (text, channel, clock.iso())).lastrowid or 0), True


def refusal(conn: sqlite3.Connection, text: str) -> dict[str, Any]:
    """The flag when a reply without a company sounds like a clear no, a stop, a wish to be deleted or anger. Else it is empty."""
    said = _own_words(text)
    look = lambda sent: next((f for f in _clear(said, sent) if f["name"] in replies.REFUSED), {})
    # Below it can stand any email of yours, with words like "I will not write again". Nobody knows which one, so all that went out are looked at.
    return look(()) and look([d["body"] for d in db.rows(conn, "SELECT body FROM drafts WHERE status='sent' ORDER BY id")])


def loose(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """The replies without a company, the newest first."""
    return [{**dict(r), "refusal": refusal(conn, r["text"])} for r in db.rows(conn, "SELECT * FROM loose_replies ORDER BY id DESC")]


def loose_one(conn: sqlite3.Connection, loose_id: int) -> sqlite3.Row:
    if not (r := db.one(conn, "SELECT * FROM loose_replies WHERE id=?", loose_id)):
        raise ValueError("This reply is not here any more.")
    return r


def drop_loose(conn: sqlite3.Connection, loose_id: int) -> None:
    """Takes it off this list, and its words out of the file. When it got a company, they stand in replies by then."""
    from . import call  # late, because it needs the Writer, and the Writer needs this file

    call._wipe(conn, lambda: conn.execute("DELETE FROM loose_replies WHERE id=?", (loose_id,)) and None)


def settle(conn: sqlite3.Connection, reply_id: int, kind: str) -> str:
    """You read a reply and say what it really is, because the app sorted it wrong. A no also stops the brand, like the button Never contact."""
    from . import never  # late, because it needs the Writer, and the Writer needs this file

    r = db.one(conn, "SELECT * FROM replies WHERE id=?", reply_id)
    if not r:
        raise ValueError("This reply is gone.")
    if kind not in replies.TYPES:
        raise ValueError("Pick what this reply is.")
    asked = next((f["name"] for f in replies.read(r["text"], replies.sent_texts(conn, r["brand_id"])) if f["name"] in ("stop", "delete")), "")
    if kind == "interest" and asked:
        raise ValueError("They asked you to stop, or to delete their data. This stays.")
    replies.say_type(conn, r, kind)
    if kind == "no":
        never.shut_out(conn, r["brand_id"], asked or "no", r["id"])
        return "Saved. It is a no, so nobody writes to them again."
    was = never.last(conn, db.one(conn, "SELECT * FROM brands WHERE id=?", r["brand_id"]))
    if was and was["reply"] == r["id"] and was["undo"]:  # the app put them on your list because of this reply, and it was no no
        never.take_back(conn, r["brand_id"])
    if kind == "auto":
        return "Saved. The app waits until a person writes to you."
    if db.scalar(conn, "SELECT status FROM brands WHERE id=?", r["brand_id"]) == "stopped":
        return "Saved. This brand is still stopped. To write to it again, open its page and say that it is a good fit."
    return "Saved. Now you can press Draft an answer."
