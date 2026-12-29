"""Why now? What a company's own website says about itself in these days: an open job for videos or social media, a call for creators, something new in the
shop, a piece of news. It gives a reason to write, and it puts the companies in order. It uses fixed patterns and no AI, so unusual words are missed."""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from datetime import date
from typing import Any

from . import clock

POINTS = {"job": 3, "creators": 2, "launch": 2, "news": 1}
FRESH, HALF, OLD = 7, 30, 90  # days. Fresh news count more, older news count half, and very old news count nothing
NEW_DAYS = 30  # so old may a piece of news be when Scout finds it
WHY = {"job": "Open job", "creators": "Looks for creators", "launch": "New", "news": "News"}
_MONTHS = {m: n for n, names in enumerate(("january jan", "february feb", "march mar", "april apr", "may", "june jun", "july jul", "august aug",
                                           "september sept sep", "october oct", "november nov", "december dec"), 1) for m in names.split()}  # fmt: skip
_MONTH = "|".join(sorted(_MONTHS, key=len, reverse=True))
_DAY = re.compile(rf"\b(?:(?P<y>20\d\d)-(?P<m>\d\d)-(?P<d>\d\d)|(?P<d1>\d{{1,2}})(?:st|nd|rd|th)?\.? (?P<m1>{_MONTH})\.?,? (?P<y1>20\d\d)|(?P<m2>{_MONTH})\.? (?P<d2>\d{{1,2}})(?:st|nd|rd|th)?,? (?P<y2>20\d\d))\b", re.I)
_FIELD = r"(?:social media|content|video|marketing|brand|creative|photo(?:graphy)?|graphic|motion|influencer|community)"
_JOB = re.compile(
    rf"\b(?:(?:senior|junior|head of|lead) )?(?:{_FIELD}(?: (?:and|&) \w+)? (?:manager|creator|producer|editor|lead|specialist|director|coordinator|executive|designer|strategist|assistant"
    rf"|intern)|videographer|photographer|copywriter|head of (?:marketing|content|social media|creative))\b", re.I,
)  # fmt: skip
_CLOSED = re.compile(r"\b(?:no (?:open|current)|not hiring|position (?:is )?(?:filled|closed)|currently no|closed)\b", re.I)
_CREATORS = re.compile(
    r"\bwe(?:'re| are) (?:always |now )?looking for (?:[\w-]+ ){0,3}(?:creators?|influencers?|ambassadors?)\b|\b(?:join|apply (?:to|for)) (?:our|the) (?:[\w-]+ )?(?:creators?|ambassadors?"
    r"|influencers?|ugc) (?:program(?:me)?|community|team|club)\b|\b(?:creators?|influencers?|ambassadors?) wanted\b|\bbecome (?:an?|our) (?:[\w-]+ )?(?:ambassador|creator)\b", re.I,
)  # fmt: skip
_NEWS = re.compile(r"\b(?:launch\w*|introducing|new (?:collection|range|line|flavou?rs?|shop|store|studio|website|product)|opens?|opening|now open|awards?|wins?|won|winner|collaborat\w*|partnership)\b", re.I)


def day_in(text: str) -> str:
    """The first whole date in the text, as 2026-12-24. Dates of numbers only are left out, because 03/04 can be two days."""
    if not (m := _DAY.search(text)):
        return ""
    y, mo, d = (m["y"], m["m"], m["d"]) if m["y"] else (m["y1"], m["m1"], m["d1"]) if m["y1"] else (m["y2"], m["m2"], m["d2"])
    try:
        return date(int(y), _MONTHS.get(mo.lower()) or int(mo), int(d)).isoformat()
    except ValueError:
        return ""


def age(day: str) -> int:
    """Whole days since this day. A day to come has a number below zero."""
    return (date.fromisoformat(clock.today()) - date.fromisoformat(day[:10])).days


def _recent(day: str) -> bool:
    return bool(day) and 0 <= age(day) <= NEW_DAYS


def _headlines(sheet: Any) -> Iterator[tuple[str, str]]:
    """(headline, day) of the news on this page: what it tells machines, or a line next to a date."""
    for thing in sheet.data:
        kinds = thing.get("@type")
        kinds = {str(k).rsplit("/", 1)[-1].lower() for k in (kinds if isinstance(kinds, list) else [kinds]) if k}
        if kinds & {"article", "newsarticle", "blogposting"} and isinstance(thing.get("headline"), str) and isinstance(thing.get("datePublished"), str):
            yield " ".join(thing["headline"].split()), day_in(thing["datePublished"][:10])
    lines = sheet.text.split("\n")
    days = {n: day for n, line in enumerate(lines) if len(line) <= 60 and (day := day_in(line))}
    for n in sorted({n + step for n in days for step in (-1, 1)} - set(days)):
        if 0 <= n < len(lines) and 3 <= len(lines[n].split()) <= 16 and not day_in(lines[n]):
            yield lines[n], min(days[at] for at in (n - 1, n + 1) if at in days)  # between two dates nobody knows which one it is, so the older one counts


def found(sheets: Iterable[Any]) -> list[tuple[str, str, str, str, str]]:
    """(kind, text, page, words of the page, day) of what is going on there now."""
    out: dict[str, tuple[str, str, str, str, str]] = {}
    for s in sheets:
        lines = s.text.split("\n")
        if s.kind == "jobs":
            for line in lines:
                if len(line) <= 90 and (m := _JOB.search(line)) and not _CLOSED.search(line):
                    role = " ".join(m[0].split()).title() if m[0].islower() or m[0].isupper() else " ".join(m[0].split())
                    out.setdefault(f"job {role.casefold()}", ("job", f"There is an open job on the website: {role}.", s.url, line, ""))
        if s.kind in ("creators", "home", "jobs", "news"):
            for line in lines:
                if (m := _CREATORS.search(line)) and not _CLOSED.search(line):
                    out.setdefault("creators", ("creators", "The website says that they look for creators to work with.", s.url, m[0], ""))
                    break
        if s.kind in ("news", "press"):
            for headline, day in _headlines(s):
                if _recent(day) and _NEWS.search(headline) and len(headline) <= 160 and '"' not in headline:
                    out.setdefault(f"news {headline.casefold()}", ("news", f'News on the website: "{headline}"', s.url, headline, day))
    ones = list(out.values())
    return [x for k, most in (("job", 2), ("creators", 1), ("news", 2)) for x in [o for o in ones if o[0] == k][:most]]


def too_old(fact: Mapping[str, Any], most: int = 60) -> bool:
    """News from two months ago are no reason to write any more."""
    return fact["kind"] in POINTS and age(fact["day"] or fact["created_at"]) > most


def score(facts: Sequence[Mapping[str, Any]], contact: bool) -> float:
    """How good the moment is. Each kind counts one time, with its best fact. An address that is ready counts a little too."""
    best: dict[str, float] = {}
    for f in facts:
        if points := POINTS.get(f["kind"]):
            days = age(f["day"] or f["created_at"])
            worth = 0 if days > OLD else points / 2 if days > HALF else points + (1 if f["day"] and days <= FRESH else 0)
            best[f["kind"]] = max(best.get(f["kind"], 0), worth)
    total = sum(best.values())
    return total + 0.5 if total and contact else total


def why(facts: Sequence[Mapping[str, Any]]) -> list[str]:
    """The reasons in plain words, the best first."""
    good = sorted((f for f in facts if f["kind"] in POINTS and not too_old(f, OLD)), key=lambda f: -POINTS[f["kind"]])
    return list(dict.fromkeys(f["text"] for f in good))[:2]
