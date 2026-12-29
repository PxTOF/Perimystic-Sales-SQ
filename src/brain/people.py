"""Who leads a company, and what its customers say, read from its own website. Every name and every sentence stands there word for word. What is
not clear is only a question to you. Nothing here goes online."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any

from . import exclusions, rules
from .profile import Profile

MOST_QUOTES = 5
MOST_TEXT = 100_000  # letters of one page. A giant one made of names would keep the app busy for a long time
_UP = r"[A-Z\u00c0-\u00d6\u00d8-\u00de\u0100-\u017f]"
_CAP = rf"(?:{_UP}\.|{_UP}[^\W\d_]*(?:[-'\u2019][^\W\d_]+)*)"
_NAME = rf"{_CAP}(?:[ \t]{_CAP}){{1,3}}"  # one first name alone could be a lamp
_FOUNDER = r"(?i:co-?\s?founders?|founders?|founding partner)"
_ROLE = rf"(?:{_FOUNDER}|(?i:owners?|ceo|chief executive(?: officer)?|managing director|creative director|director|head of marketing|marketing (?:manager|director)))"
_ROLES = rf"{_ROLE}(?:\s*(?:&|and|,|/)\s*{_ROLE})?"
_GAP = r"(?:\s*[,|:\u2013\u2014\n]\s*|\s+-\s+|\s+(?:is|are) (?:the |our )?|\s*\()"
_BY = re.compile(rf"\b(?i:(co-?founded|founded|established|started|set up)(?: (?:back )?in [\w ]{{3,20}}?)? by) (?P<name>{_NAME})(?:(?:,| and| &) (?P<more>{_NAME}))?")
_BEHIND = re.compile(rf"(?<![\w'\u2019-])(?P<name>{_NAME})(?:(?:,| and| &) (?P<more>{_NAME}))?{_GAP}(?i:the |our |a )?(?P<role>{_ROLES})(?![\w-])")
_BEFORE = re.compile(rf"(?<![\w-])(?P<role>{_ROLES})(?:\s*:\s*|\s*,\s*|\s+|\s*\n)(?P<name>{_NAME})(?:(?:,| and| &) (?P<more>{_NAME}))?")
_GONE = re.compile(r"\b(?:former|formerly|late|ex|previous|previously|until|passed away|stepped down|retired|left us|sold (?:it|the))\b|\bex-", re.I)
_ELSEWHERE = re.compile(r"\s*(?:of|at|from|bei|de)\s+(?!(?:the |our )?(?:brand|company|studio|shop|store|business|label|house)\b)(.{1,60})", re.I)
# "Robin Sample, Founder, Acme Foods" may lead another company, so it is only a question.
_OTHER_HOUSE = re.compile(rf"[ \t]*[,|@\u2013\u2014-][ \t]*(?:the )?({_UP}[^\n.!?]{{1,60}})")
_OURS = re.compile(r"\b(?:we|us|our|i|my|(?:the|this) (?:brand|company|studio|shop|store|business|label|house|workshop))\b", re.I)
_NO_NAME = frozenset(
    "founder founders cofounder owner owners ceo director team story about our the meet hi hello and we i us my your you contact press shop store studio ltd limited inc llc gmbh "
    "co company brand group media agency web design by with in on at for from first name last lorem ipsum read more view all home new customer customers clients happy verified "
    "buyer january february march april may june july august september october november december monday tuesday wednesday thursday friday saturday sunday creative managing "
    "marketing head chief executive officer award awards photo photos image images instagram facebook linkedin school college university foundation church museum street road "
    "city united kingdom states europe india germany france italy spain portugal london berlin paris york los angeles".split()
)
_SAMPLES = frozenset(("john doe", "jane doe", "john smith", "jane smith", "first last", "lorem ipsum"))
_TITLES = frozenset("mr mrs ms miss dr prof professor sir chef".split())


@dataclass(frozen=True)
class Person:
    name: str
    role: str
    source: str
    quote: str  # the words around the name, so you see why
    clear: bool  # says the website itself that this person leads this company?


def _name(raw: str, brand: str) -> str:
    """A name of two to four words, or nothing. The brand's own name and the words of a page are no person."""
    words = raw.replace("\u2019", "'").split()
    while words and words[0].strip(".").casefold() in _TITLES | {"i'm", "meet", "hi", "hello", "our", "the", "by", "and"}:
        words = words[1:]
    name = " ".join(words)
    low = [w.strip(".,'").casefold() for w in words]
    if not 2 <= len(words) <= 4 or len(name) > 60 or any(w in _NO_NAME for w in low) or name.casefold() in _SAMPLES:
        return ""
    if name.isupper():
        name = name.title()
    if set(low) <= set(brand.casefold().split()) or exclusions.spoken(name) == exclusions.spoken(brand) or not any(len(w) > 2 for w in low):
        return ""
    return name


