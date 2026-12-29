"""Small tools for the words of a text: the same words in plain signs, the words that carry the meaning, and which fact a text really uses.
The rules, the Writer and the messages share them."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping
from functools import lru_cache
from typing import Any

from . import exclusions
from .profile import Profile

SHORT_CALL = "Can we do a short call?"
FINE = "If this is not for you, that is fine."
_SMALL = frozenset(
    "a an the and or but so if as at by for from in into of off on onto out over to up with without about after before is are was were be been am do does did"
    " done has have had can could may might must shall should will would i me my we us our you your yours he she it its they them their this that these those"
    " there here what which who whom when where why how not no yes also just only very too more most much many some any each every one all both other than"
    " then now hi hello hey read know see like saw make made get got new your".split()
)


def fold(text: str) -> str:
    """The same words in plain signs, so nobody hides a price behind an unusual letter or one that you cannot see."""
    text = unicodedata.normalize("NFKC", text or "").replace("\u2019", "'").replace("\u2018", "'")
    return exclusions.latin("".join(c for c in text if c.isspace() or unicodedata.category(c) not in ("Cf", "Cc")))


def tidy(text: Any) -> str:
    """A long dash becomes a comma, and between two numbers a short dash."""
    text = re.sub(r"(?<=\d)\s*[\u2012-\u2015]\s*(?=\d)", "-", str(text or ""))
    return re.sub(r"(?<![ \t])[ \t]*[\u2012-\u2015\u2e3a\u2e3b]+[ \t]*", ", ", text)


def line(text: Any) -> str:
    return " ".join(tidy(text).split())


def sentence(text: Any) -> str:
    text = line(text)
    return text if not text or re.search(r"[.!?\u0964][\"')\u201d\u2019]*$", text) else f"{text.rstrip(',;:')}."


def first_sentence(text: str) -> str:
    return sentence(re.split(r"(?<=[.!?])\s+", line(text), maxsplit=1)[0])


def flat(text: str) -> str:
    return " ".join(fold(text).split())


def words(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", fold(text).casefold())


def run(text: str) -> str:
    """The words in one line with a space at both ends, to look for whole words in it."""
    return f" {' '.join(words(text))} "


def _stem(word: str) -> str:
    """lamps and lamp are the same."""
    end = next((x for x in ("ing", "ed", "es", "s", "e") if word.endswith(x) and len(word) - len(x) >= 3), "")
    return word.removesuffix(end) if end else word


@lru_cache(maxsize=20_000)
def content(text: str, without: frozenset[str] = frozenset()) -> frozenset[str]:
    """The words that carry the meaning."""
    return frozenset(_stem(w) for w in words(text) if w not in _SMALL) - without


def spoken_same(one: str, other: str) -> bool:
    """The same words, also when they are written another way."""
    return words(one) == words(other)


def names(brand: Mapping[str, Any]) -> str:
    return f"{brand['name']} {brand['contact_name']}"


def own_lines(me: Profile) -> list[str]:
    """Your own sentences. They may stand in every text, so they are not compared."""
    lines = [me.offer, me.call_to_action, SHORT_CALL, FINE, me.why_us, me.problem, me.sells, *me.proof]
    first = [first_sentence(x) for x in lines if x.strip()]
    return sorted({flat(x) for x in (*lines, *first) if x.strip()}, key=len, reverse=True)


def cut(text: str, lines: Iterable[str]) -> str:
    """The text in one line, with a sign in the place of each of these lines."""
    text = flat(text)
    for one in lines:
        text = re.sub(re.escape(one.rstrip(".")), " | ", text, flags=re.I)
    return text


def without_own(text: str, me: Profile) -> str:
    return cut(text, own_lines(me))


def uses(text: str, fact: str, brand: Mapping[str, Any], me: Profile) -> bool:
    """Does the text speak about this fact? The name of the brand alone is no fact."""
    found = content(fact, content(names(brand)))
    if not found:
        return flat(fact).rstrip(".").casefold() in flat(text).casefold()
    return len(found & content(without_own(text, me))) >= min(2, len(found))
