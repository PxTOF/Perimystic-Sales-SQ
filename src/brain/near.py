"""Is this company somebody from your do-not-contact list, written another way? The list itself stops every exact match. Here a name that is only
almost the same becomes a question to you. Until you answer it, nothing is written to this company and no email to it gets a yes."""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Mapping, Sequence
from functools import lru_cache
from typing import Any

from . import clock, db, exclusions

KIND = "near"  # of the rows in the table asks
WAITS = "This company looks like one on your do-not-contact list. Open its page and say if it is another company."
_ENDINGS = frozenset("co company official online store stores shop label brand brands studio studios pvt private ltd limited llp llc inc gmbh plc srl india".split())
_TITLES = frozenset("mr mrs ms miss dr prof sir shri sri smt ca er adv late".split())
_FRONTS = frozenset("www shop store en us uk eu in m de fr es it".split())
# The part of a domain that belongs to a country and to no company, like co.uk.
SECOND = re.compile(r"(?:com?|org|net|ac|gov|edu|ltd|plc|me|or|ne|gen|firm|ind|nom|web)\.[a-z]{2}")
_SPOKEN = tuple((re.compile(rx), to) for rx, to in (
    (r"x|ksh", "ks"), (r"ee|ea|ie(?=s?$)", "i"), (r"oo", "u"), (r"ow|ou|au", "o"), (r"ai|ay|ei|ey", "e"), (r"sh|z(?=h)", "s"), (r"ch", "c"), (r"ck|q", "k"),
    (r"ph", "f"), (r"w", "v"), (r"z", "j"), (r"y", "i"), (r"(?<=[bcdfgjkpt])h", ""), (r"(.)\1+", r"\1"),
))  # fmt: skip


@lru_cache(maxsize=20_000)
def _key(text: str) -> str:
    """The part of a name that tells it apart. claymoon.official, The Clay Moon Co and Clay & Moon Ltd all give claymoon."""
    words = [w for w in exclusions.spoken(re.sub(r"[._-]+", " ", text)).split() if w not in ("n",)]
    words = words[1:] if len(words) > 1 and words[0] == "the" else words
    while len(words) > 1 and words[-1] in _ENDINGS:
        words = words[:-1]
    whole = "".join(words)
    end = next((e for e in _ENDINGS if len(e) > 3 and whole.endswith(e) and len(whole) - len(e) > 2), "")
    return whole.removesuffix(end)


@lru_cache(maxsize=20_000)
def _sound(text: str) -> str:
    """How a name sounds, so Lakshmi and Laxmi are the same. Much is lost on purpose, because it only ever leads to a question."""
    out = []
    for word in exclusions.spoken(re.sub(r"[._-]+", " ", text)).split():
        for rx, to in _SPOKEN:
            word = rx.sub(to, word)
        out.append(word[:1] + word[1:].removesuffix("a"))
    return "".join(out).removesuffix("s")


def _one_apart(a: str, b: str) -> bool:
    """One letter added, left out or changed."""
    short, long = sorted((a, b), key=len)
    if len(long) - len(short) > 1 or a == b:
        return False
    same = next((i for i, (x, y) in enumerate(zip(short, long, strict=False)) if x != y), len(short))
    return short[same + (len(short) == len(long)) :] == long[same + 1 :]


def _sounds(a: str, b: str) -> bool:
    x, y = _sound(a), _sound(b)
    return len(x) > 3 and x == y or min(len(x), len(y)) >= 8 and len(x) != len(y) and x[0] == y[0] and _one_apart(x, y)


def close(a: str, b: str) -> bool:
    """Two names of companies that may be one. Short names must be equal, because three or four letters stand inside many other words. Shop 21 and
    Shop 22 are two shops."""
    if re.findall(r"\d+", a) != re.findall(r"\d+", b):
        return _key(a) == _key(b) != ""
    short, long = sorted((_key(a), _key(b)), key=len)
    if len(short) < 3:
        return False
    return short == long or _sounds(short, long) or _sounds(a, b) or len(short) >= 6 and (short in long or short[0] == long[0] and _one_apart(short, long))


def maybe_same(a: str, b: str) -> bool:
    """May two brands on your own list be one? Only the same name without its ending, or the same sound. One other letter is another brand here."""
    if re.findall(r"\d+", a) != re.findall(r"\d+", b):
        return False
    x, y = _key(a), _key(b)
    return len(x) > 2 and x == y or len(_sound(a)) > 3 and _sound(a) == _sound(b)


