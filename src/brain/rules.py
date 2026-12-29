"""The rules for every email, checked by code and not by an AI. A hard rule stops the yes. A soft rule is only advice."""

from __future__ import annotations

import re
import sqlite3
import unicodedata
from collections.abc import Sequence
from typing import Any

from . import exclusions, plain, wording
from .profile import EXAMPLE, IN_TEXT, Profile, addresses
from .wording import fold

MOST_SUBJECT = 80
SHORT_SUBJECT = 7  # words
MOST_LETTERS = 20_000  # of one text. A longer one could keep the app busy for a long time
DASH = re.compile(r"[\u2012-\u2015\u2e3a\u2e3b\ufe31\ufe32\ufe58]|(?<=\s)\u2212(?=\s)|&(?:[mn]dash|#821[12]|#x201[34]);", re.I)
SLOT = re.compile(r"\{\{.*?\}\}|\{\{|\}\}|\[[^\[\]\n]{1,80}\]|\{[A-Za-z_][\w ]{0,40}\}|<[A-Za-z_][\w ]{0,40}>", re.S)

# Money -----------------------------------------------------------------------------------------------------------------

_SMALL = {w: n for n, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen"
    " nineteen".split())}  # fmt: skip
_TENS = {w: 10 * n for n, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
_BIG = {"hundred": 100, "thousand": 1000, "lakh": 100_000, "million": 1_000_000, "crore": 10_000_000, "billion": 10**9}
_BIGS = "(?:" + "|".join(_BIG) + ")s?"
_WORD = "(?:" + "|".join([*_SMALL, *_TENS, _BIGS]) + ")"
_SPOKEN = rf"\b{_WORD}(?:(?:[ -]| and ){{1,3}}{_WORD}){{0,12}}\b"  # no number has more words
_FIGURE = rf"\d+(?:[.,]\d+)*(?: ?(?:k|m|bn|{_BIGS})\b)?"
_AMOUNT = rf"(?:{_FIGURE}|{_SPOKEN})"
_CODES = r"(?:usd|eur|gbp|inr|(?-i:AUD|CAD|KES|NGN|MYR|THB|HKD|IDR|LKR|PKR|BDT|NPR|QAR|KWD|HUF|CZK|ILS|EGP|NZD|SGD|CHF|JPY|CNY|AED|SAR|ZAR|BRL|MXN|SEK|NOK|DKK|PLN))"
_COINS = (
    rf"(?:{_CODES}|rs|rupees?|dollars?|euros?|bucks|quid|cents|pence|yen|yuan|dirhams?|francs?"
    r"|pounds(?! (?:of|in weight|heavy)\b)|pesos?|kron(?:a|or|er|e)|zloty|baht|ringgit|rupiah|shillings?|naira|riyals?|rupa?iya|rupaye|rupaiye"
    r"|pound(?= (?:an?|per) )|grand(?= ?(?:[.,;:!?)]|$)| (?:for|per|an?|each|all|in) ))\b"
)
_EACH = r"(?:month|week|day|hour|year|project|film|video|reel|post|photo|design|page|piece)"
_FREE = (
    r"(?:samples?|trials?|audits?|months?|weeks?|shoots?|posts?|videos?|reels?|films?|clips?|edits?|photos?|designs?|logos?|drafts?"
    r"|work|consult\w*|mock-?ups?|concepts?|tests?|pilots?|demos?|sessions?|reports?|offers?|gifts?|shipping|delivery|advice|calls?)"
)
_NOT_WITHOUT = "(?<!-)" + "".join(f"(?<!{x} )" for x in ("sugar", "plastic", "gluten", "dairy", "cruelty", "lead", "feel"))
# A sum without a currency: 499, 12,000 or 30k. It counts only next to words that make it a price.
_BARE_SUM = rf"(?:\d{{1,3}}(?:,\d{{2}})*[.,]\d{{3}}(?:[.,]\d{{1,2}})?|\d{{3,}}(?:[.,]\d{{1,2}})?|\d+(?:[.,]\d+)* ?(?:k|{_BIGS}|lacs?))(?!\w)"
_NOT_YEAR = r"(?!(?:18|19|20)\d\d\b)"
_NOT_4K = r"(?![2468] ?k\b)"  # how sharp a video is
_WORK = r"(?:project|film|video|reel|post|photo|design|page|piece|clip|shoot|edit)"
_TIME = r"(?:month|week|day|hour|year|mo|yr|hr)"
_UNIT = rf"(?:{_EACH}|mo|yr|hr|clip|shoot|edit|session|minute|person|head|seat|user|item|order|package|campaign)"
_TAX = r"(?:gst|vat|tax(?:es)?)\b"
_STOPS = (
    rf"(?= ?(?:[.,;:!?)/+]|$|-(?: |$)|(?:per|an?|each) {_UNIT}\b|each\b|in (?:all|total)\b|all in\b|altogether\b|flat\b|net\b|only\b|(?:plus|incl\w*|excl\w*) "
    r"|for (?:it|this|that|one|two|three|all|both|everything|the|an?|you|your)\b))"
)
_ABOUT = r"(?:only|just|about|around|roughly|nearly|under|up to|as little as|as low as|less than)"
_ASKS = r"(?:quotes?|quoted|quotation|total|invoice|deposit|retainer|packages?|amount|sum|charges?|charged|charging|pay|pays|paid|paying|costs?|costing|budget)"
MONEY = tuple(re.compile(x, re.I) for x in (
    rf"\b(?:{_CODES}|rs)\.? ?\d[\d.,]*",
    rf"\b(?:{_CODES}|rs)\.? {_SPOKEN}",
    rf"(?<!\w)(?<!\d[.,]){_AMOUNT}[ -]?{_COINS}",
    rf"\b(?:a|few|some|many) (?:{_BIGS} )?(?:{_BIGS} )?(?:dollars?|euros?|rupees?|bucks|quid)\b",
    r"\d ?/-",
    # A bare number counts only where a price would stand. A year does not.
    rf"\b(?:for|at|from|only|just|under|costs?|charge|pay|budget of)(?: you| us| about| only| just)? (?!(?:18|19|20)\d\d\b)(?![2468] ?k\b)"
    rf"(?:\d{{3,}}(?:[.,]\d+)*|\d+(?:[.,]\d+)* ?(?:k|{_BIGS})|(?:an? )?(?:{_WORD}(?:[ -]| and )){{0,12}}?{_BIGS})"
    rf"(?= ?(?:[.,;:!?)/]|$|(?:per|an?|each) {_EACH}\b))",
    # 499/month, 1200 per month, 4999 a month, 4k per film, 300 each
    rf"(?<![\w.,/]){_BARE_SUM} ?(?:/|per\b) ?{_UNIT}s?\b",
    rf"(?<![\w.,/]){_NOT_YEAR}{_BARE_SUM} (?:an? {_UNIT}|each|for (?:the|an?|one|your|this|all)(?: [\w-]+)? {_WORK}s?)\b",
    rf"(?<!\bin )(?<!\bsince )(?<!\bby )(?<![\w.,/]){_BARE_SUM} (?:an? {_TIME}\b|each(?= ?(?:[.,;:!?)]|$)))",
    rf"(?<![\w.,/])\d\d(?:[.,]\d\d?)?(?: ?/ ?{_UNIT}| per (?!{_TIME}\b){_UNIT})\b",
    rf"\b(?:for|at|from|{_ABOUT}|(?:it|this|that|which) is|it's|{_ASKS}) \d\d(?:[.,]\d\d?)? (?:per|an?) {_UNIT}\b",
    rf"\b{_BIGS} (?:per|an?) {_UNIT}\b",
    # Sixty per film, five hundred for the film, 1000 monthly, 1500 all in, it would run you 500, you pay 80, we do it for 90, only 99
    rf"\b(?:{'|'.join(_TENS)})(?:[ -]{_WORD})? (?:per|an?) (?!{_TIME}\b){_UNIT}\b",
    rf"\b{_WORD}[ -]{_BIGS} (?:only\b|for (?:the|an?|one|your|this|all)(?: [\w-]+)? {_WORK}s?\b)",
    rf"(?<![\w.,/]){_BARE_SUM} (?:monthly|yearly|weekly|a pop|apiece)(?= ?(?:[.,;:!?)]|$))",
    rf"(?<![\w.,/]){_NOT_YEAR}{_BARE_SUM} all[- ]in\b(?! (?:one|a|the|your)\b)",
    rf"\b(?:run|runs|set|sets) you (?:back )?(?:{_ABOUT} )?(?:\d\d|{_BARE_SUM}){_STOPS}",
    rf"\b(?:we|i) ask (?:for )?(?:{_ABOUT} )?{_NOT_YEAR}{_BARE_SUM}{_STOPS}",
    rf"\b(?:the|our|my|your) bill (?:is|was|will be|would be|comes to) (?:{_ABOUT} )?(?:\d\d|{_BARE_SUM}){_STOPS}",
    rf"\b(?:pay|pays|paying|costs?|charge|charges) (?:{_ABOUT} )?\d\d{_STOPS}",
    rf"\b(?:do|make|film|shoot|edit) (?:it|this|that) for (?:{_ABOUT} )?\d\d{_STOPS}",
    rf"\b(?:only|just) \d9{_STOPS}",
    # The total is 5000, our quote is 7000, package of 30000, you pay 12,000 in all. Right after such a word it is no year.
    rf"\b{_ASKS}:?(?! of (?:18|19|20)\d\d\b)(?: (?:you|us|it|is|was|are|be|will|would|comes?|to|of|at|{_ABOUT}))*? {_BARE_SUM}{_STOPS}",
    rf"\b(?:for|at) (?:{_ABOUT} |(?=(?:1999|2000)\b)){_NOT_4K}{_BARE_SUM}{_STOPS}",
    rf"\b(?:for|at|from|{_ABOUT})(?: {_ABOUT})? {_NOT_YEAR}{_NOT_4K}{_BARE_SUM}{_STOPS}",
    rf"\b(?:(?:it|this|that|which|all|everything|one|{_EACH}) (?:is|was|will be|would be|comes to)|it's|that's)(?: {_ABOUT})? {_NOT_YEAR}{_NOT_4K}{_BARE_SUM}{_STOPS}",
    rf"(?<!\bhas )(?<!\bhave )(?<!\bgot )(?<!\bhit )(?<![\w.,/]){_NOT_4K}(?:\d+(?:[.,]\d+)* ?k|(?:\d+(?:[.,]\d+)*|{_WORD}) ?(?:lakhs?|lacs?|crores?))\b{_STOPS}",
    rf"\d ?k? ?(?:\+|plus|and|incl\w*\.?|excl\w*\.?|with|without) ?{_TAX}",
))  # fmt: skip
_ALL = "(?:all |totally |completely |100% )?"
_GIVEN = r"\b(?!-| (?:of|from|time|hour|day|week|space|hand)\b| to (?!you\b|try\b|use\b))"
PRICE_WORDS = re.compile(
    r"\bpric(?:e|es|ed|ing)\b(?! tags?\b)|\bfees?\b|\brate cards?\b|\b(?:our|my|the|your|total|extra) (?:costs?|rates?)\b|\bbudgets?\b"
    r"|\b(?:it|this|that|which|work|film|video) costs?\b|\bcosts? (?:you(?! (?:\w+ )?time\b)|only|just|nothing|less)\b"
    r"|\bdiscount(?:s|ed)?\b|\b\d+ ?(?:%|percent|per cent) (?:off|less|cheaper)\b|\bhalf[- ](?:off|price)\b|\bhalf the (?:cost|price|rate)\b"
    r"|\bsav(?:e|es|ing)(?: you| up to| about| around| at least)* \d+(?:[.,]\d+)? ?(?:%|percent\b|per cent\b)(?! of\b)"
    r"|\bcoupons?\b|\bvouchers?\b|\bpromo(?:tional)? codes?\b"
    r"|\b(?:special|reduced|introductory|lower|low|best) (?:offer|rate|deal)s?\b|\bcheap(?:er|est|ly)?\b|\bmoney[- ]back\b|\bcash ?back\b"
    r"|\bfor free\b(?!-)|\bfree of (?:cost|charge)\b|\b(?:no|zero|without|at no) (?:extra )?(?:costs?|charges?|fees?)\b|\bcomplimentary\b"
    rf"|\bon the house\b|\b(?:is|are|be) on us\b|\bpay nothing\b|(?<!not )\bfor nothing\b|\bwithout pay(?:ment|ing)?\b|{_NOT_WITHOUT}\bfree (?:(?!to |for |from |of |on |in |and |this |next )[\w-]+ ){{0,2}}?{_FREE}\b"
    rf"|\b{_FREE} (?:is|are|will be|comes?) free\b(?! (?:of (?!cost\b|charge\b)|from\b))"
    r"|\b(?:day|daily|hourly|weekly|monthly|yearly|annual|half[- ]day) (?:rates?|costs?|charges?|payments?)\b"
    r"|\bgratis\b|\b(?:not|never|won't|don't) charge\b|\b(?:not|don't|won't|never) (?:have to|need to) pay\b(?! attention)|\b(?:pay only|only pay)\b(?! attention)"
    r"|\b(?:won't|will not|doesn't|does not) cost\b(?!(?: you)?(?: \w+)? time\b)|\b(?:my|our) gift\b(?= ?(?:[.,;:!?)]|$)| (?:to|for) you\b)|\bas a gift (?:to you|from (?:us|me))\b|\b(?:a|this|one|small|little) gift (?:to|for) you\b"
    r"|(?<!day )(?<!week )(?<!morning )(?<!afternoon )\bfree for you\b|\bfree for the first (?:\w+ )?(?:months?|years?|weeks?|films?|videos?|reels?|posts?|edits?)\b(?! (?:of|in)\b)"
    r"|\b(?:two|three|2|3) for (?:one|1)\b|\bbuy (?:one|two|1|2),? get\b|\bhalf (?:the|our|my) (?:normal|usual|full) (?:price|rate|cost)\b"
    r"|\bsave (?:you )?(?:hundreds|thousands)\b(?! of\b)"
    # The first one is free, we do the first film free, get one free. Not "free of plastic", "free to say no" or "keep the week free".
    rf"|\b(?:first|second|third|next|last) (?:(?:one|two|three) )?(?:is|are|will be|comes?) {_ALL}free{_GIVEN}|\b(?:first|second|third) (?:one|two|three) {_ALL}free{_GIVEN}"
    rf"|\b(?:(?:it|this) (?:is|will be|comes)|it's|all of it is) {_ALL}free{_GIVEN}"
    rf"|(?<!-)\b(?!(?:weeks?|months?)\b){_FREE} (?:for you )?{_ALL}free{_GIVEN}|\bget (?:one|two|it|this|that) free{_GIVEN}",
    re.I,
)


# "You ship 1200 a month" and "you made only 300" tell how much the brand makes. Only such a bare number after such a word is no price.
_A_COUNT = re.compile(r"(?:(?:only|just) )?\d[\d.,]*(?: (?:per|an?) (?:month|week|day|hour|year))?", re.I)
_THEY_MAKE = re.compile(
    r"\b(?:you|your [a-z]+)(?: now| can| may)? (?:ship|sell|sew|bake|print|pack|post|made|make|sold|baked|sewed|printed|shipped|packed|posted)s?"
    r"(?: (?:about|around|over|nearly|up to|more than|only|just))? ?$", re.I,
)  # fmt: skip


def _without_allowed(text: str, me: Profile) -> str:
    """Takes out each allowed price sentence, but only where it stands word for word as a whole sentence of its own."""
    for said in sorted(me.price_words, key=len, reverse=True):
        said = fold(said).strip()
        if not said:
            continue

        def whole(m: re.Match[str], ends: bool = said[-1] in ".!?") -> str:
            before, after = m.string[: m.start()].rstrip(" \t"), m.string[m.end() :]
            starts = not before or before[-1] in ".!?:\n"
            stops = re.match(r"\s|$" if ends else r"[.!?](?:\s|$)|[ \t]*(?:\n|$)", after)
            return "\n\ufffc\n" if starts and stops else m.group(0)  # the sign keeps the words around it apart

        text = re.sub(r"\s+".join(map(re.escape, said.split())), whole, text)
    return text


def money(text: str, me: Profile) -> str:
    """The first price, sum of money or gift that you did not allow, or an empty string."""
    text = _without_allowed(fold(text), me)
    # Line by line, and then joined, because a price can stand on two lines. Words like "free" are joined only inside one paragraph,
    # so the last word of a text and the name under it are not read as one.
    looks = [(x, (*MONEY, PRICE_WORDS)) for x in text.split("\n")]
    looks += [(x, (PRICE_WORDS,)) for x in re.split(r"\n\s*\n", text)] + [(text, MONEY)]
    for line, wanted in looks:
        line = re.sub(r"\s+", " ", line)
        if at := next((i for i, c in enumerate(line) if unicodedata.category(c) == "Sc"), None):
            return line[max(0, at - 10) : at + 12].strip()
        if line and unicodedata.category(line[0]) == "Sc":
            return line[:12].strip()
        for rx in wanted:
            for m in rx.finditer(line):
                if not (_A_COUNT.fullmatch(m.group(0)) and _THEY_MAKE.search(line[max(0, m.start() - 60) : m.start()])):
                    return m.group(0).strip()
    return ""


def numbers(text: str) -> set[str]:
    """Every number in the text, also one in words, so "twelve" and "12" are the same. The word "one" is not counted."""
    text = fold(text).casefold()
    out = set()
    for m in re.findall(r"\d+(?:[.,]\d+)*", text):
        m = re.sub(r"[.,](?=\d{3}(?:\D|$))", "", m) if re.fullmatch(r"\d{1,3}(?:[.,]\d{2,3})*[.,]\d{3}", m) else m
        out.add(str(int(m)) if m.isdecimal() and len(m) < 1000 else m)  # Python stops at a very long one
    for m in re.finditer(_SPOKEN, text):
        total = part = 0
        for word in re.findall(r"[a-z]+", m.group(0)):
            word = word if word in _BIG else word.removesuffix("s") if word.removesuffix("s") in _BIG else word
            if word in _BIG and _BIG[word] == 100:
                part = max(part, 1) * 100
            elif word in _BIG:
                total, part = total + max(part, 1) * _BIG[word], 0
            else:
                part += _SMALL.get(word, _TENS.get(word, 0))
        if total + part != 1:
            out.add(str(total + part))
    return out


# Links -----------------------------------------------------------------------------------------------------------------

_ENDINGS = (
    "com|net|org|io|co|in|uk|de|fr|es|nl|eu|us|ca|au|ai|app|dev|shop|store|studio|design|art|info|biz|xyz|site|online|page|blog|club"
    "|agency|link|live|video|film|media|world|life|tv"
)
_WITH_SCHEME = re.compile(r"(?<!\w)(?:[a-z][a-z0-9+.\-]*://|mailto:|www\.)\S+", re.I)
_BARE = re.compile(rf"(?<![\w@.\-])(?:[a-z0-9\-]+\.)+(?:(?:{_ENDINGS})(?![\w\-])(?:/\S*)?|[a-z]{{2,}}/\S+)", re.I)


def _plain_link(link: str) -> str:
    link = re.sub(r"^https?://", "", link.strip().rstrip(".,;:!?)'\"").casefold())
    return link.removeprefix("www.").rstrip("/")


def links(text: str, me: Profile) -> list[str]:
    """Every link or email address that is not one of your own links or addresses. Another path of your website is a strange link too."""
    text, own, name = fold(text), {_plain_link(x) for x in me.own_links} - {""}, fold(me.brand_name).strip()
    if _BARE.search(name) or _WITH_SCHEME.search(name):  # a company can be called like a website. Only the bare name passes, no path
        text = re.sub(rf"(?<![\w@.\-/]){re.escape(name)}(?![\w\-/@]|[.?#:]\w)", " ", text, flags=re.I)
    found = _WITH_SCHEME.findall(text)
    text = _WITH_SCHEME.sub(" ", text)
    mine = {a.address for a in me.accounts}
    found += [x for x in addresses(text) if x.casefold() not in mine]
    found += _BARE.findall(IN_TEXT.sub(lambda m: " " if m[1] else m[0], text))
    return [x for x in found if _plain_link(x) not in own]


# Words that fix, promise or invent something --------------------------------------------------------------------------

HYPE = re.compile(
    r"\b(?:amazing|awesome|incredible|unbelievable|insane|insanely|mind[- ]?blowing|jaw[- ]?dropping|breathtaking|stunning|epic|magical|legendary|revolutionary|groundbreaking"
    r"|ground[- ]breaking|cutting[- ]edge|state[- ]of[- ]the[- ]art|world[- ]class|best[- ]in[- ]class|second to none|unmatched|unbeatable|unparalleled|game[- ]?chang(?:er|ing)|next[- ]level"
    r"|must[- ]have|viral|sky[- ]?rocket\w*|supercharge\w*|10x|the best (?:in|on|of)|number one|no\. ?1|once in a lifetime|limited time|act (?:now|fast)|hurry|last chance|don't miss"
    r"|don't wait|while (?:it|they|stocks?|supplies) lasts?|only \d+ (?:left|spots?|places?|slots?)|guaranteed)\b|#1\b",
    re.I,
)  # fmt: skip
PROMISE = re.compile(
    r"\b(?:promis(?:e|es|ed|ing)|guarant\w+|risk[- ]?free|no risk|for sure|without fail|100 ?(?:%|percent)(?: (?:sure|safe|satisf\w+))?)"
    r"|\b(?:we|i|it|this|they|our \w+)(?:'ll| will| can| shall) (?:always )?(?:double|triple|boost|increase|grow|explode|multiply|sell out|(?:bring|get|make|win|earn) you(?! (?:an?|one|your)\b))\b"
    r"|\byou(?:'ll| will) (?:always )?(?:sell|earn|get|gain|make|see|win|have) (?:more|twice|double|new|many|lots)\b|\b(?:doubles?|triples?) your\b",
    re.I,
)
_A_CALL = (
    r"(?:(?:calls?|zoom)\b(?![- ]to[- ]action| (?:it|this|that|them|him|her|themselves|ourselves|yourself)\b)|meetings?\b(?! rooms?)"
    r"|(?:meet|chat|talk|speak)\b(?! (?:the|our|your|all|about)\b| (?:to|with) (?:my|our|his|her|their|the)\b))"
)
# An answer to a person never fixes a day, a promise or a result.
_FIXED = re.compile(
    r"\b(?:promis\w*|guarant\w*|today|tonight|tomorrow|(?:this|next|coming) (?:week|month|year|spring|summer|autumn|fall|winter)"
    r"|(?:mon|tues|wednes|thurs|fri|satur|sun)days?|january|february|april|june|july|august|september|october|november|december"
    r"|(?:in|on|by|early|late|mid|since|until) (?:march|may)|(?:in|within) (?:an?|a few|some) (?:hours?|days?|weeks?|months?)"
    r"|(?:next|on|by|before|until) (?:mon|tues?|wed|thu(?:rs?)?|fri|sat|sun)|(?:in|by|before|until|since|early|late|mid) (?:jan|feb|aug|sept?|oct|nov|dec)"
    r"|(?:at|by|before|until) (?:christmas|easter|new year|diwali|eid)|(?:start|begin) (?:right away|straight away|at once|now|soon)|in no time"
    r"|deadline|deal(?! with)|(?:i|we) (?:agree|accept)|agreed)\b"
    r"|\b(?:i|we)(?: will|'ll| shall)\b(?! (?:come|get|write) back\b| (?:not|never) (?:write|email|contact)\b| (?:read|look|check|think)\b)",
    re.I,
)
# It also never says yes to a time or a sum that they name, or gives one with a number that we know from somewhere else.
_HOUR = r"(?:\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)"
_PART = r"(?:(?:morning|afternoon|evening|weekend)s?|noon|midday|midnight)"
_THING = r"(?:time|day|date|slot|hour|sum|amount|number|offer)"
_FINE = r"(?:fine|good|great|perfect|ok|okay|possible|right)"
_GOOD = rf"(?:works?|suits?|fits?|(?:is|are) best|(?:is|are|sounds?|looks?) (?:\w+ )?{_FINE})"
_STOP = r"(?= ?(?:[.,;:!?)]|$))"  # nothing comes behind it, so "it is good to know" does not count
_DONE = rf"(?:{_STOP}| (?:well |fine |best )?(?:for|with|by) (?:me|us)\b)"
_AGREED = re.compile("|".join((
    rf"\b\d{{1,2}}[:.]\d\d\b|\b{_HOUR} ?(?:am|pm|a\.m|p\.m|o'clock)\b|\b\d{{1,2}}h\b|\bhalf past\b|\bquarter (?:to|past)\b|\b\d{{1,2}}(?:st|nd|rd|th)\b",
    rf"\b\d{{1,2}} (?:march|may)\b|\b(?:march|may) \d{{1,2}}\b|\b(?:at|around) {_HOUR}(?:{_STOP}| (?:is|are|on|in the|for|then|works?|suits?)\b)",
    rf"\b(?:(?:in|on|at|over) the|this|that|next|any|every|at|after|before|by) (?:early |late )?{_PART}\b",
    # Noon it is. That time works. The sum you named is ok. What you offer is good. That's perfect.
    rf"\b(?:{_HOUR}|{_PART}) it is{_STOP}",
    rf"\b(?:(?:that|this|the|your) {_THING}|that|this|it|{_HOUR}|{_PART}|mon|tues?|wed|thu(?:rs?)?|fri|sat) {_GOOD}{_DONE}",
    rf"\b(?:{_THING}(?: that| which)? you \w+|what you (?:offer|say|said|name|pay|want|ask|suggest|propose)(?:ed|d)?) {_GOOD}{_DONE}",
    rf"\b(?:that|this|it)'s (?:\w+ )?{_FINE}{_DONE}",
    # Works for me. Fine with us. Sounds good. This suits me.
    rf"\b(?:works?|fits?|enough|{_FINE})(?: well| fine)? (?:for|with|by) (?:me|us)\b|\bsuits? (?:me|us)\b",
    rf"(?:^|(?<=[.!?,;:] ))sounds? (?:\w+ )?{_FINE}(?:{_STOP}| (?:to|for) (?:me|us)\b)",
    # We can do that. Let us do it. We take your offer. We are happy with that. We can go lower.
    rf"\b(?:i|we) can (?:do|make|match|manage) (?:that|this|it)(?:{_STOP}| (?:for (?:you|that|this)|by|at|then)\b)|\blet(?:'s| us) do (?:that|this|it){_STOP}",
    rf"\btake (?:your|the|that|this) (?:offer|sum|amount|slot|date)\b|\b(?:happy|fine|good|great|ok|okay) with (?:that|this|it|(?:your|the) {_THING})\b",
    r"\b(?:i|we) (?:can |could |may )?(?:go|come) (?:down|lower)\b|\bfor (?:less|nothing)\b",
    # See you then. I am free at that time. The slot is yours.
    r"\b(?:see|meet|call|talk to|speak to) you (?:then|there|at)\b|\b(?:meet|talk|speak|call|chat|free|time|until) then\b|\b(?:at|for) that (?:time|day|date|hour|sum)\b",
    r"\b(?:slot|time|day|date) is yours\b|\b(?:sav|keep|kept|hold|held|reserv)\w* (?:you )?(?:the|that|this|your) (?:slot|day|date)\b|\bconsider (?:it|that|this) done\b",
    r"\b(?:put|have|wrote) (?:it|that|this|you) (?:in|into|on|down in) (?:my|our|the) (?:calendar|diary)\b",
    r"\b(?:booked|confirmed)\b",
)), re.I | re.M)  # fmt: skip
# A day, a clock time or a date. It counts only in a sentence that fixes something, because "your lamp came out in April" is only a fact.
_SPAN = r"(?:in|within|after) (?:just |only |about )?(?:\d+|an?|one|two|three|four|five|six|seven|eight|nine|ten|a few|some)(?: (?:working|business))?[ -](?:hours?|days?|weeks?|months?)"
_A_TIME = re.compile(
    r"\b(?:mon|tues|wednes|thurs|fri|satur|sun)days?\b|\b(?:today|tonight|tomorrow)\b|\b(?:this|next|coming|in (?:an?|one|two|three"
    r"|a few)) (?:weeks?|months?|days?|hours?|morning|afternoon|evening|weekend)\b"
    rf"|\b{_SPAN}\b"
    r"|\b\d{1,2}[:.]\d\d\b|\b\d{1,2} ?(?:am|pm|a\.m|p\.m|o'clock)\b|\bat \d{1,2}\b(?! ?%)|\bat noon\b|\b\d{1,2}(?:st|nd|rd|th)\b"
    r"|\b\d{1,2} (?:january|february|march|april|may|june|july|august"
    r"|september|october|november|december)\b|\b(?:in|on|by|until|before) (?:january|february|april|june|july|august|september|october|november"
    r"|december)\b|\b(?:in|by|until|before) (?:march|may)\b",
    re.I,
)  # fmt: skip
_FIXES = re.compile(
    rf"\b(?:{_A_CALL}|free|available|appointment|slot|see you|visit you|come (?:by|over)|(?:i|we)(?:'ll| will| shall| can| could)|(?:i"
    rf"|we) (?:start|begin|deliver|finish)"
    r"|(?:can|could|shall) (?:i|we)|let(?:'s| us)|how about|what about|(?:is|be|are) (?:ready|done)|(?:suits?|works?|is|are) (?:\w+ )?(?:fine|good"
    r"|ok|okay|perfect|for (?:me|us|you)|you|me|us|well|best|too)|(?:be|is|are|arrives?) with you|in your hands|you(?:'ll| will| would)? (?:get|receive))\b",
    re.I,
)  # fmt: skip
_A_DEAL = re.compile(
    r"\bdeal\b(?! with)|\bagreed\b|\b(?:i|we)(?: \w+)? (?:agree|accept)\b|\b(?:booked|confirmed)\b|\bcount (?:me|us) in\b|\btake (?:your|the"
    r"|that) (?:offer|slot|date)\b"
    r"|\b(?:works|fine|good|perfect|ok|okay) (?:for|with|by) (?:me|us)\b|\bsee you (?:then|there)\b|\b(?:i|we) can (?:do|make) (?:that"
    r"|it)(?= ?(?:[.,;!]|$))",
    re.I,
)  # fmt: skip


_DELIVERS = re.compile(rf"\b(?:deliver(?:s|ed|y)?|ready|done|finish(?:ed)?|turnaround|send you|you (?:get|have) (?:it|them|the \w+))\b[^.!?]{{0,40}}\b(?:{_SPAN}|(?:by|before) (?:the end|next|mid)\b)", re.I)
_TAKES = re.compile(  # "a film takes us two days" fixes a time too
    r"\b(?:takes? us|we (?:only |just )?(?:need|take)|(?:films?|videos?|reels?|clips?|shoots?|edits?|editing|filming) (?:only |just )?takes?) (?:only |just |about |around )?"
    r"(?:\d+|an?|one|two|three|four|five|six|seven|eight|nine|ten|a few|some)(?: (?:working|business))?[ -](?:hours?|days?|weeks?|months?)\b", re.I,
)  # fmt: skip
# What an email may not say about a result, a body, your visits, your other clients, or how to answer.
RESULT = re.compile(
    r"\b(?:better|best|great|real|fast|quick|more|proven|good|amazing) results?\b|\b(?:get|see|bring|drive|deliver)s? (?:you )?results\b|\bproven to\b"
    r"|\b(?:double|triple|grow|boost|increase|skyrocket|multiply) (?:your |their |our )?(?:sales|revenue|reach|followers|orders|growth|engagement|business|brand|profits?)\b"
    r"|\bmore (?:sales|revenue|customers|clients|orders|followers|bookings|leads)\b|\b(?:go|goes|went|going) viral\b|\b\d+ ?x (?:more|growth|sales|reach|roas|return)\b"
    r"|\b\d+ ?(?:%|percent|per cent) (?:more|increase|growth|higher|lift|better)\b"
    r"|\b(?:sales|revenue|orders|followers|profits?)(?: will|'ll| can) (?:go up|grow|rise|increase|climb|double)\b"
    r"|\bmore (?:people|shoppers|buyers|visitors)(?: will|'ll| can) (?:buy|order|come|find|see|visit)\b", re.I,
)  # fmt: skip
HEALTH = re.compile(
    r"\b(?:cures?|cured|curing|heals|healed|healing|remed(?:y|ies)|medicin\w*|medically|therapeutic|clinically|dermatologist\w*|detox\w*|immunity)\b"
    r"|\btreats? (?:my|your|his|her|dry|oily|acne|pain)\b|\b(?:diabet\w*|cholesterol|blood (?:pressure|sugar)|eczema|psoriasis|acne|pimples?|dandruff|rash(?:es)?|allerg\w*)\b"
    r"|\b(?:infections?|arthritis|migraines?|pcos|pcod|thyroid|asthma|anxiety|insomnia|constipation|wrinkles?|pigmentation|dark (?:spots?|circles?)|scars?)\b"
    r"|\bhair ?(?:fall|loss|growth|regrowth)\b|\b(?:weight ?loss|lose weight|lost weight|lost \d+ ?(?:kg|kgs|kilos?|inches))\b|\banti[- ]?ag(?:e|ing|eing)\b"
    r"|\b(?:pain|stress)[- ]?(?:relief|free)\b", re.I,
)  # fmt: skip
VISIT = re.compile(
    r"\b(?:we|i)(?:'ve| have)? (?:just |recently |once |also |already |even |really |finally )?(?:bought|ordered|tried|tested|visited|used|tasted|wore|gifted) (?:your|the|one of|some of)\b"
    r"|\b(?:we|i) (?:also |already |even |really )?(?:use|own|wear) (?:your|one of your)\b"
    r"|\b(?:we|i)(?:'m| am|'re| are)? (?:just |really |truly |absolutely |all )?(?:love|loved|adore|admire|obsessed with|in love with) (?:your|the|how|what|this|it)\b"
    r"|\b(?:big|huge|great|long[- ]time) fans?\b|\bfans? of (?:your|the)\b|\bobsessed\b|\b(?:been|be) (?:following|a customer|your customer)\b|\bas (?:a|your) customer\b"
    r"|\b(?:i|we)(?:'ve| have)? (?:just )?(?:checked|looked at|went through|gone through|reviewed|scrolled|studied|audited|saw|seen)\b[^.!?]{0,40}\b(?:posts?|feed|reels?|instagram|grid|profile)\b"
    r"|\byour (?:last|latest|recent) (?:\w+ )?(?:posts?|reels?)\b", re.I,
)  # fmt: skip
BORROWED = re.compile(
    r"\b(?:brands?|labels?|companies|businesses|shops?|stores?|founders?|clients?) (?:\w+ )?(?:like|such as|similar to) (?:you|yours|this one)\b"
    r"|\bsimilar (?:brands?|labels?|companies|businesses|shops?|stores?|founders?|clients?)\b|\bbrands? in your (?:space|category|industry|segment|league)\b"
    r"|\b(?:our|other|past|previous|existing|happy|many|\d+) clients?\b|\b(?:we|i)(?:'ve| have)? (?:already )?(?:helped|worked with|grew|scaled)\b|\b(?:trusted|loved) by\b"
    r"|\b(?:for|with) (?:many |some |several |a few |two |three )?other (?:brands?|labels?|companies|businesses|shops?|stores?|founders?)\b", re.I,
)  # fmt: skip
KEYWORD = re.compile(
    r"(?i:\b(?:reply|answer|respond|comment|type|text|write|dm)(?: back)?(?: to this(?: email| message)?)?(?: me| us)?(?: just)?(?: with)?(?: just)?(?: the word)?) ?[\"\u201c']?"
    r"(?:(?i:yes|interested)|[A-Z]{3,})\b[\"\u201d']?|(?i:\bcomment (?:below|down)\b|\bthe word [\"\u201c']\w+)",
)  # fmt: skip


def known(conn: sqlite3.Connection, brand_id: int) -> tuple[str, ...]:
    """The name of a company, its person, and its saved facts. A text to them may use these words, also when a rule does not like one of them."""
    b = conn.execute("SELECT name, contact_name FROM brands WHERE id=?", (brand_id,)).fetchone()
    facts = conn.execute("SELECT text FROM facts WHERE brand_id=? AND active=1 AND kind NOT IN ('email','person') ORDER BY id LIMIT 40", (brand_id,))
    return *(b or ("", "")), *(f[0] for f in facts)


def _plain_words(text: str, me: Profile, own: Sequence[str], liked: bool = True) -> str:
    """The text without all names, without your own saved sentences, and without the exact words of a saved fact in quote marks. `liked` also takes out the words
    that you like, but not where a day or a deal is looked for: with "call" on that list, "call on Friday" must still be seen."""
    mine = [me.closing, *me.price_words, *(me.words_use if liked else ()), me.brand_name, me.owner_name]
    text = wording.cut(wording.without_own(text, me), sorted((wording.flat(x) for x in mine if x.strip()), key=len, reverse=True))
    said = [wording.run(x) for x in own]
    text = re.sub(r"[\"\u201c]([^\"\u201c\u201d\n]{3,400})[\"\u201d]", lambda m: " | " if any(wording.run(m[1]) in x for x in said) else m[0], text)
    for name in own[:2]:  # a person can be called June, and a shop Epic Lamps
        for one in dict.fromkeys((wording.flat(name), wording.flat(own[1]).partition(" ")[0])):
            text = re.sub(rf"(?<!\w){re.escape(one)}(?!\w)", " | ", text, flags=re.I) if one else text
    return text


def _covered(found: str, sentence: str, own: Sequence[str]) -> bool:
    """Do these words come from a saved fact? They stand there with the same word next to them, and the sentence is about the same thing.
    So "open every Sunday" can stay, and "Sunday suits me" cannot."""
    before, _, after = wording.run(sentence).partition(wording.run(found))
    near = [f" {w}{wording.run(found)}" for w in before.split()[-1:]] + [f"{wording.run(found)}{w} " for w in after.split()[:1]] or [wording.run(found)]
    return any(any(x in wording.run(f) for x in near) and len(wording.content(f) & wording.content(sentence)) >= 2 for f in own[2:])


def _sentences(text: str) -> list[str]:
    return re.split(r"(?<=[.!?])\s+", text)


def _first_hit(rx: re.Pattern[str], text: str, own: Sequence[str]) -> str:
    return next((m[0] for one in _sentences(text) for m in rx.finditer(one) if not _covered(m[0], one, own)), "")


def _fixes(text: str, own: Sequence[str]) -> str:
    """The first day, time, delivery date or deal that this text names or agrees."""
    for one in _sentences(text):
        found = _A_DEAL.search(one) or _DELIVERS.search(one) or _TAKES.search(one) or _FIXES.search(one) and _A_TIME.search(one)
        found = found or re.search(rf"\b{_A_CALL}", one, re.I) and (_AGREED.search(one) or _FIXED.search(one))
        if found and not _covered(found[0], one, own):
            return found[0]
    return ""


def loud(text: str, me: Profile, own: Sequence[str] = ()) -> list[dict[str, Any]]:
    """Big words and promises. Your own names and sentences may hold such a word, and so may the name and the saved facts of the company."""
    text = _plain_words(text, me, own)
    hype, promise = _first_hit(HYPE, text, own), _first_hit(PROMISE, text, own) or _first_hit(RESULT, text, own)
    return [
        _row("No big words", f'This word is too big: "{hype}". Say what is true in plain words.' if hype else ""),
        _row("No promise", f'This promises something: "{promise}". Take it out.' if promise else ""),
    ]


def invented(text: str, me: Profile, own: Sequence[str] = ()) -> list[dict[str, Any]]:
    """What nobody told the app: a claim about health, a visit, other clients, and a word that somebody has to send back."""
    text = _plain_words(text, me, own)
    health, visit, others, key = (_first_hit(rx, text, own) for rx in (HEALTH, VISIT, BORROWED, KEYWORD))
    return [
        _row("No health claim", f'This speaks about health: "{health}". Take it out. Only a saved fact may say it.' if health else ""),
        _row("No made-up visit or praise", f'This says what you did not tell the app: "{visit}". Say only what a saved fact shows.' if visit else ""),
        _row("No borrowed proof", f'This uses other clients as proof: "{others}". Use only your own saved proof, word for word.' if others else ""),
        _row("No code word", f'This asks for a code word: "{key}". Ask your normal question.' if key else ""),
    ]


# The list --------------------------------------------------------------------------------------------------------------


def _row(label: str, why: str, *, hard: bool = True) -> dict[str, Any]:
    return {"ok": not why, "hard": hard, "label": label, "why": why}


def _holds(text: str, words: str) -> bool:
    """Whole words, in big or small letters, also over the end of a line."""
    words = fold(words).split()
    return bool(words and re.search(rf"(?<!\w){r'\s+'.join(map(re.escape, words))}(?!\w)", fold(text), re.I))


def _both(text: str, me: Profile) -> list[dict[str, Any]]:
    """The hard rules that count for any words that go out."""
    price, slot = money(text, me), SLOT.search(unicodedata.normalize("NFKC", text))
    banned = next((w for w in me.banned_words if _holds(text, w)), "")
    money_word = next((w for w in me.price_never if _holds(text, w)), "")
    rival = next((w for w in me.competitors if _holds(text, w)), "")
    example = next((EXAMPLE[k] for k in ("brand_name", "owner_name") if _holds(text, str(EXAMPLE[k]))), "")
    linked = links(text, me)
    return [
        _row("No price", f'This looks like a price or a gift: "{price}". Take it out, or use a price sentence from Set up.' if price else ""),
        _row("No long dash", "There is a long dash. Use a comma or a full stop." if DASH.search(text) else ""),
        _row("No empty slot", f'A slot is not filled in: "{slot[0][:60]}".' if slot else ""),
        _row("No banned word", f'You do not want this word: "{banned}".' if banned else ""),
        _row("No money words you ruled out", f'You never want to say this about money: "{money_word}". Take it out.' if money_word else ""),
        _row("No competitor named", f'This names a competitor: "{rival}". Take the name out, and name no other company.' if rival else ""),
        _row("No example text", f'"{example}" is only an example. Write your own name.' if example else ""),
        _row("No strange link", f'Only your own links from Set up may stand here, letter by letter: "{linked[0][:80]}".' if linked else ""),
    ]


def _easy(text: str, me: Profile) -> list[dict[str, Any]]:
    advice = plain.check(text, (me.brand_name, me.owner_name), me.closing)["why"]
    asked = len(re.findall(r"\?+", text))
    return [
        _row("Easy English", advice[0] if advice else "", hard=False),
        _row("One question", f"There are {asked} questions. One is easier to answer." if asked > 1 else "", hard=False),
    ]


def count(text: str) -> int:
    return sum(1 for w in text.split() if re.search(r"\w", w))


def _lines(text: str) -> list[str]:
    return [" ".join(x.split()) for x in text.split("\n") if x.strip()]


def check(subject: str, body: str, kind: str, me: Profile, own: Sequence[str] = ()) -> list[dict[str, Any]]:
    """One row for each rule. `why` says in plain words what to change, and is empty when the rule is kept. `own` is what `known` says about the
    company, so its own words may stand in the text."""
    subject, body = subject or "", (body or "").replace("\r\n", "\n")
    if len(subject) + len(body) > MOST_LETTERS:
        return [_row("Text", f"The email is too long. Use {me.words_max} words or fewer.")]
    title = subject.strip() if kind == "first" else re.sub(r"^re:\s*", "", subject.strip(), flags=re.I)
    bad_subject = (
        "Write a subject." if not title
        else "The subject must be one line." if len(subject.strip().splitlines()) > 1
        else f"The subject has {len(title)} letters. Use {MOST_SUBJECT} or fewer." if len(title) > MOST_SUBJECT else ""
    )  # fmt: skip
    words, low = count(body), me.words_min if kind == "first" else 0
    size = (
        "" if not body.strip()
        else f"The email has {words} words. Use {low} or more." if words < low
        else f"The email has {words} words. Use {me.words_max} or fewer." if words > me.words_max else ""
    )  # fmt: skip
    last, end = _lines(body), _lines(me.closing)
    closed = "" if end and last[-len(end):] == end else f'The email must end with "{" / ".join(end)}".' if end else "Write your name in Set up."
    rows = [
        _row("Subject", bad_subject),
        _row("Text", "" if body.strip() else "The email is empty."),
        _row("Number of words", size),
        _row("Your name at the end", closed),
        *_both(f"{subject}\n\n{body}", me),
        *_easy(body, me),
    ]
    if kind != "reply":
        whole = f"{subject}\n\n{body}"
        day = _fixes(_plain_words(whole, me, own, liked=False), own)
        rows += [*loud(whole, me, own), *invented(whole, me, own)]
        rows.append(_row("No day, no time and no deal", f'This names or agrees something: "{day}". Take it out. You agree a time or a deal yourself, later.' if day else ""))
        rows.append(_row("Short subject", f"The subject has {count(title)} words. {SHORT_SUBJECT} or fewer are easier to read." if count(title) > SHORT_SUBJECT else "", hard=False))
        asks = " ".join(fold(me.call_to_action).split()).casefold()
        there = bool(asks) and asks in " ".join(fold(body).split()).casefold()
        rows.append(_row("Your question", "" if there else f'Your question from Set up is missing: "{me.call_to_action}".', hard=False))
    return rows


def check_text(text: str, me: Profile) -> list[dict[str, Any]]:
    """For any words that you paste. It also looks for names from the do-not-contact list."""
    text = (text or "").replace("\r\n", "\n")
    if len(text) > MOST_LETTERS:
        return [_row("Text", f"This text is too long to check. Paste {MOST_LETTERS} letters or fewer.")]
    try:
        named = exclusions.named_in(text)
        who = f"It names somebody from your do-not-contact list: {named[0]}." if named else ""
    except ValueError as broken:
        who = str(broken)
    return [
        _row("Text", "" if text.strip() else "Paste a text first."),
        _row("Do-not-contact list", who),
        *_both(text, me),
        *_easy(text, me),
    ]