def _role(raw: str) -> str:
    role = re.sub(r"\s+", " ", raw).strip().casefold()
    role = re.sub(r"\bco-?\s?founders?\b", "co-founder", role)
    return re.sub(r"\b(founder|owner)s\b", r"\1", role).replace("ceo", "CEO")


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else [value] if value else []


def _said(value: Any) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


def _from_data(data: Iterable[Mapping[str, Any]], brand: str, url: str) -> Iterator[Person]:
    """The page tells machines who founded it. That is as clear as it gets, but only for the company itself."""
    for thing in data:
        called = _said(thing.get("name"))
        for key in ("founder", "founders", "employee", "employees"):
            for one in _list(thing.get(key))[:10]:
                raw = _said(one.get("name")) if isinstance(one, dict) else _said(one)
                role = _said(one.get("jobTitle")) if isinstance(one, dict) else ""
                role = _role(role) if re.fullmatch(_ROLES, role) else "founder" if key.startswith("founder") else ""
                if role and (name := _name(raw, brand)):
                    yield Person(name, role, url, f"{called or brand}: {role} {name}", not called or exclusions.says(brand, called) or exclusions.says(called, brand))


def _from_text(text: str, brand: str, url: str) -> Iterator[Person]:
    text, taken = text[:MOST_TEXT], set()
    for how in (_BY, _BEHIND, _BEFORE):
        for m in how.finditer(text):
            if how is _BEHIND:
                taken.add(m.start("role"))
            elif how is _BEFORE and m.start("role") in taken:  # "Mira Sample, Founder" and a name in the next line is somebody else
                continue
            first, last = max(0, m.start() - 400), m.end() + 400
            start = max(text.rfind("\n", first, m.start()) + 1, text.rfind(". ", first, m.start()) + 1, first)
            ends = [e for e in (text.find("\n", m.end(), last), text.find(". ", m.end(), last)) if e >= 0]
            around = " ".join(text[start : min(ends, default=last)].split())
            tail = _ELSEWHERE.match(text[m.end() : m.end() + 80])
            if tail and not exclusions.says(tail[1], brand):  # "Anna Lee, owner of another shop" wrote a review
                continue
            role = _role(m["role"]) if how is not _BY else "founder"
            clear = not _GONE.search(around) and bool(how is not _BY or exclusions.says(around, brand) or _OURS.search(around))
            if how is not _BY and not re.search(r"founder", role):
                clear = clear and bool(exclusions.says(around, brand) or _OURS.search(around))
            house = _OTHER_HOUSE.match(text[m.end() : m.end() + 80]) if how is _BEHIND else None
            clear = clear and (not house or bool(exclusions.says(house[1], brand)))
            for raw in (m["name"], m["more"]):
                if raw and (name := _name(raw, brand)):
                    yield Person(name, role, url, around[:300], clear)