def same_person(a: str, b: str) -> bool:
    """May two names be one person? An initial may stand for a word, one may leave the middle out. One word alone says too little."""
    one, two = ([w for w in exclusions.spoken(x).split() if w not in _TITLES] for x in (a, b))
    if min(len(one), len(two)) < 2:
        return False

    def fits(x: str, y: str) -> bool:
        return x == y or x[0] == y[0] and (min(len(x), len(y)) == 1 or min(len(x), len(y)) > 3 and _one_apart(x, y)) or min(len(x), len(y)) > 2 and _sound(x) == _sound(y)

    whole = max(len(one[-1]), len(two[-1])) > 1 and any(len(w) > 1 and w in two for w in one)
    return whole and (fits(one[0], two[0]) and fits(one[-1], two[-1]) or fits(one[0], two[-1]) and fits(one[-1], two[0]))


def _label(site: str) -> str:
    """claymoon for https://www.claymoon.example.com"""
    parts = exclusions.domain(site).split(".")
    parts = parts[: -2 if len(parts) > 2 and SECOND.fullmatch(".".join(parts[-2:])) else -1]
    return next((p for p in parts if p not in _FRONTS), parts[-1] if parts else "")


def _where(row: Mapping[str, str]) -> str:
    """The name of the row as you know it."""
    return row["brand"] or row["person"] or row["domain"] or row["instagram"] or row["email"]


@lru_cache(maxsize=5000)
def _found(name: str, insta: str, site: str, mail: str, person: str, listed: tuple[tuple[str, ...], ...]) -> tuple[int, ...]:
    mine = [x for x in (name, insta, _label(site)) if x]
    hosts = {h for h in (exclusions.domain(site), exclusions.mailbox(mail).rpartition("@")[2]) if h and not exclusions._shared(h)}
    out = []
    for n, cells in enumerate(listed):
        r = dict(zip(exclusions.HEADER, cells, strict=True))
        theirs = [x for x in (r["brand"], exclusions.handle(r["instagram"]), _label(r["domain"])) if x]
        host = exclusions.mailbox(r["email"]).rpartition("@")[2]
        same_house = host in hosts and not re.search(r"\bcame back\b|\bbounce", r["reason"], re.I)  # a dead address is no word of theirs
        if any(close(a, b) for a in theirs for b in mine) or same_house or r["person"] and person and same_person(r["person"], person):
            out.append(n)
    return tuple(out)


def rows(b: Mapping[str, Any], listed: Sequence[Mapping[str, str]]) -> list[Mapping[str, str]]:
    """The rows of your list that may mean this company."""
    if not listed:
        return []
    cells = tuple(tuple(r[k] for k in exclusions.HEADER) for r in listed)
    return [listed[n] for n in _found(b["name"], b["instagram"] or "", b["website"] or b["domain"] or "", b["contact_email"] or "", b["contact_name"] or "", cells)]


def _candidate(row: Mapping[str, str]) -> str:
    return "|".join(exclusions.same_key(row))


def question(conn: sqlite3.Connection, b: Mapping[str, Any], listed: Sequence[Mapping[str, str]] | None = None) -> dict[str, str]:
    """{"who", "why", "candidate"} of the first row that you did not decide about, or nothing. A list that cannot be read is raised."""
    listed = exclusions.read() if listed is None else listed
    if not (found := rows(b, listed)):
        return {}
    known = {r["candidate"] for r in db.rows(conn, "SELECT candidate FROM asks WHERE brand_id=? AND kind=?", b["id"], KIND)}
    return next(({"who": _where(r), "why": r["reason"], "candidate": key} for r in found if (key := _candidate(r)) not in known), {})


def another(conn: sqlite3.Connection, brand_id: int, candidate: str) -> None:
    """You said that it is another company. That is remembered for this company and this row."""
    conn.execute("INSERT OR REPLACE INTO asks(brand_id,kind,candidate,answer,at) VALUES (?,?,?,'no',?)", (brand_id, KIND, candidate, clock.iso()))


def waiting(conn: sqlite3.Connection) -> set[int]:
    """The companies that wait for this answer."""
    try:
        listed = exclusions.read()
    except ValueError:
        return set()
    return {b["id"] for b in db.rows(conn, "SELECT * FROM brands WHERE status IN ('new','good')") if question(conn, b, listed)} if listed else set()
