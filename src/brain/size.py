"""How big a brand is, and how many Instagram followers you saw. The size comes only from a sentence that states a yearly revenue. The app
never guesses it, never takes it from staff or followers, never changes one currency into another and never opens Instagram."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import unicodedata
from collections.abc import Iterable, Mapping
from datetime import date
from decimal import Decimal
from typing import Any

from . import clock, db, exclusions, profile
from .profile import Profile

OK, SMALL, BIG, UNKNOWN = "ok", "too small", "too big", "unknown"
MOST_EVIDENCE = 400  # letters of one sentence
MOST_SOURCE = 300
LEAST = 1000  # Scout takes no smaller sum for a yearly revenue. "Annual sales: now $19" is a price
NO_REVENUE = "Nobody saved a sentence that states the yearly revenue of this brand."
LOOK_FIRST = "Look at Instagram by hand first, and write down the followers you see."

# An amount of money ----------------------------------------------------------------------------------------------------

_SCALES = {"thousand": 10**3, "k": 10**3, "million": 10**6, "mio": 10**6, "mln": 10**6, "mn": 10**6, "m": 10**6, "billion": 10**9, "bn": 10**9,
           "b": 10**9, "lakh": 10**5, "lac": 10**5, "crore": 10**7, "cr": 10**7}  # fmt: skip
_INDIAN = ("lakh", "lac", "crore", "cr")
# Only different ways to write one currency. No rate, so no currency ever becomes another one.
_CALLED = {
    "usd": ("$", "us$", "usd$", "dollar", "dollars", "us dollar", "us dollars"), "eur": ("\u20ac", "euro", "euros"), "gbp": ("\u00a3", "pound", "pounds"),
    "inr": ("\u20b9", "rs", "rupee", "rupees", "indian rupee", "indian rupees"), "aud": ("a$", "au$"), "cad": ("c$", "ca$"), "nzd": ("nz$",),
    "hkd": ("hk$",), "sgd": ("s$", "sg$"),
}  # fmt: skip
# A sign or a word that more than one country uses. The app reads it as the first one, says so, and lets you name another one.
_SHARED = {"usd": ("aud", "cad", "nzd", "sgd", "hkd", "twd", "mxn", "ars", "clp", "cop"), "gbp": ("egp",), "inr": ("pkr", "lkr", "npr", "bdt")}
_CLEAR = re.compile(r"(?<![a-z])(?:usd?|gbp|inr|indian)(?![a-z])|[\u20b9\u00a3]", re.I)
_SAME = {word: code for code, words in _CALLED.items() for word in words}
_CODES = (
    "(?-i:USD|EUR|GBP|INR|AUD|CAD|NZD|SGD|HKD|CHF|SEK|NOK|DKK|PLN|CZK|HUF|RON|TRY|ILS|JPY|CNY|KRW|AED|SAR|QAR|KWD|ZAR|NGN|KES|EGP|BRL|MXN|IDR|MYR"
    "|THB|PHP|VND|PKR|BDT|LKR|NPR)"
)
_SIGN = r"(?:(?<![a-z])[a-z]{0,3}\$|[\u20a0-\u20cf\u00a3\u00a5\u0e3f])"
# 1 200 000 and 1'200'000 and 1,200,000. It is all of a number or nothing, so an unknown way to write one never becomes its first digits.
_PART = r"(?:[.,]\d{1,2}(?!\d))?"
_NUMBER = rf"(?>\d{{1,3}}(?: \d{{3}}(?!\d))+{_PART}|\d{{1,3}}(?:'\d{{3}}(?!\d))+{_PART}|\d+(?:[.,]\d+)*)(?!['.,_]?\d)"
AMOUNT = re.compile(
    rf"(?<![\w.,])(?<!\d')(?:(?P<before>{_SIGN}|{_CODES}|rs\.?) ?)?(?P<number>{_NUMBER})(?:[ -]?(?P<scale>thousand|million|billion|lakh|lac|crore)s?\b"
    rf"|[ -]?(?P<short>mio|mln|mn|bn|cr|[kmb])\b)?\+?(?: ?(?P<after>(?:us |indian )?(?:dollars?|rupees?)|euros?|pounds?(?! of)|{_CODES}|rs)\b| ?(?P<sign>{_SIGN}))?",
    re.I,
)
# After an amount without a currency may only stand one of these. So "2 million candles" is no money.
_NO_THING = re.compile(r"\s*(?:$|[.,;:!?)(]|(?:in|a|an|per|for|last|each|every|of|and|with|as|is|was|annual(?:ly)?|yearly|revenues?|turnover)\b)", re.I)


def _fold(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text or "").replace("\u2019", "'").split())


def currency(word: str) -> str:
    """USD, $ and dollars become the same word. A word that nobody knows here stays as it is."""
    word = _fold(word).casefold().strip(". ")
    return _SAME.get(word, word)


def _whole(number: str, scaled: bool) -> Decimal:
    """2,500,000 and 25,00,000 and 3.000.000 are whole numbers. 2.5 and 2,5 have a part behind the point."""
    number = re.sub("[ ']", "", number)
    marks = [c for c in number if c in ".,"]
    if not marks:
        return Decimal(number)
    front, last, end = number.rpartition(marks[-1])
    part = (  # is the last mark a point with a part behind it?
        len(set(marks)) == 2 or len(marks) == 1 and (len(end) != 3 or last == "." and scaled)
    )
    return Decimal(f"{re.sub('[.,]', '', front)}.{end}") if part else Decimal(re.sub("[.,]", "", number))


def _read(m: re.Match[str]) -> tuple[Decimal, str]:
    """(amount, currency) of one match. Lakh and crore without a currency are rupees."""
    scale = (m["scale"] or m["short"] or "").lower()
    money = currency(m["before"] or m["after"] or m["sign"] or "") or ("inr" if scale in _INDIAN else "")
    return _whole(m["number"], bool(scale)) * _SCALES.get(scale, 1), money


def amounts(text: str) -> list[tuple[int, str, str]]:
    """(amount, currency, words) of every sum of money in the text. A bare number is no sum."""
    text, out = _fold(text), []
    for m in AMOUNT.finditer(text):
        named = m["before"] or m["after"] or m["sign"]
        if named or m["scale"] and _NO_THING.match(text, m.end()) or (m["short"] or "").lower() == "cr":
            amount, money = _read(m)
            out.append((int(amount), money, m[0].strip()))
    return out


def typed(value: str) -> tuple[int, str]:
    """(amount, currency) of what you wrote in a box: 2,000,000 or 2.5 crore or EUR 3 million. (0, "") when it is empty."""
    value = _fold(value)
    if not value:
        return 0, ""
    if not (m := AMOUNT.fullmatch(value)):
        raise ValueError(f'This is not an amount: "{value[:40]}". Write it like 2,000,000 or 2 million.')
    amount, money = _read(m)
    if not 0 < amount <= profile.MOST_MONEY:
        raise ValueError("Write an amount above zero, like 2,000,000.")
    if amount != int(amount):
        raise ValueError(f'This is not a whole number: "{value[:40]}". Write it like 2,500,000 or 2.5 million.')
    return int(amount), money


def _clash(words: str, said: str, named: str) -> bool:
    """Does this amount clearly have another currency than the named one? A $ alone can also be the dollar of another country."""
    if said == "inr" and not re.search("inr|rs|rupee|\u20b9", words, re.I):  # lakh and crore alone name no currency
        return False
    known = re.fullmatch("[a-z]{3}", said) and re.fullmatch("[a-z]{3}", named)
    return bool(known) and said != named and (named not in _SHARED.get(said, ()) or bool(_CLEAR.search(words)))


def shown(money: str) -> str:
    return money.upper() if len(money) <= 3 else money


def called(amount: int, money: str) -> str:
    """Like 2,000,000 USD."""
    return f"{amount:,} {shown(money)}".strip()


# A sentence that states a yearly revenue ---------------------------------------------------------------------------------

_REVENUE = re.compile(r"\b(?:revenues?|turnover|(?:annual|yearly) sales)\b", re.I)
_YEARLY = re.compile(r"\b(?:annual|annually|yearly|(?:a|per|each|every|last|fiscal|financial|whole|full) year|per annum|p\.a\.|fy ?'?\d{2,4})\b", re.I)
_IN_YEAR = re.compile(r"\b(?:in|for) (?:19|20)\d\d\b|\b(?:19|20)\d\d (?:revenues?|turnover)\b", re.I)
_BEGAN = re.compile(r"\b(?:since|found\w*|start\w*|open\w*|began|launch\w*)\b", re.I)
_LABEL = re.compile(r"(?:annual|yearly) (?:revenues?|turnover|sales)(?: \([^()]{1,30}\))? ?[:=]", re.I)
_OURS = re.compile(r"\b(?:we|our|the (?:company|business|brand|studio|firm|group|shop))\b", re.I)
# One of these words, and the sentence may speak about something else: money from investors, a plan, a customer, another time.
_ELSE = re.compile(
    # money that is given away, spent, lost or paid back, a change of the revenue, a part of it, and a shop that sells something
    r"\b(?:giv(?:e|es|en|ing)|gave|charit\w*|spen[dt]\w*|pay(?:s|ing|ments?)?|paid|cost\w*|expens\w*|refund\w*|los(?:e|es|ing|t|s|ses)|fell|fall\w*|drop\w*"
    r"|gr(?:ow\w*|ew)|ris(?:e|es|en|ing)|rose|gain\w*|jump\w*|climb\w*|shr[aiu]nk\w*|cut|down|up|from|percent|per cent|share|part|half|third|quarter"
    r"|shop (?:our|the|all|now)|of (?:our|its|the|this|that) (?:(?:total|whole|annual|yearly) )*(?:revenues?|turnover|sales))\b|%|"
    # and all the rest
    r"\b(?:fund(?:s|ed|ing|rais\w*)?|rais(?:e|ed|es|ing)|invest\w*|valu(?:ed|ation\w*)|worth|seed|series [a-e]|loans?|grants?|debts?|budgets?|tax(?:es)?"
    r"|goals?|targets?|aim\w*|plan(?:s|ned|ning)?|hop(?:e|es|ing)|want\w*|wish\w*|dream\w*|expect\w*|forecast\w*|project(?:ed|ion\w*|s)|estimat\w*|potential|possible"
    r"|will|would|could|can|may|might|should|if|soon|next year|on track|run[- ]rate|to (?:reach|hit|make|grow|get|pass)|reaching"
    r"|customers?|clients?|sellers?|merchants?|members?|users?|partners?|suppliers?|competitors?|helps?|helped|helping|their|your|you|which|whose|who|parent"
    r"|market|industry|sector|staff|employees?|team|people|salar(?:y|ies)|pric\w*|profits?|donat\w*|follower\w*|average"
    r"|month(?:s|ly)?|quarter\w*|week(?:s|ly)?|day(?:s)?|daily|lifetime|all[- ]time|to date|half[- ]year"
    r"|less than|under|below|up to|almost no|between|increas\w*|decreas\w*|by|sav(?:e|es|ed|ing)|not|no|never|without)\b|n't\b|\?",
    re.I,
)


def _sentences(text: str) -> Iterable[str]:
    for line in text.split("\n"):
        yield from re.split(r"(?<=[.!?])(?<!\brs\.)(?<!\bRs\.)(?<!\bca\.)(?<!\bapprox\.)(?<!\bInc\.)(?<!\bLtd\.)(?<!\bp\.a\.)\s+", line)


def stated(sentence: str, name: str = "") -> tuple[int, str] | None:
    """(amount, currency) when this one sentence clearly states a yearly revenue of the company itself. In every doubt it is None."""
    said = _fold(sentence)
    if len(said) > MOST_EVIDENCE or not _REVENUE.search(said):
        return None
    ours = _LABEL.match(said) or _OURS.search(said) or name and exclusions.says(said, name)
    yearly = _YEARLY.search(said) or _IN_YEAR.search(said) and not _BEGAN.search(said)
    without = re.sub(re.escape(_fold(name)), " ", said, flags=re.I) if name else said  # a brand can be called "Sell Your Boat"
    found = amounts(said)
    if not ours or not yearly or len(found) != 1 or _ELSE.search(without) or found[0][0] < LEAST:
        return None
    return found[0][:2] if found[0][0] <= profile.MOST_MONEY else None


def find(texts: Iterable[tuple[str, str]], name: str) -> tuple[dict[str, Any] | None, str]:
    """(record, note) from pairs of page address and words. When a website states two different sums, none is taken and the note says so."""
    found = []
    for url, text in texts:
        for sentence in _sentences(text):
            if got := stated(sentence, name):
                year = max(map(int, re.findall(r"\b(?:19|20)\d\d\b", sentence)), default=0)
                found.append({"evidence": sentence.strip(), "amount": got[0], "currency": got[1], "source": url, "year": year})
    if not found:
        return None, ""
    newest = [f for f in found if f["year"] == max(x["year"] for x in found)]
    if len({(f["amount"], f["currency"]) for f in newest}) > 1:
        return None, "The website states more than one yearly revenue. Look yourself, and write the right one down on the page of this brand."
    return newest[0], ""


# What is saved ---------------------------------------------------------------------------------------------------------


def row(conn: sqlite3.Connection, brand_id: int) -> dict[str, Any] | None:
    found = db.one(conn, "SELECT * FROM sizes WHERE brand_id=? AND active=1", brand_id)
    return dict(found) if found else None


def _keep(conn: sqlite3.Connection, brand_id: int, by_hand: bool, record: Mapping[str, Any]) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO sizes(brand_id,evidence,amount,currency,source,at,by_hand,active) VALUES (?,?,?,?,?,?,?,1)",
        (brand_id, record["evidence"], record["amount"], record["currency"], record["source"], clock.iso(), int(by_hand)),
    )


def scouted(conn: sqlite3.Connection, brand_id: int, found: Mapping[str, Any]) -> bool:
    """Keeps what Scout found. Your own words stay, and a sentence that you deleted does not come back."""
    old = db.one(conn, "SELECT * FROM sizes WHERE brand_id=?", brand_id)
    if old and (old["by_hand"] and old["active"] or old["evidence"] == found["evidence"]):
        return False
    _keep(conn, brand_id, False, found)
    return True


def by_hand(conn: sqlite3.Connection, brand_id: int, *, evidence: str, amount: str, money: str = "", source: str = "") -> None:
    """What you found or corrected yourself."""
    evidence, source = _fold(evidence), " ".join((source or "").split()) or "you"
    if len(evidence) < 5:
        raise ValueError("Write the sentence that states the yearly revenue, word for word.")
    if len(evidence) > MOST_EVIDENCE or len(source) > MOST_SOURCE:
        raise ValueError(f"This is too long. Use at most {MOST_EVIDENCE} letters for the sentence and {MOST_SOURCE} for the place.")
    if re.search(r"\b(?:followers?|employees|staff|valuation|funding|raised)\b", evidence, re.I) and not re.search(r"\b(?:revenues?|turnover|sales)\b", evidence, re.I):
        raise ValueError("The size comes only from a stated yearly revenue, and not from staff, followers or money of investors.")
    value, named = typed(amount)
    if not value:
        raise ValueError("Write the yearly revenue as a number, like 2,000,000.")
    box, there = currency(money), [(words, c) for _, c, words in amounts(evidence) if c]
    if box and named and _clash(_fold(amount), named, box):
        raise ValueError(f"The amount says {shown(named)} and the box says {shown(box)}. Use one.")
    told = box or named or next((c for _, c in there), "")
    if there and all(_clash(words, c, told) for words, c in there):
        raise ValueError(f"The sentence says {shown(there[0][1])} and you wrote {shown(told)}. Use the currency of the sentence.")
    if not told:
        raise ValueError("Write the currency too.")
    if len(told) > 20 or re.search(r"[\d<>\"]", told):
        raise ValueError("Write the currency as one short word.")
    _keep(conn, brand_id, True, {"evidence": evidence, "amount": value, "currency": told, "source": source})


def remove(conn: sqlite3.Connection, brand_id: int) -> None:
    """The row stays hidden, so that Scout does not bring the same sentence back."""
    if not conn.execute("UPDATE sizes SET active=0 WHERE brand_id=? AND active=1", (brand_id,)).rowcount:
        raise ValueError("There is nothing to delete.")


def followers(conn: sqlite3.Connection, brand_id: int) -> dict[str, Any] | None:
    found = db.one(conn, "SELECT * FROM followers WHERE brand_id=?", brand_id)
    return dict(found) if found else None


def save_followers(conn: sqlite3.Connection, brand_id: int, number: str, source: str, day: str = "") -> None:
    """The exact number that you saw yourself, where and when."""
    digits, source, day = re.sub(r"(?<=\d)[., ](?=\d{3}(?!\d))", "", _fold(number)), " ".join((source or "").split()), (day or "").strip() or clock.today()
    if not re.fullmatch(r"[0-9]{1,10}", digits):
        raise ValueError("Write the exact number of followers, like 12,300. Write 0 when there is no account.")
    if not source or len(source) > MOST_SOURCE:
        raise ValueError("Write in a few words where you looked.")
    try:
        seen = date.fromisoformat(day)
    except ValueError:
        raise ValueError("Write the day like 2030-01-31.") from None
    if seen > date.fromisoformat(clock.today()):
        raise ValueError("This day has not come yet.")
    conn.execute("INSERT OR REPLACE INTO followers(brand_id,number,source,day) VALUES (?,?,?,?)", (brand_id, int(digits), source, seen.isoformat()))


def remove_followers(conn: sqlite3.Connection, brand_id: int) -> None:
    conn.execute("DELETE FROM followers WHERE brand_id=?", (brand_id,))


# What it means for you ---------------------------------------------------------------------------------------------------


def limits(me: Profile) -> str:
    """Your range in words. Empty when you set none."""
    low, high, money = me.size_min, me.size_max, currency(me.size_currency)
    if low and high:
        return f"{called(low, money)} to {called(high, money)}"
    return f"{called(low, money)} or more" if low else f"up to {called(high, money)}" if high else ""


def _read_as(found: Mapping[str, Any]) -> str:
    """One line when Scout read a sign or a word that more than one country uses. What you wrote yourself is yours."""
    for _, code, words in [] if found["by_hand"] else amounts(found["evidence"]):
        if code == found["currency"] and code in _SHARED and not _CLEAR.search(words):
            sign = re.search(r"\$|dollars?|pounds?|rupees?|\brs\b", words, re.I)
            says = f"says only {sign[0]}" if sign else "names no currency"
            return f" The sentence {says}. The app reads it as {shown(code)}. Correct it when it is another currency."
    return ""


def judge(found: Mapping[str, Any] | None, me: Profile) -> dict[str, str]:
    """{"result", "why"} for your range of today. The result is empty when you set no range."""
    if not (wanted := limits(me)):
        return {"result": "", "why": ""}
    if not found:
        return {"result": UNKNOWN, "why": NO_REVENUE}
    mine, theirs = currency(me.size_currency), found["currency"]
    if not theirs:
        return {"result": UNKNOWN, "why": "The sentence about the yearly revenue names no currency."}
    if theirs != mine:
        why = f"The yearly revenue is {called(found['amount'], theirs)}, but your range is in {shown(mine)}. The app does not change one currency into another.{_read_as(found)}"
        return {"result": UNKNOWN, "why": why}
    result = SMALL if found["amount"] < me.size_min else BIG if me.size_max and found["amount"] > me.size_max else OK
    return {"result": result, "why": f"The yearly revenue is {called(found['amount'], theirs)}. Your range is {wanted}.{_read_as(found)}"}


def _mark(found: Mapping[str, Any] | None, me: Profile) -> str:
    """What you looked at. With another range or another revenue, your look does not count any more."""
    about = [found[k] for k in ("evidence", "amount", "currency", "source")] if found else None
    return hashlib.sha256(json.dumps([me.size_min, me.size_max, currency(me.size_currency), about]).encode()).hexdigest()


def _looked(conn: sqlite3.Connection, brand_id: int, found: Mapping[str, Any] | None, me: Profile) -> bool:
    return db.scalar(conn, "SELECT mark FROM size_looks WHERE brand_id=?", brand_id) == _mark(found, me)


def look_done(conn: sqlite3.Connection, brand_id: int, seen: str) -> None:
    """You looked at the size of this brand, and the Writer may start. `seen` is the mark that was on the page."""
    if seen != _mark(row(conn, brand_id), profile.load()):
        raise ValueError("The size or your range changed since you opened the page. Look again.")
    conn.execute("INSERT OR REPLACE INTO size_looks(brand_id,mark,at) VALUES (?,?,?)", (brand_id, seen, clock.iso()))


def note(conn: sqlite3.Connection, brand_id: int, me: Profile) -> str:
    """One clear line next to a draft when the size does not fit or nobody knows it. Else empty."""
    judged = judge(row(conn, brand_id), me)
    start = {SMALL: "This brand is too small for your range.", BIG: "This brand is too big for your range.", UNKNOWN: "The size of this brand is not known."}
    return f"{start[judged['result']]} {judged['why']}" if judged["result"] in start else ""


def _size_waits(conn: sqlite3.Connection, brand_id: int, me: Profile) -> bool:
    found = row(conn, brand_id)
    way = {SMALL: me.size_small, BIG: me.size_big, UNKNOWN: me.size_unknown}.get(judge(found, me)["result"], "")
    return way == "wait" and not _looked(conn, brand_id, found, me)


def waits(conn: sqlite3.Connection, brand_id: int, me: Profile) -> list[str]:
    """Why no first email and no message may be written or get a yes now, in plain words. Empty when nothing waits for your look."""
    out = [f"{note(conn, brand_id, me)} Look at the size on the page of this brand first."] if _size_waits(conn, brand_id, me) else []
    return [*out, LOOK_FIRST] if me.look_first and not followers(conn, brand_id) else out


def view(conn: sqlite3.Connection, brand_id: int, me: Profile) -> dict[str, Any]:
    """What the pages show about the size and the followers."""
    found = row(conn, brand_id)
    return {
        "row": found and found | {"said": called(found["amount"], found["currency"])}, "range": limits(me), **judge(found, me), "mark": _mark(found, me),
        "waits": _size_waits(conn, brand_id, me), "looked": bool(limits(me)) and _looked(conn, brand_id, found, me), "followers": followers(conn, brand_id),
    }  # fmt: skip


# The sentence is no fact -------------------------------------------------------------------------------------------------


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", _fold(text).casefold())


def claimed(conn: sqlite3.Connection, brand_id: int, text: str) -> str:
    """Why this text may not go out, when it uses the sentence about the revenue and that is no saved fact. Else empty."""
    if not (found := row(conn, brand_id)):
        return ""
    facts = db.rows(conn, "SELECT text FROM facts WHERE brand_id=? AND active=1", brand_id)
    known, said, proof = (f" {' '.join(_words(x))} " for x in (" | ".join(f["text"] for f in facts), text, found["evidence"]))
    words = proof.split()
    runs = {f" {' '.join(words[n : n + 5])} " for n in range(max(1, len(words) - 4))}
    runs |= {f" {' '.join(_words(w))} " for _, _, w in amounts(found["evidence"])}
    runs |= {f" {' '.join(_words(f'{found['amount']:,}'))} "} if found["amount"] >= 1000 else set()
    if any(len(r) > 4 and r in said and r not in known for r in runs):
        return "The text speaks about the yearly revenue, and that is no saved fact. Take it out."
    return ""