def leaders(sheets: Iterable[Any], brand: str) -> list[Person]:
    """Everybody whom the pages name as founder, owner or head, each one time. The clear ones come first."""
    found: dict[str, Person] = {}
    for s in sheets:
        said = " ".join(" ".join(s.quotes).split())
        for one in (*_from_data(s.data, brand, s.url), *_from_text(s.text, brand, s.url)):
            key = exclusions.spoken(one.name)
            if one.name in said and one.quote in said:  # a customer signs with a name and a role too
                continue
            if key not in found or one.clear and not found[key].clear:
                found[key] = one
    return sorted(found.values(), key=lambda p: not p.clear)[:5]


# What customers say ----------------------------------------------------------------------------------------------------


def _plain(word: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", word.casefold()) if c.isalnum())


# Words of the shop in the box around the reviews: the heading, a button, and what it says about itself.
_NO_QUOTE = re.compile(
    r"\b(?:our|your|these|all|happy|other|real|verified) (?:\w+ )?(?:customers?|clients?|buyers?|community|fans)\b|\b(?:customers?|clients?|people|fans|others|they) (?:say|think|are saying)\b"
    r"|\breviews?\b|\btestimonials?\b|\b(?:read|see|show|load|view) (?:more|all|less)\b|\b(?:loved|trusted) by (?:\w+ )?(?:thousands|hundreds|many|people|customers|families|over|more)\b"
    r"|\bbe the first\b|\bbased on \d|\brated\b|\bwhy (?:people|customers)\b|\bshop (?:now|all)\b|\badd(?:ed)? to\b|\bsign up\b"
    r"|\b(?:we|our team) (?:\w+ )?(?:make|pour|design|craft|create|offer|ship|believe|promise|use only)\b", re.I,
)  # fmt: skip


def _fit(sentence: str, known: set[str]) -> bool:
    """A whole sentence about the thing itself. No price, no promise of health, no contact, and no word that could be somebody's name."""
    words = sentence.split()
    if not 5 <= len(words) <= 25 or len(sentence) > 200 or re.search(r"[@<>{}\[\]\"\u201c\u201d]|https?:|www\.|\d{5}", sentence):
        return False
    if _NO_QUOTE.search(sentence) or rules.money(sentence, Profile()) or rules.HEALTH.search(sentence) or re.search(r"\b(?:refund|deliver\w*|shipping|parcel|customer service|discount|price|cheap|expensive)\b", sentence, re.I):
        return False
    return not any(w[:1].isupper() and _plain(w) not in known | {"i", "im", "ive", "id", "ill"} for w in words[1:])


def quotes(sheets: Iterable[Any], brand: str) -> list[tuple[str, str]]:
    """Up to five sentences of customers, word for word, each with its page. The name of the customer is never kept."""
    found: list[tuple[int, str, str]] = []
    for s in sheets:
        said: list[tuple[str, str]] = [("", x) for x in s.quotes]
        for thing in s.data:
            kinds = {str(k).rsplit("/", 1)[-1].casefold() for k in _list(thing.get("@type"))}
            product = _said(thing.get("name")) if "product" in kinds else ""
            for r in ([thing] if "review" in kinds else []) + _list(thing.get("review"))[:30]:
                if isinstance(r, dict):
                    about = r.get("itemReviewed")
                    said.append((product or _said(about.get("name")) if isinstance(about, dict) else product, _said(r.get("reviewBody"))))
        for product, body in said[:60]:
            known = {_plain(w) for w in f"{product} {brand}".split()}
            fits = [x for x in re.split(r"(?<=[.!?])\s+|\n", body[:2000]) if _fit(x.strip(), known)]
            if fits:
                named = known - {_plain(w) for w in brand.split()}
                best = max(fits, key=lambda x: (len(named & {_plain(w) for w in x.split()}), min(len(x.split()), 14)))
                about = f" about {product}" if product and len(product) <= 60 else ""
                found.append((bool(about), f'A customer wrote{about}: "{best.strip()}"', s.url))
    out: dict[str, str] = {}
    for _, text, url in sorted(found, key=lambda x: -x[0]):
        out.setdefault(text, url)
    return list(out.items())[:MOST_QUOTES]
