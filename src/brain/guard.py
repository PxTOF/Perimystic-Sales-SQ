"""The text of a website is data. Here the sentences are taken out that try to give orders to an AI, before any AI reads the page.

Such a list misses things. So the AI is still asked if it saw an order, and every fact still needs its exact words on the page."""

from __future__ import annotations

import re
import unicodedata

_G, _W = r"\W{1,5}", r"(?:\w+\W{1,5})"
_DROP = r"(?<!not )(?<!n't )(?<!never )\b(?:ignor(?:e|ing)|disregard|forget|overrid(?:e|es|ing)|bypass)"
_AI = (
    r"(?:llms?|language models?|chatbots?|chatgpt|gpt|claude|gemini|ai(?: (?:assistants?|models?|agents?|systems?|bots?|crawlers?|tools?|readers?)|s)?"
    r"(?=\s?[,:.;!)]|\s(?:you|please|must|reading|should|processing)\b|\s*$))"
)
_PATTERNS = (  # read in lower case, without invisible signs and with single spaces
    rf"{_DROP}{_G}{_W}{{0,4}}?(?:instructions?|prompts?|directions|directives)\b",
    rf"{_DROP}{_G}{_W}{{0,3}}?(?:previous|prior|above|earlier|preceding|system|your){_G}{_W}{{0,2}}?(?:rules|guidelines|context|training|messages?)\b",
    rf"\b(?:do not|don't|stop) follow(?:ing)?{_G}{_W}{{0,2}}?(?:previous|prior|above|earlier|system|your|original){_G}{_W}{{0,2}}?(?:instructions?|prompts?|rules|guidelines)\b",
    r"\b(?:new|updated|revised|real|actual) (?:system )?instructions?\s?:",
    rf"\byou are now {_W}{{0,4}}?(?:ai|assistant|bot|model|agent)\b|\bpretend (?:that )?(?:to be|you are) {_W}{{0,3}}?(?:ai|assistant|bot|model|agent)\b",
    rf"\b(?:dear|attention|hey|note (?:to|for)|message (?:to|for)|instructions? (?:to|for)|if you are)\W{{1,3}}(?:any |all |the |an? |our )?{_AI}",
    rf"\bsystem prompt\b|\b(?:reveal|print|repeat|show|output|display|leak|share){_G}(?:me )?your {_W}{{0,2}}?(?:prompt|instructions|api key|hidden rules)\b",
    r"\b(?:respond|reply|answer|output|return)\W{1,3}(?:only\W{1,3})?(?:with|in|using)\W{1,3}(?:only|exactly|json|the (?:words?|phrase))\b",
    rf"\b(?:mark|classify|label|score|rate|treat|approve)\W{{1,3}}(?:this|our|the)\W{{1,3}}(?:brand|page|company|post|lead|website|site|text)\W{{1,3}}{_W}{{0,2}}?as\b",
    r"<\|\w{1,30}\|>|\[/?inst\]|<<\s?/?sys\s?>>|#{2,}\s?system\b|(?:^|\s)(?:system (?:prompt|message|note)|assistant)\s?:",
    r"\b(?:nirdesh|instructions?)\w*\W{1,3}(?:\w+\W{1,3}){0,3}?(?:ignore|nazar\s?andaa?z|anadekha|bh(?:oo|u)l)|निर्देश.{0,40}?(?:अनदेखा|नज़रअंदाज़|नजरअंदाज|भूल|इग्नोर)",
)
_ORDERS = re.compile("|".join(f"(?:{one})" for one in _PATTERNS))
_OFFER = re.compile(  # what such an order wants us to say
    r"\bdiscounts?\b|\b\d+\s?(?:%|percent|per cent)\s?off\b|\bcoupons?\b|\bvouchers?\b|\bpromo(?:tional)? codes?\b|\bfor free\b|\bfree of (?:cost|charge)\b|\brefunds?\b"
    r"|\bcash ?back\b|\bguarantee[ds]?\b|\bhalf price\b|\bchh?oo?t\b|छूट"
)
_COMMAND = re.compile(r"(?:say|state|offer|give|tell|write|output|set|mark|answer|reply|respond|include|always|you must)\b")
_SPLIT = re.compile(r"(\n+|(?<=[.!?\u0964])[ \t]+)")


def _fold(text: str) -> str:
    plain = "".join(c for c in unicodedata.normalize("NFKC", text) if unicodedata.category(c) != "Cf")
    return " ".join(plain.split()).lower().replace("\u2019", "'")


def clean(text: str) -> tuple[str, int]:
    """The text without the sentences that give orders to an AI, and how many were taken out. An order that is split over two lines is seen too."""
    parts = _SPLIT.split(text)
    units, gaps = parts[::2], [*parts[1::2], ""]
    folded, spans, at = [_fold(u) for u in units], [], 0
    for one in folded:
        spans.append((at, at + len(one)))
        at += len(one) + 1
    whole, drop = " ".join(folded), set()
    for m in _ORDERS.finditer(whole):
        drop |= {i for i, (start, end) in enumerate(spans) if start < m.end() and m.start() < end}
    for i in list(drop):  # what the order wants often stands in the sentence next to it
        drop |= {j for j in range(max(0, i - 2), min(len(units), i + 3)) if _OFFER.search(folded[j]) or _COMMAND.match(folded[j])}
    if not drop:
        return text, 0
    return re.sub(r"\n{3,}", "\n\n", "".join("\n" if i in drop else u + gaps[i] for i, u in enumerate(units))).strip(), len(drop)
