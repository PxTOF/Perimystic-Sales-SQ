"""Your own words for the emails and messages. A box that you fill in is used in the place of the words of the app, with the name and the detail of each company
put in. The rules and your yes stay the same. An empty box changes nothing."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from . import rules, wording
from .profile import Profile

MADE_BY = "your own words"
MOST = 2000  # letters in one box
BOXES = {
    "own_subject": "Subject of the first email", "own_email": "First email", "own_followup": "Follow-up", "own_last": "Last follow-up",
    "own_message": "Message for Instagram and LinkedIn",
}  # fmt: skip
SLOTS = {"name": "the first name", "brand": "the company", "detail": "what the app found about them", "offer": "your offer", "sender": "your name"}
NEEDS = {"own_subject": (), "own_email": ("name", "detail"), "own_followup": ("name",), "own_last": ("name",), "own_message": ("name", "detail")}
_SLOT = re.compile(r"[{\[]\s*([^{}\[\]\n]{0,40}?)\s*[}\]]")
_SAMPLE = {"name": "Clay & Moon", "contact_name": "Mira Sample"}
_FACT = "The clay lamp is made by hand in small batches."


def fill(text: str, brand: Mapping[str, Any], detail: str, me: Profile) -> str:
    first = (wording.line(brand["contact_name"]).split() or [""])[0].strip(",.")
    name = wording.line(brand["name"])
    say = {"name": first or f"{name} team", "brand": name, "detail": wording.sentence(detail), "offer": wording.sentence(me.offer), "sender": me.owner_name}
    text = _SLOT.sub(lambda m: say.get(m[1].casefold(), m[0]), wording.tidy(text))
    return re.sub(r"([.!?])\.", r"\1", text).strip()


def _closed(text: str, me: Profile) -> str:
    """Your last lines stand below each email, also when the box leaves them out."""
    return text if text.endswith(me.closing) else f"{text}\n\n{me.closing}"


def _hard(subject: str, body: str, kind: str, me: Profile, own: Sequence[str]) -> list[str]:
    return [r["why"] for r in rules.check(subject, body, kind, me, own) if r["hard"] and not r["ok"]]


def email(brand: Mapping[str, Any], facts: Sequence[Mapping[str, Any]], me: Profile, usual: str) -> tuple[str, str] | None:
    """(subject, text) with the first fact that keeps every rule. Nothing when the box is empty, or when no fact fits into your words."""
    if not me.own_email.strip():
        return None
    own = str(brand["name"]), str(brand["contact_name"]), *(str(f["text"]) for f in facts)
    for f in facts:
        subject, body = _subject(brand, f["text"], me) or usual, _closed(fill(me.own_email, brand, f["text"], me), me)
        if not _hard(subject, body, "first", me, own):
            return subject, body
    return None


def _subject(brand: Mapping[str, Any], detail: str, me: Profile) -> str:
    text = " ".join(fill(me.own_subject, brand, detail, me).split())
    return text if len(text) <= rules.MOST_SUBJECT else ""


def followup(brand: Mapping[str, Any], subject: str, detail: str, me: Profile, last: bool, own: Sequence[str]) -> str:
    """Your own follow-up, or nothing."""
    text = me.own_last if last else me.own_followup
    if not text.strip() or not detail and re.search(r"[{\[]\s*detail", text, re.I):
        return ""
    body = _closed(fill(text, brand, detail, me), me)
    return "" if _hard(subject, body, "followup", me, own) else body


def problem(box: str, text: str, me: Profile) -> str:
    """What is wrong with this box, in one sentence, or nothing. It is tried with an invented shop."""
    text = (text or "").replace("\r\n", "\n").strip()
    if not text:
        return ""
    label = BOXES[box]
    if len(text) > MOST:
        return f"{label}: use at most {MOST} letters."
    slots = [m[1].casefold() for m in _SLOT.finditer(text)]
    if odd := next((m[0] for m in _SLOT.finditer(text) if m[1].casefold() not in SLOTS), ""):
        return f"{label}: the app does not know {odd}. You can use {', '.join(f'{{{s}}}' for s in SLOTS)}."
    if gone := next((s for s in NEEDS[box] if s not in slots), ""):
        return f"{label}: write {{{gone}}} where {SLOTS[gone]} belongs."
    if box == "own_email" and "detail" not in [m[1].casefold() for m in _SLOT.finditer(re.sub(r"\A[^\n]*\n+", "", text).split("\n\n")[0])]:
        return f"{label}: write {{detail}} in the first lines after the greeting, so each email begins with something true about them."
    if box == "own_message":
        return _message_problem(label, text, me)
    own, sample = (*_SAMPLE.values(), _FACT), fill(text, _SAMPLE, _FACT, me)
    if box == "own_subject":
        bad = "Write one line." if "\n" in text else f"It gets too long. Use at most {rules.MOST_SUBJECT} letters." if len(sample) > rules.MOST_SUBJECT else ""
        bad = bad or next((r["why"] for r in rules._both(sample, me) if not r["ok"]), "")
    else:
        bad = next(iter(_hard("A question for you", _closed(sample, me), "first" if box == "own_email" else "followup", me, own)), "")
    return f"{label}: {bad}" if bad else ""


def _message_problem(label: str, text: str, me: Profile) -> str:
    from . import messages  # late, because it needs the Writer, and the Writer needs this file

    bad = messages._hard(messages.check("instagram", fill(text, _SAMPLE, _FACT, me), me, _SAMPLE, [_FACT]))
    return f"{label}: {bad[0]}" if bad else ""
