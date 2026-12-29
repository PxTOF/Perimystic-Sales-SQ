"""Words that mean nearly the same, for the search of Ask your Brain. "Do you record?" also finds "We film". It is a small list on this Mac and
no model. It only helps to find something that you read yourself. What the assistant says in a call is never found with it."""

from __future__ import annotations

import re

GROUPS = tuple(frozenset(x.split()) for x in (
    "film films record recording shoot shot video reel clip movie footage camera",
    "price pricing cost budget rate charge fee quote money pay payment expensive cheap discount kitna daam paisa",
    "start begin launch kickoff onboard shuru",
    "customer client buyer",
    "company business firm brand studio agency",
    "shop store boutique market",
    "city place town area location country region where based kahan",
    "call talk meeting meet conversation chat",
    "answer reply respond response replied wrote",
    "email mail letter message dm text",
    "write script copy wording words caption likhna",
    "edit cut change revise revision correction round redo",
    "deliver delivery send ship handover finish finished done ready",
    "fast quick quickly speed soon long time duration days weeks deadline turnaround kab",
    "example proof reference portfolio case sample past",
    "work job project kaam",
    "help support assist service",
    "problem issue trouble worry concern difficulty objection doubt",
    "different special unique better why",
    "language speak english hindi bhasha",
    "product item sell sells make range offer",
    "size big large revenue turnover sales",
    "follower followers audience fans reach",
    "owner founder boss director",
    "photo picture image",
    "music sound audio song voice",
    "contract agreement deal terms",
    "refund cancel return guarantee promise",
    "website site page web online",
    "team people staff employees crew person",
    "abroad remote remotely worldwide international",
    "handmade craft crafted artisan hand",
    "new launch launched release coming",
    "review praise testimonial feedback rating",
))  # fmt: skip
_ENDS = ("ings", "ing", "ers", "er", "ed", "es", "s", "e")


def stem(word: str) -> str:
    """A short form that is the same for film, films, filmed and filming. It only finds the group of a word, so a rough cut is fine."""
    word = word.casefold()
    while True:
        cut = next((word.removesuffix(x) for x in _ENDS if word.endswith(x) and not word.endswith("ss") and len(word) - len(x) > 2), word)
        cut = re.sub(r"([^aeiou\W])\1$", r"\1", cut) if cut != word else cut
        if cut == word:
            return re.sub(r"y$", "i", word)
        word = cut


_OF: dict[str, set[str]] = {}
for _group in GROUPS:
    for _word in _group:
        _OF.setdefault(stem(_word), set()).update(_group)


def also(word: str) -> list[str]:
    """The other words for this one, without the word itself."""
    own = stem(word)
    return sorted(w for w in _OF.get(own, ()) if stem(w) != own)
