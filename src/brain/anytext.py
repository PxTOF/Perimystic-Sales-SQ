"""Checks any words that you paste: an email, an answer, a message or a caption. Each kind gets only the rules that fit it. The result
is never a yes. It says what is wrong, or that the fixed rules found nothing."""

from __future__ import annotations

import re
from dataclasses import replace
from typing import Any

from . import messages, rules, writer
from .profile import Profile

KINDS = {"email": "An email", "answer": "An answer to a person", "message": "An Instagram or LinkedIn message", "caption": "A caption"}
MOST = {"message": 1000, "caption": 2200}  # letters. Instagram takes no more
CLEAN = "The fixed rules found nothing. Read it yourself."


def _row(label: str, why: str, *, hard: bool = True) -> dict[str, Any]:
    return {"ok": not why, "hard": hard, "label": label, "why": why}


def _email(subject: str, text: str, me: Profile) -> list[dict[str, Any]]:
    return rules.check(subject, text, "followup" if re.match(r"re:", subject, re.I) else "first", me)


def _answer(text: str, me: Profile) -> list[dict[str, Any]]:
    """The rules for an answer: not even a price sentence that you allowed, no day, no time and no deal."""
    strict = replace(me, price_words=[])
    hello = re.match(r"(?:hi|hello|dear|hey|good (?:morning|afternoon|evening))\b(?: [^\s,\d]+){0,3},", text, re.I)  # a person can be called June
    named = hello and not messages._WEEKDAY.search(hello[0]) and not writer._AGREED.search(hello[0])
    day = writer.fixed_words(text[hello.end() :] if named else text, me)
    return [
        *(r for r in rules.check("Re: answer", text, "reply", strict) if r["label"] != "Subject"),
        _row("No day, no time and no deal", f'This agrees or fixes something: "{day}". Only you decide this. Say it only when you are sure.' if day else ""),
    ]


def _message(text: str, me: Profile) -> list[dict[str, Any]]:
    """The rules for a message: no day, no time, no deal and no link. Your own question may say "this week", and your booking link may stand
    there, because the app writes both itself."""
    said = " ".join(rules.fold(text).split())
    for own in filter(None, (messages._own_ask(me), me.meet.booking_link)):
        said = re.sub(re.escape(" ".join(rules.fold(own).split())) + r"(?![\w/?#\-])", " ", said, flags=re.I)
    day = ""
    for one in re.split(r"(?<=[.!?])\s+", said):
        found = rules._A_DEAL.search(one) or rules._FIXES.search(one) and rules._A_TIME.search(one)
        found = found or messages._CALL.search(one) and (writer._AGREED.search(one) or writer._FIXED.search(one))  # as for a message of the Writer
        day = day or (found[0] if found else "")
    why = f'This names or agrees something: "{day}". Take it out. You agree a time or a deal yourself, later.' if day else ""
    linked, but = rules.links(said, messages._strict(me)), " Only your booking link is fine." if me.meet.booking_link else ""
    note = f"It has {len(text)} letters. A note on LinkedIn takes {messages.MOST_LETTERS} or fewer." if len(text) > messages.MOST_LETTERS else ""
    return [
        _row("No day, no time and no deal", why),
        _row("No link", f'No link may stand in a message, also not one of your own links: "{linked[0][:80]}".{but}' if linked else ""),
        _row("Length of a LinkedIn note", note, hard=False),
    ]


def check(text: str, kind: str, me: Profile, *, subject: str = "", broken: str = "") -> dict[str, Any]:
    """{"kind", "stop", "rows"}. `stop` holds each reason not to send it. When it is empty, `CLEAN` is all that may be said. `broken` says
    why your own answers cannot be read. Then your own words were not checked, so that is a reason too."""
    kind = kind if kind in KINDS else "email"
    subject, text = " ".join(subject.split()), (text or "").replace("\r\n", "\n").strip()
    if kind == "email" and not subject and (first := re.match(r"\s*subject\s*:[ \t]*([^\n]*)\n+", text, re.I)):
        subject, text = first[1].strip(), text[first.end() :].strip()
    whole = f"{subject}\n\n{text}" if kind == "email" else text
    common = rules.check_text(whole, me)
    if kind == "email":
        rows = [*_email(subject, text, me), *(r for r in common if r["label"] == "Do-not-contact list")]
    elif kind == "answer":
        rows = [*_answer(text, me), *(r for r in common if r["label"] == "Do-not-contact list")]
    else:
        rows = [r for r in common if r["label"] != ("No strange link" if kind == "message" else "One question")]
        rows += _message(text, me) if kind == "message" else []
        long = f"It has {len(text)} letters. Instagram takes {MOST[kind]} or fewer." if len(text) > MOST[kind] else ""
        rows.append(_row("Length", long, hard=False))
    rows += [] if kind == "email" else rules.loud(whole, me)  # the rules for an email hold them already
    if broken:
        rows.append(_row("Your own answers", f"{broken} So your own words were not checked."))
    return {"kind": kind, "stop": [r["why"] for r in rows if r["hard"] and not r["ok"]], "rows": rows}
