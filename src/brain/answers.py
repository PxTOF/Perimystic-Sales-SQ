"""Your answers about your company, as pieces for the search of Ask your Brain. They are read fresh for each question and are never kept
in the search file. Your price range and the names on your do-not-contact list are private: you find them here, and no AI gets them."""

from __future__ import annotations

import re
from typing import Any

from . import exclusions, profile, teach

MARK = "question:"  # in front of the name of the question. A note always ends in .md or .txt, so the two never mix
PRIVATE = ("price_range",)
PAIRS = ("faqs", "objections")  # question = answer, one on each line. Each line is a piece of its own, so an answer is found alone


def _example(me: profile.Profile, box: teach.Box, text: str) -> bool:
    """Are these the words of our invented studio? Ready words that you can click, and the question at the end, may really be yours, but
    not while the settings still carry the name, the owner or the offer of the studio."""
    if text != teach._text(profile.EXAMPLE.get(box.name, "")):
        return False
    studio = any(teach._text(getattr(me, f)) == profile.EXAMPLE[f] for f in teach._OWN)
    return studio or not (box.name == "call_to_action" or set(text.splitlines()) <= set(box.chips))


def _line(label: str, text: str) -> str:
    return f"{label}{'' if label[-1] in '?:' else ':'}{chr(10) if chr(10) in text else ' '}{text}"


def _names() -> str:
    """Everybody on the do-not-contact list, each one a paragraph, so no name is cut in two. The page says on top when the list cannot be read."""
    try:
        rows = exclusions.read()
    except ValueError:
        return ""
    return "\n\n".join(", ".join(v for v in r.values() if v) for r in rows)


def pieces() -> list[dict[str, Any]]:
    """{title, text, file, private} for each answer that you gave, with the words of right now."""
    try:
        me = profile.load()
    except ValueError:  # the page says on top that the settings cannot be read
        return []
    out = []
    for q in teach.QUESTIONS:
        now, given = teach.values(me, q.name), {False: [], True: []}
        for box in q.boxes:
            text = now[box.name]
            if not text or box.name == "minutes" or _example(me, box, text):
                continue
            if box.name in PAIRS:
                out += [{"title": q.short, "text": re.sub(r"\s*=\s*", "\n", x, count=1).strip(), "file": f"{MARK}{q.name}", "private": False} for x in text.splitlines()]
            else:
                given[box.name in PRIVATE].append(_line(box.label, text))
        if q.name == "call" and given[False]:  # the usual length of a call is not an answer, so it only stands next to one
            given[False].append(f"The first call takes {now['minutes']} minutes.")
        if q.name == "contact" and (names := _names()):
            given[True].append(_line("On your do-not-contact list", names))
        out += [{"title": q.short, "text": "\n".join(lines), "file": f"{MARK}{q.name}", "private": private} for private, lines in given.items() if lines]
    return out
