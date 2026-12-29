"""Is the wording easy enough for a child in sixth class? It only gives advice. It never stops a text."""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

MAX_GRADE = 7.5  # Flesch-Kincaid. 6 is sixth class, and a few service words can cost one point
MAX_WORDS = 24  # in one sentence
HARD = {
    "leverage": "use", "utilize": "use", "utilise": "use", "facilitate": "help", "implement": "do", "commence": "start",
    "optimize": "improve", "optimise": "improve", "comprehensive": "full", "innovative": "new", "seamless": "easy",
    "synergy": "teamwork", "subsequently": "then", "bespoke": "custom", "endeavor": "try", "endeavour": "try",
}  # fmt: skip
_LINK = re.compile(r"\S+@\S+|\w+://\S+|\bwww\.\S+")


def _syllables(word: str) -> int:
    word = re.sub(r"[^a-z]", "", word.lower())
    if len(word) <= 3:
        return 1
    word = re.sub(r"(?:[^laeiouy]es|[^aeioudt]ed|[^laeiouy]e)$", lambda m: m.group(0)[0], word)
    return max(1, len(re.findall(r"[aeiouy]+", word)))


def check(text: str | None, names: Iterable[str] = (), closing: str = "") -> dict[str, Any]:
    """{ok, grade, why}. `why` is a list of plain sentences that say what to change. Names, links, the greeting and the
    closing are not judged."""
    own = (text or "").strip()
    if closing and own.endswith(closing):
        own = own[: -len(closing)]
    own = re.sub(r"\A(?:Hi|Hello|Dear)\b[^\n.]{0,40},\s*\n", "", _LINK.sub("", own))
    if known := "|".join(re.escape(n) for n in sorted(filter(None, names), key=len, reverse=True)):
        own = re.sub(rf"(?<!\w)(?:{known})(?!\w)", "Anna", own, flags=re.I)
    found = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", own) if re.search(r"[A-Za-z]", s)]
    words = re.findall(r"[A-Za-z][A-Za-z'\u2019-]*", own)
    if not words:
        return {"ok": True, "grade": 0.0, "why": []}
    grade = 0.39 * len(words) / len(found) + 11.8 * sum(map(_syllables, words)) / len(words) - 15.59
    grade, why = round(max(0.0, grade), 1), []
    for s in found:
        if (count := len(re.findall(r"[A-Za-z][\w'\u2019-]*", s))) > MAX_WORDS:
            why.append(f'This sentence has {count} words, cut it in two: "{s[:80].rstrip()}..."')
    lower = {w.lower() for w in words}
    why += [f'Say "{easy}" and not "{hard}".' for hard, easy in HARD.items() if hard in lower]
    if grade > MAX_GRADE:
        why.append(f"It reads like class {grade:g}. Use shorter words and shorter sentences.")
    return {"ok": not why, "grade": grade, "why": why}
