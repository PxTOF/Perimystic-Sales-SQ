"""Your calls: the options, the page to read before a call and the empty page for your notes. Nothing here books a call,
looks into a calendar, asks a model or sends anything."""

from __future__ import annotations

import os
import re
import sqlite3
from collections.abc import Iterable, Mapping
from dataclasses import replace
from typing import Any
from zoneinfo import available_timezones

from . import db, profile, sender

LOCAL = "/etc/localtime"  # a link to the time zone of this Mac
MOST_QUESTIONS = 20  # profile keeps no more
MOST_LETTERS = 300  # of one question, and of the names of who joins
ODD_ZONES = ("Etc/", "SystemV/", "US/", "Canada/", "Brazil/", "Chile/", "Mexico/")  # old or technical names of zones that are also there by city
PURPOSE = {
    "discovery": "to learn what they need, and to see if you fit together",
    "sales": "to show how you can help, and to answer their questions",
    "followup": "to look at what was said before, and to clear open questions",
}

# The options ------------------------------------------------------------------------------------------------------------


def _here() -> str:
    """The time zone of this Mac, or nothing when it cannot be read."""
    try:
        found = re.search(r"zoneinfo[^/]*/(.+)$", os.readlink(LOCAL))
    except OSError:
        return ""
    return found[1] if found else ""


def zone(me: profile.Profile) -> str:
    """The time zone you chose, or the one of this Mac. Empty only when this Mac does not tell its own."""
    return me.meet.timezone or _here()


def hours(me: profile.Profile) -> str:
    """Like: Monday to Friday, 10:00 to 13:00 and 15:00 to 18:00, Asia/Kolkata time."""
    days, name = sender.days_text(me.meet.weekdays), zone(me)
    times = " and ".join(f"{a} to {b}" for a, b in me.meet.windows)
    return f"{days[:1].upper()}{days[1:]}, {times}, {f'{name} time' if name else 'in the time of this Mac'}"


def _zones(chosen: str) -> list[tuple[str, str]]:
    names = {z for z in available_timezones() if "/" in z and not z.startswith(ODD_ZONES)}
    names |= {chosen} if chosen else set()  # so a saved zone never changes only because it is not on this list
    here = _here()
    return [("", f"The time zone of this Mac{f' ({here})' if here else ''}"), *((z, z.replace("_", " ")) for z in sorted(names))]


def options_view(me: profile.Profile) -> dict[str, Any]:
    """What meet_options.html needs. `now` has the names and the values of the form fields."""
    m = me.meet
    windows = [*m.windows, ["", ""]][:2]
    now = {
        "type": list(m.types), **{f"minutes_{k}": str(m.minutes[k]) for k in profile.MEETS}, "mode": m.mode, "booking_link": m.booking_link,
        "weekday": [str(d) for d in m.weekdays], "from1": windows[0][0], "to1": windows[0][1], "from2": windows[1][0], "to2": windows[1][1],
        "timezone": m.timezone, "buffer": str(m.buffer), "joins": m.joins, "agenda": "\n".join(m.agenda), "template": m.template,
        "followup": "1" if m.followup else "", "speech": m.speech,
    }  # fmt: skip
    return {
        "now": now,
        "calls": [{"key": k, "label": label, "help": f"{PURPOSE[k][:1].upper()}{PURPOSE[k][1:]}."} for k, label in profile.MEETS.items()],
        "lengths": [(str(n), f"{n} minutes") for n in profile.LENGTHS],
        "modes": [(k, v[:1].upper() + v[1:]) for k, v in profile.MODES.items()],
        "days": [(str(i), d) for i, d in enumerate(sender.DAYS)],
        "zones": _zones(m.timezone),
        "buffers": [(str(n), f"{n} minutes" if n else "No free time") for n in profile.BUFFERS],
        "note_choices": list(profile.NOTES.items()),
        "languages": list(profile.SPEECH.items()),
        "most_questions": MOST_QUESTIONS,
    }


def from_form(form: Mapping[str, Any]) -> dict[str, Any]:
    """The posted form as the `meet` setting. Refuses what would be cut or replaced without a word. profile checks the rest."""

    def word(name: str) -> str:
        return str(form.get(name) or "").strip()

    agenda = [" ".join(x.split()) for x in word("agenda").splitlines() if x.strip()]
    if len(agenda) > MOST_QUESTIONS:
        raise ValueError(f"You have {len(agenda)} questions. Keep at most {MOST_QUESTIONS}, one on each line.")
    if any(len(x) > MOST_LETTERS for x in agenda):
        raise ValueError(f"One question is too long. Use at most {MOST_LETTERS} letters for each.")
    joins = " ".join(word("joins").split())
    if len(joins) > MOST_LETTERS:
        raise ValueError(f"The text about who joins is too long. Use at most {MOST_LETTERS} letters.")
    for name, words in (("mode", "how you meet"), ("template", "a page for your notes")):
        if not word(name):
            raise ValueError(f"Pick {words} from the list.")
    return {
        "types": list(form.get("type") or []), "minutes": {k: word(f"minutes_{k}") for k in profile.MEETS}, "mode": word("mode"),
        "booking_link": word("booking_link"), "weekdays": list(form.get("weekday") or []),
        "windows": [[word("from1"), word("to1")], [word("from2"), word("to2")]], "timezone": word("timezone"), "buffer": word("buffer"),
        "joins": joins, "agenda": agenda, "template": word("template"), "followup": word("followup") == "1", "speech": word("speech"),
    }  # fmt: skip


# Before the call --------------------------------------------------------------------------------------------------------


def _part(head: str, *lines: str) -> list[str]:
    """A heading with its lines, or nothing at all when there is nothing to say."""
    lines = tuple(x for x in lines if x.strip())
    return ["", head, *lines] if lines else []


def _dots(lines: Iterable[str]) -> list[str]:
    return [f"- {x}" for x in lines]


def _pairs(lines: Iterable[str], first: str, second: str) -> list[str]:
    """Lines like: what they say = what you say."""
    out = []
    for one in lines:
        a, _, b = (x.strip() for x in one.partition("="))
        out += [f"- {first}{a}", f"  {second}{b}"] if a and b else [f"- {a or b}"]
    return out


def brief(conn: sqlite3.Connection, brand_id: int, me: profile.Profile, kind: str = "", earlier: Iterable[Mapping[str, Any]] = ()) -> str:
    """One page to read before a call. Only saved facts, your own words and what is left of your `earlier` calls. No model is asked, and no time
    is agreed."""
    b = db.one(conn, "SELECT * FROM brands WHERE id=?", brand_id)
    if not b:
        raise ValueError("There is no such brand.")
    m = me.meet
    kind = kind if kind in m.types else m.first
    facts = db.rows(conn, "SELECT text, source FROM facts WHERE brand_id=? AND active=1 AND kind NOT IN ('email','person') ORDER BY id LIMIT 12", brand_id)
    replies = db.rows(conn, "SELECT text FROM replies WHERE brand_id=? ORDER BY id DESC LIMIT 1", brand_id)
    who = ", ".join(x for x in (b["contact_name"], b["contact_role"]) if x)
    out = [f"Call with {b['name']}", f"Person: {who or 'not known yet'}"]
    out += [f"Kind of call: {profile.MEETS[kind]}, {PURPOSE[kind]}", f"Length: {m.minutes[kind]} minutes, {profile.MODES[m.mode]}"]
    out += [f"Also there from your side: {m.joins}"] if m.joins else []
    out += [f"Free time after it: {m.buffer} minutes"] if m.buffer else []
    out += ["", "Your usual times for calls:", hours(me), "This is only for you. No time is agreed yet, and nobody looked into your calendar."]
    out += _part("Your booking link, if you want to send it:", m.booking_link)
    out += _part("What we know:", *([f"- {f['text']} (from {f['source']})" for f in facts] or ["- Nothing yet. Let Scout read the website first."]))
    out += _part("What they wrote last:", *(r["text"][:600] for r in replies))
    for x in earlier:
        out += _part(f"Your call on {x['day']}:", x["text"])
    out += _part("The problem of your customers:", me.problem)
    out += _part("What you sell:", me.sells)
    out += _part("What you offer:", me.offer or "Not filled in yet.")
    out += _part("Why they pick you:", me.why_us)
    out += _part("Proof you may use:", *(_dots(me.proof) or ["- None saved. Do not invent any."]))
    out += _part("What they may say, and your answer:", *_pairs(me.objections, "They say: ", "You say: "))
    out += _part("What they may ask, and your answer:", *_pairs(me.faqs, "", "Answer: "))
    out += _part("Competitors they may name:", *_dots(me.competitors))
    out += _part("Where you work:", me.service_area)
    out += _part("Languages:", me.languages)
    out += _part("Your price range. Only for your eyes. You alone name a price:", me.price_range)
    out += _part("Money words you never use:", *_dots(me.price_never))
    out += _part("Good questions:", *_dots(m.agenda))
    out += _part("Only you decide this:", *_dots([*profile.ALWAYS_YOURS, *me.approval_rules]))
    return "\n".join([*out, "", "Price, dates and promises: only you decide them, in the call or after it."])


# After the call ---------------------------------------------------------------------------------------------------------


def note_page(me: profile.Profile, kind: str = "") -> str:
    """The empty page for your notes, with the headings you picked."""
    m = me.meet
    questions = [q if q.endswith(("?", ":")) else f"{q}:" for q in m.agenda]
    heads = {
        "simple": ["What was said:", "What you promised:", "What comes next:"],
        "discovery": ["What they need:", *questions, "Do you fit together, and why:", "What you promised:", "What comes next:"],
        "sales": ["What they want:", *questions, "What holds them back:", "Price and deal, decided only by you, the owner:",
                  "What you promised:", "What comes next:"],
        "blank": [],
    }[m.template]  # fmt: skip
    if heads and (kind if kind in m.types else m.first) == "followup":
        heads.insert(0, "What is new since the last call:")
    return "".join(f"{h}\n\n" for h in heads)


def untouched(text: str, me: profile.Profile) -> bool:
    """Is this only an empty page for notes, with nothing written in it? Also when you changed the kind of page in the meantime."""
    words = "".join(text.split())
    pages = (replace(me, meet=replace(me.meet, template=t, types=[k])) for t in profile.NOTES for k in profile.MEETS)
    return any(words == "".join(note_page(p, p.meet.first).split()) for p in pages)
