"""Writes the emails. The AI may use only saved facts and your own words from Set up, and code checks each draft. Without an AI,
or when its drafts are no good, a plain text is made. Nothing here gives a yes or sends."""

from __future__ import annotations

import contextlib
import json
import re
import sqlite3
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import date, timedelta
from itertools import combinations
from typing import Any

import httpx

from . import (
    approval,
    asks,
    auditor,
    clock,
    db,
    exclusions,
    lanes,
    mailcheck,
    near,
    ownwords,
    profile,
    replies,
    rules,
    sender,
    signals,
    size,
)
from .profile import MEETS, MODES, Meet, Profile
from .rules import _A_CALL, _AGREED, _FIXED
from .wording import _SMALL, content, cut, flat, names, spoken_same, uses, without_own
from .wording import first_sentence as _first_sentence
from .wording import line as _line
from .wording import sentence as _sentence
from .wording import tidy as _tidy
from .wording import words as _words

SIMPLE = "simple text"
REPEATS = "This says nearly the same as the email to another company. Pick another fact, or say it in other words."
LIKE_ANOTHER = "This reads much like your email to another company. Change some words before your yes, so it is only for them."
SAME_DETAIL = "Another company got an email with the same detail. Add a fact that is only true for this one."
TO_SKIP = "The AI thinks that this brand is a kind you skip. Look at its facts before your yes."
NO_NAMES = "The words name somebody who may not stand there. Take out the names of other companies and people."
REPAIRS = 2
MOST_FACTS = 20
# Every text starts with the first of these that is there. The words of a customer are the best reason to write, and a rating is never the first line.
BEST = ("quote", "review", "bestseller", "launch", "news", "creators", "job", "product", "story", "material", "place")
WEAK = ("title", "about", "rating")
NEEDED = "\n\u200c\u200d\u200e\u200f"  # signs that nobody sees but that a text needs: the end of a line, and the joiners of some languages
# Do they clearly ask for a call? One word that may mean no is enough to say that they do not.
_WANTS_CALL = re.compile(
    r"\b(?:(?:can|could|shall|should|would|will) (?:we|you|i)|(?:we|i) (?:can|could)|let's|lets|let us|happy|(?:love|like|want|need|prefer) (?:to|an?)|open (?:to|for)|up for"
    rf"|book|schedule|set up|arrange|jump on|hop on|time for|when (?:can|could|are|is)|yes|sure|please|give (?:me|us))\b[^.!?\n]{{0,80}}?\b{_A_CALL}"
    r"|\ban? (?:\w+ ){0,3}?(?:call|meeting|chat) (?:would be|is|sounds|works|suits)\b|(?:^|[.!?\n] ?)(?:call|ring|phone) (?:me|us)\b",
    re.I,
)
_NO_CALL = re.compile(
    r"\b(?:no|not|nope|never|stop\w*|unsubscri\w*|remov\w*|without|dont|cannot|cant|wont|opt(?:ed|ing)?[- ]out|cancel\w*|delete|spam|lawyer)\b|n't\b"
    r"|\b(?:take|leave) (?:me|us)\b|\bout of (?:the )?office\b|\bauto(?:matic)?[- ]?reply\b",
    re.I,
)

# Words that may have a big first letter without being a name that somebody made up.
_PLAIN = _SMALL | frozenset(
    "january february march april may june july august september october november december monday tuesday wednesday thursday friday saturday sunday"
    " thanksgiving christmas easter halloween diwali holi eid ramadan hanukkah valentine mother father day year eve"
    " instagram linkedin google facebook youtube tiktok whatsapp pinterest gmail internet web website online email reel reels story stories shorts iphone"
    " ai ceo dm dms diy faq faqs hd ok pdf pr ps qr seo tv ugc b2b b2c cgi vfx asmr gif led usb mr mrs ms dr prof st"
    " english hindi spanish french german italian portuguese dutch arabic chinese japanese korean russian turkish polish greek hebrew swedish danish"
    " norwegian finnish czech hungarian romanian ukrainian thai vietnamese indonesian swahili urdu bengali tamil telugu marathi gujarati punjabi kannada malayalam"
    " dear thanks thank best kind warm regards wishes cheers team founder owner please let home about page collection shop uk eu usa".split()
)
_TITLE_WORDS = frozenset("short quick question idea thought note look film video photo small little simple".split())  # in a subject where each word is big
_NO_END = re.compile(r"(?<![\w.])(?!(?:P\.\s?S|U\.\s?[SK])\.)(?:Mr|Mrs|Ms|Dr|Prof|St|e\.g|i\.e|vs|(?:[A-HJ-Z]\.\s?)*[A-HJ-Z])\.(?=\s+[A-Z])")  # this dot ends no sentence
_ITEM = re.compile(r"(?m)(^[ \t]*|\()(\d{1,2}|[a-zA-Z])\)(?=\s)")  # 1) or (1) in front of a point of a list
_SALE_DAY = re.compile(r"\b(?:Black(?=\s+Friday)|Cyber(?=\s+Monday)|Boxing(?=\s+Day))\b", re.I)
_PLAIN_LETTERS = str.maketrans("\u00f8\u00d8\u0142\u0141\u0111\u0110", "oOlLdD", "\u2122\u2120")  # a stroke is no accent, and the sign of a trade mark is no letter
_NEW_START = re.compile(r"\n|[.!?\u2026][\"'\u201d\u2019)\]*_]*\s")


class NotGood(ValueError):
    """The words of an AI agent break a rule, so nothing was saved. `bad` says each point in words that help to repair it."""

    def __init__(self, bad: list[str]) -> None:
        super().__init__(" ".join(bad))
        self.bad = bad


class NoDraft(ValueError):
    """There is no answer to draft, and nothing is broken. The words say why."""


# Small helpers ---------------------------------------------------------------------------------------------------------


def _greeting(brand: Mapping[str, Any]) -> str:
    first = (_line(brand["contact_name"]).split() or [""])[0].strip(",.")
    return f"Hi {first}," if first else f"Hi {_line(brand['name'])} team,"


def _listed(lines: Sequence[str]) -> str:
    return " ".join(_sentence(x) for x in lines) or "none"


def _hard(subject: str, body: str, kind: str, me: Profile, own: Sequence[str] = ()) -> list[str]:
    return [r["why"] for r in rules.check(subject, body, kind, me, own) if r["hard"] and not r["ok"]]


def _own(brand: Mapping[str, Any], facts: Sequence[Mapping[str, Any]]) -> tuple[str, ...]:
    """The same as rules.known, for facts that are at hand."""
    return str(brand["name"]), str(brand["contact_name"]), *(str(f["text"]) for f in facts)


def _named(subject: str, body: str) -> list[str]:
    who = exclusions.named_in(f"{subject}\n{body}")
    return [f"The text names somebody from your do-not-contact list: {who[0]}."] if who else []


def _ready_profile() -> Profile:
    me = profile.load()
    _complete(me)
    return me


def _complete(me: Profile) -> None:
    if missing := me.missing():
        raise ValueError(f"Set up is not finished: {', '.join(missing)}.")


def _facts(conn: sqlite3.Connection, brand_id: int) -> list[sqlite3.Row]:
    """Only facts with a source, the best one for the first line first. A found email address is no fact for a text, and old news are none any more. The name of
    the website counts only while there is little else."""
    found = db.rows(
        conn, "SELECT * FROM facts WHERE brand_id=? AND active=1 AND trim(source)<>'' AND trim(text)<>'' AND kind NOT IN ('email','person') ORDER BY id", brand_id
    )
    found = sorted((f for f in found if not signals.too_old(f)), key=lambda f: (_rank(f), f["id"]))
    better = [f for f in found if f["kind"] != "title"]
    return (better if len(better) > 2 else found)[:MOST_FACTS]


def _rank(fact: Mapping[str, Any]) -> int:
    """Your own notes and all other kinds stand between the good ones and the weak ones."""
    kind = fact["kind"]
    return BEST.index(kind) if kind in BEST else len(BEST) + (1 + WEAK.index(kind) if kind in WEAK else 0)


def _unused(conn: sqlite3.Connection, brand_id: int, facts: Sequence[sqlite3.Row]) -> tuple[list[sqlite3.Row], bool]:
    """(the facts that stand in no first email to another company, is something left?). Two shops of one house can say the same about themselves."""
    said = [r[0] for r in db.rows(
        conn, "SELECT DISTINCT f.text FROM drafts d, json_each(d.fact_ids) j JOIN facts f ON f.id=j.value WHERE d.kind='first' AND d.brand_id<>?"
        " AND d.status IN ('ready','approved','sent')", brand_id)]  # fmt: skip
    free = [f for f in facts if not any(spoken_same(f["text"], x) for x in said)]
    return (free, True) if free else (list(facts), False)


def _behind(text: str, facts: Sequence[Mapping[str, Any]], brand: Mapping[str, Any], me: Profile) -> str:
    """The ids of the facts that a text really speaks about, for the database. When one of them is gone later, the text is old."""
    there, out = content(without_own(text, me)), []
    for f in facts:
        words = content(f["text"], content(names(brand)))
        if uses(text, f["text"], brand, me) and len(words & there) >= 0.6 * len(words):
            out.append(int(f["id"]))
    return json.dumps(out)


# The first email -------------------------------------------------------------------------------------------------------


def simple(brand: Mapping[str, Any], facts: Sequence[Mapping[str, Any]], me: Profile) -> tuple[str, str]:
    """(subject, text) made without an AI, from your own words and one fact. It takes the first mix that keeps every hard rule."""
    name, first = _line(brand["name"]), _greeting(brand)
    usual_subject = next((s for s in (f"A question for {name}", "A short question") if len(s) <= rules.MOST_SUBJECT), "")
    more = [_sentence(me.proof[0]) if me.proof else _first_sentence(me.why_us)] if me.proof or me.why_us.strip() else []
    more += ["If this is not for you, just tell me. Then I will not write again.", "You can answer this email in one short line.",
             "I read about your work and thought that this may fit you well.", "If you like, tell me what you want to show first."]  # fmt: skip
    usual = {0, 1} if me.proof or me.why_us.strip() else {0}
    picks = [set(c) for n in range(len(more) + 1) for c in combinations(range(len(more)), n)]
    picks.sort(key=lambda c: (len(c ^ usual), sorted(c)))
    order = sorted(facts, key=_rank)
    order = [f for f in order if f["kind"] != "rating"] or order
    made = None
    for fact in order:
        for subject, pick in ((s, p) for s in dict.fromkeys(filter(None, (_subject(name, fact), usual_subject))) for p in picks):
            parts = [first, _opens(name, fact),
                     f"I am {_line(me.owner_name)} from {_line(me.brand_name)}. {_sentence(me.offer)}",
                     *(more[i] for i in sorted(pick)), _tidy(me.call_to_action).strip(), me.closing]  # fmt: skip
            text = "\n\n".join(parts)
            made = made or (usual_subject, text)
            if not _hard(subject, text, "first", me, _own(brand, facts)):
                return subject, text
    if made is None:
        raise ValueError("There is no fact about this brand yet.")
    return made


def _opens(name: str, fact: Mapping[str, Any]) -> str:
    """The first line. What stands on their own website is said like this, and what you wrote down yourself is not."""
    where = f"I read this on the website of {name}:" if fact["kind"] in ("quote", "bestseller", "launch", "news", "job", "creators") else f"I read this about {name}:"
    return f"{where} {_sentence(fact['text'])}"


def _subject(name: str, fact: Mapping[str, Any]) -> str:
    """Their own product and their name, like Moon Lamp at Clay & Moon. Nothing when that gets long."""
    fact = dict(fact)
    thing = fact.get("quote") if fact["kind"] in ("bestseller", "launch") else fact["text"].partition(":")[0] if fact["kind"] == "product" and ":" in fact["text"] else ""
    thing = _line(thing)
    return f"{thing} at {name}" if 0 < rules.count(thing) <= 4 and rules.count(name) <= 3 and len(thing) + len(name) <= 50 and not re.search(r"[.!?:\"]", thing) else ""


def _minutes(me: Profile) -> str:
    """The length of a first call."""
    return str(me.meet.minutes[me.meet.first])


def _own_words(brand: Mapping[str, Any], facts: Sequence[Mapping[str, Any]], me: Profile) -> list[str]:
    """What an AI may take a number or a name from: your answers, the names of the brand and its facts."""
    return [me.brand_name, me.owner_name, me.sells, me.offer, me.target_client, me.call_to_action, me.website, me.closing, *me.proof, *me.price_words,
            me.problem, me.why_us, me.service_area, *me.words_use, _minutes(me), str(brand["name"]), str(brand["contact_name"]), *(str(f["text"]) for f in facts)]  # fmt: skip


def _known_numbers(facts: Sequence[Mapping[str, Any]], brand: Mapping[str, Any], me: Profile) -> set[str]:
    return rules.numbers("\n".join(_own_words(brand, facts, me)))


def _bare(text: str) -> str:
    """The same text without accents and trade mark signs, so a cafe is a cafe."""
    text = text.translate(_PLAIN_LETTERS)
    return unicodedata.normalize("NFC", "".join(c for c in unicodedata.normalize("NFKD", text) if unicodedata.category(c) != "Mn"))


def _forms(word: str) -> set[str]:
    """The word, and the same word when it is only one: lamps and lamp."""
    more = [word.removesuffix("s"), re.sub("ies$", "y", word), re.sub("(?<=[sxzh])es$", "", word)]
    return {word, *(x for x in more if len(x) > 2)}


def _known_names(facts: Sequence[Mapping[str, Any]], brand: Mapping[str, Any], me: Profile) -> set[str]:
    """All words that a name may be made of. Your competitors are not in it, and no rule of yours that says what must not stand there."""
    row, calm = dict(brand), [x for x in me.rules if not re.search(r"\b(?:never|no|not|nobody|without|avoid)\b|n't\b", flat(x), re.I)]
    about = [str(row.get(k) or "") for k in ("website", "domain", "instagram", "category", "city", "contact_role", "contact_email", "notes")]
    said = _words(_bare("\n".join([*_own_words(brand, facts, me), *about, *calm, me.languages, *me.social_links, *me.faqs, *me.objections])))
    pairs = (a + b for a, b in zip(said, said[1:], strict=False))  # Clay & Moon can be written ClayMoon
    return {x for w in {*said, *pairs, *_PLAIN} for x in _forms(w)}


def _odd_names(text: str, known: set[str]) -> list[str]:
    """Names in a text of an AI that stand nowhere in what the app knows. A big letter at the start of a sentence or a line says nothing."""
    text = _ITEM.sub(r"\1\2.", _NO_END.sub(lambda m: f"{m[0][:-1]} ", _bare(text)))
    text = _SALE_DAY.sub(lambda m: m[0].lower(), text)
    out: list[list[str]] = []
    end, run = 0, []  # the end of the word before, and the big words that stand side by side, because Paper Fox is one name
    for m in re.finditer(r"[^\W_]+", text):
        gap, word = text[end : m.start()], m[0]
        starts = not end or _NEW_START.search(gap) or ":" in gap and re.match(r"\s+[a-z]", text[m.end() :])
        end, plain = m.end(), flat(word).casefold()
        if not word[0].isalpha() or word == word.lower() or len(plain) < 2 or _forms(plain) & _PLAIN:
            run = []
            continue
        beside = run and not starts and re.fullmatch(r"[\s&.'\u2019-]{1,3}", gap)
        run = run if beside else []
        run.append(word)
        home = (plain.removesuffix(x) for x in ("n", "an", "ian", "ese", "ish") if plain.endswith(x))  # Indian, when a fact says India
        if not starts and not _forms(plain) & known and not any(len(x) > 3 and x in known for x in home) and not any(run is x for x in out):
            out.append(run)
    return list(dict.fromkeys(" ".join(x) for x in out if "".join(x).casefold() not in known))


def _names_wrong(subject: str, body: str, facts: Sequence[Mapping[str, Any]], brand: Mapping[str, Any], me: Profile) -> list[str]:
    """Only for the words of an AI. You may name whom you like."""
    known, front = _known_names(facts, brand, me), body.strip().removesuffix(me.closing).removeprefix(_greeting(brand))
    big = [w for w in re.findall(r"[^\W\d_]+", subject) if w.casefold() not in _SMALL]
    titled = {x for w in re.findall(r"[^\W_]+", _bare(front)) if w == w.lower() for x in _forms(w)} | _TITLE_WORDS if all(w != w.lower() for w in big) else set()
    odd = dict.fromkeys([*_odd_names(subject, known | titled), *_odd_names(front, known)])
    return [f"This name is in no fact: {x[:60]}. Take it out. If it is a normal word, begin it with a small letter." for x in [*odd][:3]]


def _text(value: Any) -> str:
    """The words of an AI, without signs that nobody can see. Such a sign can hide a price from the rules, or an order from you."""
    text = value.replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ") if isinstance(value, str) else ""
    text = _tidy("".join(c for c in text if c in NEEDED or unicodedata.category(c) not in ("Cc", "Cf", "Co", "Cs")))
    return (text if "\n" in text else text.replace("\\n", "\n")).strip()


def _mask_left(text: str, me: Profile) -> list[str]:
    """The AI sees (email) and (phone) where we hid something. Such a word must not go out to a person."""
    found = re.search(r"\((?:email|phone)\)", text.strip().removesuffix(me.closing), re.I)
    return [f"Do not write {found[0]}. Leave the contact out."] if found else []


def _wrong(said: Mapping[str, Any], subject: str, body: str, facts: Sequence[Mapping[str, Any]], brand: Mapping[str, Any], me: Profile) -> list[str]:
    """Everything that makes an AI draft no good, in words that the AI can use to repair it."""
    greeting, known, count = _greeting(brand), _known_numbers(facts, brand, me), len(facts)
    hard = _hard(subject, body, "first", me, _own(brand, facts))
    if len(subject) + len(body) > rules.MOST_LETTERS:  # a giant text could keep the app busy for a long time
        return hard
    ids = said.get("fact_ids")
    out = []
    if not isinstance(ids, list) or not ids or any(type(i) is not int or not 1 <= i <= count for i in ids):
        out.append("fact_ids must be the numbers of the facts that you used.")
    elif not any(uses(_opening(body, greeting), facts[i - 1]["text"], brand, me) for i in ids):
        out.append(f"Begin with the fact that you name. The first lines after the greeting must use the words of fact {ids[0]}.")
    elif len(facts) > 1 and all(facts[i - 1]["kind"] == "rating" for i in ids):
        out.append("Do not begin with a star rating. Begin with another fact.")
    if asks_wrong := _question_wrong(body, facts, me):
        out.append(asks_wrong)
    if odd := rules.numbers(f"{subject}\n{body}") - known:
        out.append(f"This number is not in the facts: {sorted(odd)[0]}. Take it out.")
    if not body.startswith(greeting):
        out.append(f'The text must start with "{greeting}".')
    if _named(subject, body):  # the AI never hears why, because your do-not-contact list stays on this Mac
        out.append("Write only about this company. Do not name any other company or person.")
    else:
        out += _names_wrong(subject, body, facts, brand, me)
    return out + _mask_left(f"{subject}\n{body}", me) + hard


def _question_wrong(body: str, facts: Sequence[Mapping[str, Any]], me: Profile) -> str:
    """One clear question: your own one from Set up. A question inside the words of a fact does not count."""
    own = [me.call_to_action, *(str(f["text"]) for f in facts), *re.findall(r"\"([^\"]+)\"", " ".join(str(f["text"]) for f in facts))]
    rest = cut(body, sorted((flat(x) for x in own if x.strip()), key=len, reverse=True))
    if flat(me.call_to_action).rstrip(".").casefold() not in flat(body).casefold():
        return f'Ask this question, word for word: "{_line(me.call_to_action)}"'
    return "Ask only the one question. Take the other questions out." if re.search(r"[?\u061f]", rest.replace(" | ?", " | ")) else ""


def _opening(body: str, greeting: str) -> str:
    """The first paragraph after the greeting."""
    rest = body.removeprefix(greeting).strip()
    return re.split(r"\n\s*\n", rest, maxsplit=1)[0]


def _own_masked(text: str, me: Profile) -> str:
    """Hides contacts, but not in your last lines, because the AI has to copy them word for word."""
    front = text.removesuffix(me.closing)
    return lanes.masked(front) + text[len(front) :]


def first_values(brand: Mapping[str, Any], facts: Sequence[Mapping[str, Any]], me: Profile) -> dict[str, Any]:
    """What an AI gets to see to write a first email."""
    return {
        "brand_name": me.brand_name, "owner_name": me.owner_name, "sells": me.sold, "offer": me.offer, "target_client": me.target_client,
        "skip_clients": me.skip_clients or "nobody", "voice": me.voice,
        "proof": _listed(me.proof), "rules": "\n".join(f"- {r}" for r in me.all_rules) or "- none", "call_to_action": me.call_to_action,
        "sign_off": me.closing, "words_min": me.words_min, "words_max": me.words_max, "price_words": _listed(me.price_words),
        "banned_words": ", ".join(me.banned_words) or "none", "greeting": _greeting(brand), "company": _line(brand["name"]),
        "facts": "\n".join(f"{n}. {lanes.masked(_line(f['text']))}" for n, f in enumerate(facts, 1)), "rejected": "none", "problems": "none",
        "problem": me.problem or "not known", "why_us": me.why_us or "not known", "service_area": me.service_area or "not known",
        "languages": me.languages or "not known", "words_use": ", ".join(me.words_use) or "none", "competitors": ", ".join(me.competitors) or "none",
    }  # fmt: skip


class Rests(ValueError):
    """Your AI is only full or busy now. Work that nobody waits for is done later, so you never get a simple text for no reason."""


def _with_ai(
    brand: Mapping[str, Any], facts: Sequence[Mapping[str, Any]], me: Profile, http: httpx.BaseTransport | None, patient: bool = False,
    *, like: Callable[[str], bool] | None = None,
) -> tuple[str, str, str, str]:  # fmt: skip
    """(subject, text, model, note). Without a good draft the first three are empty. The note is for you. `like` knows the emails to others.
    A good text that only repeats one of them is kept, in case the AI finds no better one."""
    spare = ("", "", "", "")
    values = first_values(brand, facts, me)
    for _ in range(REPAIRS + 1):
        try:
            said = lanes.ask("write_email", "write_email.v1", values, http=http)
        except lanes.LanesOff as off:
            if patient and off.rests and not spare[2]:
                raise Rests("Your AI rests now, so this email is written later.") from None
            return spare
        if lanes.orders(said):
            return "", "", "", "A fact may hold orders for an AI, so no AI text was used. Read the facts of this brand."
        subject, body = _line(_text(said.get("subject"))), _text(said.get("body"))
        bad = _wrong(said, subject, body, facts, brand, me)
        if not bad:
            spare = subject, body, said.model, TO_SKIP if me.skip_clients and said.get("to_skip") is True else ""
            if not like or not like(body):
                return spare
            bad = [REPEATS]
        values |= {"rejected": _own_masked(f"{subject}\n\n{body}", me)[:4000], "problems": "\n".join(f"- {x}" for x in bad)}
    return spare


def _from_agent(
    said: Mapping[str, Any], who: str, brand: Mapping[str, Any], facts: Sequence[Mapping[str, Any]], me: Profile
) -> tuple[str, str, str, str]:  # fmt: skip
    """The same as _compose, from the words of an AI agent. They pass the same checks as the words of every other AI."""
    if lanes.orders(said):
        raise ValueError("A fact may hold orders for an AI, so nothing was saved. Tell the owner to read the facts of this brand.")
    subject, body = _line(_text(said.get("subject"))), _text(said.get("body"))
    if bad := _wrong(said, subject, body, facts, brand, me):
        raise NotGood(bad)
    return subject, body, who, TO_SKIP if me.skip_clients and said.get("to_skip") is True else ""


def _compose(
    brand: Mapping[str, Any], facts: Sequence[Mapping[str, Any]], me: Profile, http: httpx.BaseTransport | None, patient: bool = False,
    *, like: Callable[[str], bool] | None = None,
) -> tuple[str, str, str, str]:  # fmt: skip
    """(subject, text, made by, why). `why` is empty when there is nothing to tell you. Your own words come first, then those of an AI."""
    ranked = sorted((f for f in facts if f["kind"] != "rating"), key=_rank)
    if own := ownwords.email(brand, ranked, me, f"A question for {_line(brand['name'])}"[: rules.MOST_SUBJECT]):
        return *own, ownwords.MADE_BY, next(iter(_named(*own)), "")
    subject, body, model, note = _with_ai(brand, facts, me, http, patient, like=like)
    if model:
        return subject, body, model, note
    subject, body = simple(brand, facts, me)
    bad = _hard(subject, body, "first", me, _own(brand, facts)) + _named(subject, body)
    return subject, body, SIMPLE, bad[0] if bad else note


def _like_another(conn: sqlite3.Connection, brand: Mapping[str, Any], me: Profile) -> Callable[[str], bool]:
    from . import messages  # late, because it needs this file

    return messages.email_like_another(conn, brand, me)


def _may_write(conn: sqlite3.Connection, brand_id: int) -> sqlite3.Row:
    b = db.one(conn, "SELECT * FROM brands WHERE id=?", brand_id)
    if not b:
        raise ValueError("This brand is gone.")
    if b["status"] == "stopped" or exclusions.hit(dict(b)):
        raise ValueError("This brand is on your do-not-contact list or was stopped.")
    if b["status"] == "no":
        raise ValueError("You said that this brand is not a fit.")
    if not profile.ADDRESS.fullmatch(b["contact_email"]):
        raise ValueError("Add the email address of a person first.")
    if db.wrote_back(conn, brand_id):
        raise ValueError("This brand wrote back. Answer by hand.")
    for d in db.rows(conn, "SELECT id, status, to_email FROM drafts WHERE brand_id=? AND kind='first'", brand_id):
        if d["status"] == "sent" and mailcheck.came_back(conn, d["to_email"]):
            continue  # nobody got that one, and you saved another address
        if d["status"] == "parked":
            raise ValueError("A first email for this brand is put aside. Bring it back, or say no to it.")
        if d["status"] in ("ready", "approved", "sent") or approval._in_flight(conn, d["id"]):
            raise ValueError("This brand already has a first email.")
    if near.question(conn, b):
        raise ValueError(near.WAITS)
    if waits := asks.waits(conn, brand_id):
        raise ValueError(waits)
    from . import messages  # late, because it needs this file

    if soon := messages.too_soon(conn, brand_id, "email"):
        raise ValueError(soon)
    if missing := size.waits(conn, brand_id, profile.load()):
        raise ValueError(" ".join(missing))
    return b


def _insert(conn: sqlite3.Connection, **row: Any) -> int:
    row |= {"status": "ready", "created_at": clock.iso()}
    marks = ",".join("?" * len(row))
    return int(conn.execute(f"INSERT INTO drafts({','.join(row)}) VALUES ({marks})", tuple(row.values())).lastrowid or 0)


def ready_to_write(conn: sqlite3.Connection, brand_id: int) -> tuple[sqlite3.Row, list[sqlite3.Row], Profile]:
    """(brand, facts, your answers) when a first email may be written now. A ValueError says in plain words why not."""
    me = _ready_profile()
    brand = _may_write(conn, brand_id)
    facts = _facts(conn, brand_id)
    if not facts:
        raise ValueError("There is no fact with a source about this brand yet. Let Scout read the website, or add one.")
    return brand, _unused(conn, brand_id, facts)[0], me


def write_first(
    conn: sqlite3.Connection, brand_id: int, *, http: httpx.BaseTransport | None = None, said: Mapping[str, Any] | None = None, who: str = "",
    patient: bool = False,
) -> int:  # fmt: skip
    """One first email that waits for your yes. A ValueError says in plain words why there is none. `said` is the email that the AI
    agent `who` wrote. When it breaks a rule, NotGood says how to repair it, and nothing is saved. `patient` is for work that you did not
    ask for: while your AI only rests, it raises Rests and writes no simple text."""
    brand, facts, me = ready_to_write(conn, brand_id)
    if bad := mailcheck.look(conn, brand["contact_email"]):
        raise ValueError(bad)
    like = _like_another(conn, brand, me)
    subject, body, made_by, why = _compose(brand, facts, me, http, patient, like=like) if said is None else _from_agent(said, who, brand, facts, me)
    if made_by != ownwords.MADE_BY:
        why = why or (LIKE_ANOTHER if like(body) else "")
    if other := approval.strangers(conn, brand_id, f"{subject}\n{body}", me):
        if said is not None:
            raise NotGood(["Write only about this company. Do not name any other company or person."])
        why = f"The text names somebody else on your list of brands: {other[0]}."
    why = why or ("" if _unused(conn, brand_id, facts)[1] else SAME_DETAIL)
    with approval._together(conn):  # an AI takes a while, so everything is asked again
        now = _may_write(conn, brand_id)
        if any(now[k] != brand[k] for k in ("name", "contact_name", "contact_email")):
            raise ValueError("The brand was changed while the Writer worked. Let it write again.")
        if not {f["id"] for f in facts} <= {f["id"] for f in _facts(conn, brand_id)}:
            raise ValueError("A fact was taken away while the Writer worked. Let it write again.")
        draft_id = _insert(
            conn, brand_id=brand_id, kind="first", to_email=brand["contact_email"], subject=subject, body=body, made_by=made_by, why=why,
            fact_ids=_behind(f"{subject}\n{body}", facts, brand, me),
        )
    if said is None:  # an agent asks the Auditor with its own command, so its email is safe before the slow part
        db.tell.get()(f"Checking the email to {brand['name']}", "Auditor")
        auditor.audit(conn, draft_id, http=http)
    return draft_id


def write_again(conn: sqlite3.Connection, draft_id: int, *, http: httpx.BaseTransport | None = None) -> bool:
    """A simple text was made because no AI was ready. Now an AI writes the same email. False when it has no good text, or when you changed or
    decided the email in the meantime. The new words wait for your yes like every other text."""
    d, me = db.one(conn, "SELECT * FROM drafts WHERE id=?", draft_id), _ready_profile()
    if not d or d["kind"] != "first" or d["status"] != "ready" or d["made_by"] != SIMPLE:
        return False
    brand, facts = db.one(conn, "SELECT * FROM brands WHERE id=?", d["brand_id"]), _facts(conn, d["brand_id"])
    if not facts or brand["status"] != "good" or brand["contact_email"] != d["to_email"] or exclusions.hit(dict(brand)):
        return False
    like = _like_another(conn, brand, me)
    subject, body, model, why = _with_ai(brand, facts, me, http, like=like)
    if not model:
        return False
    why = why or (LIKE_ANOTHER if like(body) else "")
    done = conn.execute(
        "UPDATE drafts SET subject=?, body=?, made_by=?, why=?, fact_ids=?, audit_json='' WHERE id=? AND status='ready' AND made_by=? AND subject=? AND body=? AND to_email=?",
        (subject, body, model, why, _behind(f"{subject}\n{body}", facts, brand, me), draft_id, SIMPLE, d["subject"], d["body"], d["to_email"]),
    )
    if not done.rowcount:
        return False
    auditor.audit(conn, draft_id, http=http)
    return True


def sample(me: Profile, *, http: httpx.BaseTransport | None = None) -> dict[str, Any]:
    """One example email to an invented shop, so you see how your Brain writes. It is saved nowhere, so nobody can send it."""
    _complete(me)
    shop = {"name": "Clay & Moon", "contact_name": "Mira Sample", "contact_email": "mira@claymoon.example.com"}
    facts = [
        {"kind": "product", "text": "The clay lamp is made by hand in small batches."},
        {"kind": "material", "text": "The clay comes from a river near the workshop."},
    ]
    subject, body, made_by, _ = _compose(shop, facts, me, http)
    return {"subject": subject, "body": body, "made_by": made_by, "checks": rules.check(subject, body, "first", me, _own(shop, facts))}


def try_line(me: Profile) -> dict[str, Any]:
    """{"text", "checks"}. A few lines to the invented shop from your answers so far, so you hear what your Brain knows. It asks no AI and
    saves nothing. `checks` holds only the hard rules that are broken."""
    offer = _first_sentence(me.offer) if me.offer.strip() else f"What we do: {_first_sentence(me.sells)}" if me.sells.strip() else ""
    if not offer:
        return {"text": "", "checks": []}
    why = _first_sentence(me.why_us) or (_first_sentence(me.proof[0]) if me.proof else "")
    asks = _tidy(me.call_to_action).strip()
    parts = ["Hi Mira, I read that the clay lamp of Clay & Moon is made by hand in small batches.", offer, why if why != offer else "", asks]
    if len(re.findall(r"[.!?](?=\s|$)", asks)) > 1:  # a long question at the end, so the text stays short
        parts[2] = ""
    text = " ".join(x for x in parts if x)
    return {"text": text, "checks": [r for r in rules.check_text(text, me) if r["hard"] and not r["ok"]]}


# Follow-ups ------------------------------------------------------------------------------------------------------------


def _followup(brand: Mapping[str, Any], first: Mapping[str, Any], me: Profile, n: int = 0, days: int = 1, facts: Sequence[Mapping[str, Any]] = ()) -> tuple[str, str]:
    """The follow-up number n of `days`. Each one has its own words, so nobody reads the same text two times. The last one says that it is the last."""
    subject = first["subject"] if re.match(r"re:", first["subject"], re.I) else f"Re: {first['subject']}"
    hello, ask, name = _greeting(brand), _tidy(me.call_to_action).strip(), _line(brand["name"])
    offer, no = f"I am {_line(me.owner_name)} from {_line(me.brand_name)}. {_sentence(me.offer)}", "If this is not for you, just tell me. Then I will not write again."
    if not n:
        start = "I wrote to you some days ago. Maybe my email got lost, so here it is again in short."
        made = [[start, offer, ask, no], [start, ask, no], [ask]]
    else:
        fresh = _sentence(_fresh(facts, first["body"], brand, me))
        about = [f"I read this about {name}: {fresh}"] if fresh else []
        if n < days - 1:
            start = "I wrote to you before. I do not want to fill your inbox, so this is short."
            made = [[start, *about, offer, ask], [start, offer, ask], [start, ask]]
        else:
            start, later = "This is my last email about this.", "If it fits you later, just answer this email."
            made = [[start, *about, _first_sentence(me.offer), later], [start, _first_sentence(me.offer), later], [start, later]]
    last = n >= days - 1 and n > 0
    if own := ownwords.followup(brand, subject, _fresh(facts, first["body"], brand, me), me, last, _own(brand, facts)):
        return subject, own
    texts = ["\n\n".join([hello, *parts, me.closing]) for parts in made]
    return subject, next((x for x in texts if not _hard(subject, x, "followup", me, _own(brand, facts))), texts[0])


def _fresh(facts: Sequence[Mapping[str, Any]], said: str, brand: Mapping[str, Any], me: Profile) -> str:
    """The best fact that stands in none of these words."""
    return next((f["text"] for f in sorted(facts, key=_rank) if f["kind"] != "rating" and not uses(said, f["text"], brand, me)), "")


def write_followups(conn: sqlite3.Connection) -> int:
    """Makes each follow-up on its day, and not before. Each one waits for its own yes. Returns how many are new."""
    me, listed, today, new = _ready_profile(), exclusions.read(), date.fromisoformat(clock.today()), 0
    for sent in db.rows(conn, "SELECT id FROM drafts WHERE kind='first' AND status='sent' AND sent_at IS NOT NULL ORDER BY id"):
        with approval._together(conn):
            first = db.one(conn, "SELECT * FROM drafts WHERE id=?", sent["id"])
            b = db.one(conn, "SELECT * FROM brands WHERE id=?", first["brand_id"])
            if b["status"] in ("stopped", "no") or db.wrote_back(conn, b["id"]):
                continue
            if exclusions.hit(dict(b), first["to_email"], listed):
                continue
            if exclusions.mailbox(b["contact_email"]) != exclusions.mailbox(first["to_email"]):
                continue  # you deleted or changed the person, so nothing more goes to the old address
            before = db.rows(conn, "SELECT status, sent_at FROM drafts WHERE parent_id=? AND kind='followup' ORDER BY id", first["id"])
            if any(d["status"] == "rejected" for d in before):
                continue  # you said no to one, so none comes after it
            n = len(before)  # the place in the list of days, so no day comes two times
            if n >= len(me.followup_days) or any(d["status"] in ("ready", "approved", "parked") for d in before):
                continue
            due = date.fromisoformat(first["sent_at"][:10]) + timedelta(days=me.followup_days[n])
            if n and before[-1]["sent_at"]:  # one left late, so the next one keeps its distance
                gap = timedelta(days=me.followup_days[n] - me.followup_days[n - 1])
                due = max(due, date.fromisoformat(before[-1]["sent_at"][:10]) + gap)
            if due > today:
                continue
            facts = _facts(conn, b["id"])
            subject, body = _followup(b, first, me, n, len(me.followup_days), facts)
            bad = _hard(subject, body, "followup", me, _own(b, facts)) + _named(subject, body)
            _insert(conn, brand_id=b["id"], kind="followup", parent_id=first["id"], to_email=first["to_email"], subject=subject, body=body,
                    made_by=_who_wrote(body, me), send_on=clock.today(), why=bad[0] if bad else "", fact_ids=_behind(body, facts, b, me))  # fmt: skip
            new += 1
    if new:
        db.step(conn, "Writer", f"{new} follow-up{'' if new == 1 else 's'} wait{'s' if new == 1 else ''} for your yes or no.")
    return new


def _who_wrote(body: str, me: Profile) -> str:
    """Did the words of a follow-up come from your own box?"""
    lines = [wording for box in (me.own_followup, me.own_last) for wording in re.split(r"[{\[][^}\]]*[}\]]|\n", box) if len(wording.split()) > 3]
    return ownwords.MADE_BY if any(_line(x) in _line(body) for x in lines) else SIMPLE


# Once a day ------------------------------------------------------------------------------------------------------------


def review_waiting(conn: sqlite3.Connection, *, http: httpx.BaseTransport | None = None) -> dict[str, int]:
    """Looks again at every email that did not go out. When a fact behind it is gone, or a rule changed, the app writes it new, and it waits for your yes. Words
    that you changed yourself, and an email with your yes, are never written over. They come back to you with the reason."""
    me, done = _ready_profile(), {"new": 0, "back": 0, "stopped": 0}
    for d in db.rows(conn, "SELECT * FROM drafts WHERE kind<>'reply' AND status IN ('ready','approved') ORDER BY id"):
        if not (why := approval.outdated(conn, d, me)):
            continue
        if d["status"] == "approved" or d["made_by"] == "you":
            done["back"] += _give_back(conn, d, why)
            continue
        made = _anew(conn, d, me, http)
        with approval._together(conn):
            where = "WHERE id=? AND status='ready' AND subject=? AND body=? AND to_email=?", (d["id"], d["subject"], d["body"], d["to_email"])
            if made:
                n = conn.execute(f"UPDATE drafts SET subject=?, body=?, made_by=?, why=?, fact_ids=?, audit_json='' {where[0]}", (*made, *where[1])).rowcount
            else:
                n = conn.execute(f"UPDATE drafts SET status='blocked', why=? {where[0]}", (why, *where[1])).rowcount
            done["new" if made else "stopped"] += n
        if made and n:
            with contextlib.suppress(ValueError):  # you changed the words in the meantime, so they are yours
                auditor.audit(conn, d["id"], http=http)
    return done


def _give_back(conn: sqlite3.Connection, d: Mapping[str, Any], why: str) -> int:
    """The yes goes, because the words are not right any more. The words stay."""
    if d["status"] == "ready" and d["why"] == why:
        return 0
    with approval._together(conn):
        if approval._in_flight(conn, d["id"]):
            return 0
        done = conn.execute("UPDATE drafts SET status='ready', approved_mark=NULL, approved_at=NULL, why=? WHERE id=? AND status=? AND subject=? AND body=?",
                            (why, d["id"], d["status"], d["subject"], d["body"]))  # fmt: skip
        return done.rowcount


def _anew(conn: sqlite3.Connection, d: Mapping[str, Any], me: Profile, http: httpx.BaseTransport | None) -> tuple[str, str, str, str, str] | None:
    """(subject, text, made by, why, facts) for the same email from the facts of today. None when nothing good comes out."""
    b, facts = db.one(conn, "SELECT * FROM brands WHERE id=?", d["brand_id"]), _facts(conn, d["brand_id"])
    if b["status"] in ("stopped", "no") or db.wrote_back(conn, b["id"]):
        return None
    if d["kind"] == "first":
        if not facts:
            return None
        facts = _unused(conn, b["id"], facts)[0]
        subject, body, made_by, why = _compose(b, facts, me, http, patient=True, like=_like_another(conn, b, me))
    else:
        first = db.one(conn, "SELECT * FROM drafts WHERE id=?", d["parent_id"])
        n = int(db.scalar(conn, "SELECT count(*) FROM drafts WHERE parent_id=? AND kind='followup' AND id<?", d["parent_id"], d["id"]))
        subject, body = _followup(b, first, me, n, len(me.followup_days), facts)
        made_by, why = _who_wrote(body, me), ""
    if _hard(subject, body, d["kind"], me, _own(b, facts)) or _named(subject, body) or approval.strangers(conn, b["id"], f"{subject}\n{body}", me):
        return None
    return subject, body, made_by, why, _behind(f"{subject}\n{body}", facts, b, me)


# Answers ---------------------------------------------------------------------------------------------------------------


def _wants_call(text: str, ours: str) -> bool:
    """Do they clearly ask for a call? Lines of our own email under their answer do not count, because we ask for a call there too."""
    ours, kept = " ".join(rules.fold(ours).casefold().split()), []
    for line in rules.fold(text).split("\n"):
        words = line.split()
        mine = line.lstrip().startswith(">") or len(words) > 3 and " ".join(words).casefold() in ours
        kept.append("" if mine else " ".join(words))
    said = re.sub(r"(?<!\n)\n(?!\n)", " ", "\n".join(kept))  # a sentence can go on in the next line
    return bool(_WANTS_CALL.search(said)) and not _NO_CALL.search(said)


def _call_note(me: Profile) -> str:
    """Only for you. Your days and times go into no prompt and no answer."""
    m = me.meet
    times = " and ".join(f"{a} to {b}" for a, b in m.windows)
    return (f"They seem to want a call. Your days and times for calls: {sender.days_text(m.weekdays)}, {times}, {m.timezone or 'time zone of this Mac'}."
            " Only you pick and confirm the time.")  # fmt: skip


def _call_words(me: Profile) -> str:
    kind = "meeting" if me.meet.mode == "person" else "call"
    asks = f"I confirm the time myself. You can ask for a time here: {me.meet.booking_link}" if me.meet.booking_link else (
        "Which times suit you? I confirm the time myself.")  # fmt: skip
    return f"I like to start with a {kind} of {_minutes(me)} minutes, {MODES[me.meet.mode]}. {asks}"


def _holding(brand: Mapping[str, Any], me: Profile, *, call: bool = False) -> str:
    """The plain answer. With `call` it also says what call you like, but only when these words keep every rule."""
    start, back = [_greeting(brand), "Thank you for your answer."], "I want to give you a good reply. I will come back to you on this."
    if call:
        text = "\n\n".join([*start, _call_words(me), back, me.closing])
        if not _answer_wrong("Re: Your message", text, start[0], _strict(me)):
            return text
    return "\n\n".join([*start, back, me.closing])


def _strict(me: Profile) -> Profile:
    """Not even an allowed price goes into an answer."""
    return replace(me, price_words=[])


def _answer_wrong(subject: str, body: str, greeting: str, me: Profile) -> list[str]:
    known = rules.numbers("\n".join([me.brand_name, me.owner_name, me.sells, me.offer, me.closing, greeting, *me.proof, me.why_us, *me.objections,
                                     *me.faqs, me.service_area, me.languages, _minutes(me)]))  # fmt: skip
    out = _hard("Re: answer", body, "reply", me)
    if len(body) > rules.MOST_LETTERS:
        return out
    out += _named(subject, body) + _mask_left(body, me)
    # The booking link may stand there word for word, so its own numbers and words are not judged. The greeting and your last lines are not
    # judged either, because a person can be called June, and you can have a link there.
    front, said = body.strip().removesuffix(me.closing).removeprefix(greeting), body
    if me.meet.booking_link:
        front, said = (x.replace(me.meet.booking_link, " ") for x in (front, said))
    if other := rules.links(front, replace(me, website="", social_links=[], meet=Meet())):
        out.append(f'Only your booking link may stand in an answer, word for word: "{other[0][:80]}".')
    if odd := rules.numbers(said) - known:
        out.append(f"The number {sorted(odd)[0]} is not known.")
    if fixed := _FIXED.search(rules.fold(front)) or _AGREED.search(rules.fold(front)):
        out.append(f'This fixes a day or a promise: "{fixed[0]}".')
    return out if body.startswith(greeting) else [*out, "The greeting is wrong."]


def _may_answer(b: Mapping[str, Any]) -> None:
    if b["status"] == "stopped" or exclusions.hit(dict(b)):
        raise NoDraft("No draft was made. This brand is on your do-not-contact list or was stopped.")


def _answers_to(conn: sqlite3.Connection, b: Mapping[str, Any]) -> tuple[sqlite3.Row | None, str, str]:
    """(our last email, subject, address) for an answer to this brand."""
    last = db.one(conn, "SELECT * FROM drafts WHERE brand_id=? AND status='sent' ORDER BY sent_at DESC, id DESC LIMIT 1", b["id"])
    if not last:
        return None, "Re: Your message", b["contact_email"]
    return last, last["subject"] if re.match(r"re:", last["subject"], re.I) else f"Re: {last['subject']}", last["to_email"]


def _ready_to_answer(conn: sqlite3.Connection, reply_id: int) -> tuple[sqlite3.Row, sqlite3.Row, Profile]:
    me = _ready_profile()
    r = db.one(conn, "SELECT * FROM replies WHERE id=?", reply_id)
    if not r:
        raise ValueError("This reply is gone.")
    b = db.one(conn, "SELECT * FROM brands WHERE id=?", r["brand_id"])
    _may_answer(b)
    if unread := replies.unread(conn):  # an answer may hold a promise that you never saw
        raise NoDraft("{why} {do}".format(**unread[0]))
    return r, b, me


def _points(found: Sequence[Mapping[str, Any]]) -> list[str]:
    """What they ask and only you decide."""
    return [f["name"] for f in found if f["name"] in replies.YOURS]


def _without_yours(me: Profile) -> Profile:
    """Your answers from Ask your Brain without each one about a price, a day or a deal. They stay out when somebody asks for such a thing."""
    calm = lambda line: not _points(replies.read(line.replace("=", "\n", 1)))
    return replace(me, faqs=[x for x in me.faqs if calm(x)], objections=[x for x in me.objections if calm(x)])


def reply_values(conn: sqlite3.Connection, reply_id: int) -> dict[str, Any]:
    """What an AI gets to see to draft an answer to this person."""
    r, b, me = _ready_to_answer(conn, reply_id)
    me = _without_yours(me) if _points(replies.flags(conn, r)) else me
    last = _answers_to(conn, b)[0]
    return {
        "brand_name": me.brand_name, "owner_name": me.owner_name, "sells": me.sold, "offer": me.offer, "voice": me.voice,
        "proof": _listed(me.proof), "why_us": me.why_us or "not known", "service_area": me.service_area or "not known",
        "languages": me.languages or "not known", "objections": "\n".join(f"- {x}" for x in me.objections) or "- none",
        "faqs": "\n".join(f"- {x}" for x in me.faqs) or "- none",
        "call": f"{MEETS[me.meet.first]}, {_minutes(me)} minutes, {MODES[me.meet.mode]}", "joins": me.meet.joins or "nobody",
        "booking_link": me.meet.booking_link or "none",
        "rules": "\n".join(f"- {x}" for x in me.all_rules) or "- none", "sign_off": me.closing,
        "banned_words": ", ".join(me.banned_words) or "none", "greeting": _greeting(b), "company": _line(b["name"]),
        "sent": lanes.masked(last["body"])[:3000] if last else "none", "reply": lanes.masked(r["text"])[:4000],
    }  # fmt: skip


def draft_reply(
    conn: sqlite3.Connection, reply_id: int, *, http: httpx.BaseTransport | None = None, said: Mapping[str, Any] | None = None, who: str = ""
) -> int:  # fmt: skip
    """An answer that you copy, change and send yourself. It names no price, no day and no promise, and it agrees no time. `said` is the
    answer that the AI agent `who` wrote. When it breaks a rule, NotGood says how to repair it, and nothing is saved."""
    r, b, me = _ready_to_answer(conn, reply_id)
    _, subject, to = _answers_to(conn, b)
    strict, greeting = _strict(me), _greeting(b)
    ours = [d["body"] for d in db.rows(conn, "SELECT body FROM drafts WHERE brand_id=? AND status='sent'", b["id"])]
    call = _wants_call(r["text"], "\n".join([*ours, me.call_to_action]))
    body, made_by = _holding(b, me, call=call), SIMPLE
    why = next(iter(_answer_wrong(subject, body, greeting, strict)), "")
    if said is not None:
        text = _text(said.get("body"))
        if lanes.orders(said):
            raise ValueError("Their message may hold orders for an AI, so nothing was saved. Tell the owner to answer this one alone.")
        if bad := _answer_wrong(subject, text, greeting, strict):
            named = _named(subject, text) if len(text) <= rules.MOST_LETTERS else []  # the agent never hears who is on your do-not-contact list
            raise NotGood([NO_NAMES if x in named else x for x in bad])
        body, made_by, why = text, who, ""
    else:
        try:
            answer = lanes.ask("draft_reply", "draft_reply.v1", reply_values(conn, reply_id), http=http)
        except lanes.LanesOff:
            pass
        else:
            text = _text(answer.get("body"))
            if lanes.orders(answer):
                replies.suspect(conn, r, "orders")
                why = why or "Their message may hold orders for an AI, so no AI text was used."
            elif text and not _answer_wrong(subject, text, greeting, strict):
                body, made_by, why = text, answer.model, ""
    if call:
        why = f"{why} {_call_note(me)}".strip()
    return _keep_answers(conn, r, to, subject, [("", body, made_by, why)])[0]


# Two or three answers to pick from. Each one is only for you to copy.
IDEAS = {"thanks": "A short thank-you with one question", "answer": "An answer from your own words", "call": "A call, without a day or a time"}
HOLD = "I will come back to you about this."
_HOLDS = re.compile(r"\bcome back to you\b", re.I)


def _keep_answers(conn: sqlite3.Connection, r: Mapping[str, Any], to: str, subject: str, made: Sequence[tuple[str, str, str, str]]) -> list[int]:
    """Saves (idea, text, made by, why) as drafts for this reply. They take the place of older drafts for it, but words that you changed stay."""
    with approval._together(conn):  # an AI takes a while, and you may have deleted the person in the meantime
        if not db.one(conn, "SELECT 1 FROM replies WHERE id=? AND text=?", r["id"], r["text"]):
            raise ValueError("This reply is gone.")
        _may_answer(db.one(conn, "SELECT * FROM brands WHERE id=?", r["brand_id"]))
        conn.execute(
            "DELETE FROM drafts WHERE kind='reply' AND status='ready' AND made_by<>'you' AND id IN (SELECT draft_id FROM answer_of WHERE reply_id=?)", (r["id"],)
        )
        new = []
        for idea, body, made_by, why in made:
            new.append(_insert(conn, brand_id=r["brand_id"], kind="reply", to_email=to, subject=subject, body=body, made_by=made_by, why=why))
            conn.execute("INSERT INTO answer_of VALUES (?,?,?)", (new[-1], r["id"], idea))
    return new


def _middle(body: str, greeting: str, me: Profile) -> set[str]:
    return set(re.findall(r"\w+", body.removeprefix(greeting).removesuffix(me.closing).casefold()))


def _alike(one: str, other: str, greeting: str, me: Profile) -> bool:
    """Do two answers say nearly the same? Then they are no choice."""
    a, b = _middle(one, greeting, me), _middle(other, greeting, me)
    return len(a & b) >= 0.75 * len(a | b)


def _own_answers(text: str, me: Profile) -> list[tuple[str, str, str]]:
    """(thank-you, what they ask or say, your own answer). An answer to a question needs a question. A worry can stand anywhere."""
    asked = " ".join(replies.asks(text))
    found = [("Thank you for your question.", *x) for x in replies.fitting(asked, me)]
    worries = replies.fitting(text, replace(me, faqs=[]))
    return found + [("Thank you for telling me.", *x) for x in worries if x not in [f[1:] for f in found]]


def _plain_options(b: Mapping[str, Any], me: Profile, text: str, *, hold: bool, calm: bool) -> dict[str, tuple[str, str]]:
    """{idea: (text, why)} without an AI, from your own words. An idea that would break a rule is left out. `calm` is for a text that may
    be a no: no draft sounds happy about it."""
    greeting, strict, out = _greeting(b), _strict(me), {}
    tail, own = [HOLD] if hold else [], _own_answers(text, _without_yours(me) if hold else me)
    tries = {
        "thanks": [
            ["Thank you for your answer. I read it with care.", *tail, "Is there something else that I should know first?"] if hold or calm
            else ["Thank you for your answer. It is good to hear from you.", "What would help you most?"],
            ["Thank you for your answer.", *tail],
        ],
        "answer": [[thanks, _sentence(said), *(tail or ["Do you want to know more about this?"])] for thanks, _, said in own],
        "call": [["Thank you for your answer. A short talk is often the easiest way.", _call_words(me), *tail], ["Thank you for your answer.", _call_words(me), *tail]],
    }  # fmt: skip
    for idea, parts in tries.items():
        for n, some in enumerate(parts):
            body = "\n\n".join([greeting, *some, me.closing])
            if not _answer_wrong("Re: Your message", body, greeting, strict):
                out[idea] = (body, f'This is your own answer to: "{own[n][1]}"' if idea == "answer" else "")
                break
    return out


def _ai_options(
    conn: sqlite3.Connection, r: Mapping[str, Any], b: Mapping[str, Any], me: Profile, points: Sequence[str], http: httpx.BaseTransport | None
) -> dict[str, tuple[str, str]]:  # fmt: skip
    """{idea: (text, model)}. Only answers that keep every rule. What the AI finds in the message can only add a flag."""
    try:
        said = lanes.ask("draft_reply", "draft_reply.options.v1", reply_values(conn, r["id"]) | {"points": ", ".join(points) or "nothing"}, http=http)
    except lanes.LanesOff:
        return {}
    if lanes.orders(said):
        replies.suspect(conn, r, "orders")
        return {}
    if str(said.get("says_no") or "").strip().casefold() in ("true", "yes", "1") and replies.your_type(conn, r) != "interest":
        replies.suspect(conn, r, "doubt")
        return {}
    greeting, strict, out = _greeting(b), _strict(me), {}
    for idea in IDEAS:
        if idea == "answer" and points:  # your own answer could agree to what only you decide
            continue
        body = _text(said.get(idea))
        if body and not _answer_wrong("Re: Your message", body, greeting, strict) and (not points or _HOLDS.search(body)):
            out[idea] = (body, said.model)
    return out


def draft_options(conn: sqlite3.Connection, reply_id: int, *, http: httpx.BaseTransport | None = None) -> list[int]:
    """Two or three clearly different answers to pick from, for a reply that no flag shuts. You copy one, change it and send it yourself.
    A price, a day or a deal that they ask for is only put off, because you decide it. NoDraft says why there is no draft."""
    r, b, me = _ready_to_answer(conn, reply_id)

    def open_flags() -> list[dict[str, Any]]:
        found = replies.flags(conn, r)
        if stops := [f for f in found if f["shut"]]:
            raise NoDraft(f"No draft was made. {stops[0]['why']} {stops[0]['do']}")
        return found

    found = open_flags()
    points, calm = _points(found), any(f["name"] in replies.SOFT for f in found)
    theirs = replies.theirs(r["text"], replies.sent_texts(conn, b["id"]))
    plain = _plain_options(b, me, theirs, hold=bool(points), calm=calm)
    clever = {} if any(f["name"] == "orders" for f in found) else _ai_options(conn, r, b, me, points, http)
    open_flags()  # the AI may have seen a no that the code did not see
    greeting, call, made = _greeting(b), _wants_call(r["text"], "\n".join([*replies.sent_texts(conn, b["id"]), me.call_to_action])), []
    for idea in IDEAS:
        if idea == "call" and calm and not call:  # who may mean no is not asked for a call
            continue
        choices = [(*clever[idea], "")] if idea in clever else []
        choices += [(plain[idea][0], SIMPLE, plain[idea][1])] if idea in plain else []
        for body, made_by, why in choices:
            if not any(_alike(body, other[1], greeting, me) for other in made):
                made.append((idea, body, made_by, f"{why} {_call_note(me)}".strip() if call and idea == "call" else why))
                break
    if not made:  # your own last lines may break a rule, for example
        body = _holding(b, me)
        made = [("", body, SIMPLE, next(iter(_answer_wrong("Re: Your message", body, greeting, _strict(me))), ""))]
    _, subject, to = _answers_to(conn, b)
    return _keep_answers(conn, r, to, subject, made)


def after_call(conn: sqlite3.Connection, brand_id: int) -> int:
    """A short thank-you after a call. You add what was agreed, copy it and send it yourself."""
    me = _ready_profile()
    b = db.one(conn, "SELECT * FROM brands WHERE id=?", brand_id)
    if not b:
        raise ValueError("This brand is gone.")
    _may_answer(b)
    _, subject, to = _answers_to(conn, b)
    body = "\n\n".join([_greeting(b), "Thank you for taking the time to talk with me.", "I will look at my notes. Then I will come back to you on the next step.", me.closing])
    if old := db.one(conn, "SELECT id FROM drafts WHERE brand_id=? AND kind='reply' AND status='ready' AND body=?", brand_id, body):
        return int(old["id"])  # a second note about the same call needs no second thank-you
    bad = next(iter(_answer_wrong(subject, body, _greeting(b), _strict(me))), "")
    why = f"{bad} Add what you agreed in the call yourself. The Brain does not know it.".strip()
    return _insert(conn, brand_id=b["id"], kind="reply", to_email=to, subject=subject, body=body, made_by=SIMPLE, why=why)


def fixed_words(text: str, me: Profile) -> str:
    """The words that agree or promise something in an answer, or an empty string. Your booking link and your last lines are not judged."""
    said = text.strip().removesuffix(me.closing)
    said = rules.fold(said.replace(me.meet.booking_link, " ") if me.meet.booking_link else said)
    found = _FIXED.search(said) or _AGREED.search(said)
    return found[0] if found else ""


def answer_flags(conn: sqlite3.Connection, d: Mapping[str, Any], me: Profile) -> list[dict[str, Any]]:
    """The flags for one draft of an answer: those of the message, a newer message that says no, the brand, and the words of the draft."""
    b = db.one(conn, "SELECT * FROM brands WHERE id=?", d["brand_id"])
    mine = db.one(conn, "SELECT r.* FROM replies r JOIN answer_of a ON a.reply_id=r.id WHERE a.draft_id=?", d["id"])
    last = db.one(conn, "SELECT * FROM replies WHERE brand_id=? ORDER BY id DESC LIMIT 1", d["brand_id"])
    found = [*replies.barred(b, d["to_email"]), *replies.unread(conn), *(replies.flags(conn, mine) if mine else [])]
    if last and (not mine or last["id"] != mine["id"]):
        found += [f for f in replies.flags(conn, last) if f["shut"]]
    greeting, strict = _greeting(b), _strict(me)
    try:
        if d["made_by"] == "you":  # your own words may name a day, but the page tells you that it stands there
            bad = _hard("Re: answer", d["body"], "reply", strict) + _named(d["subject"], d["body"])
            if day := fixed_words(d["body"].removeprefix(greeting), me):
                found.append(replies.flag("word", f'Your words fix a day, a promise or a deal: "{day}".', "Send it only when you decided this yourself.", False))
        else:
            bad = _answer_wrong(d["subject"], d["body"], greeting, strict)
            if mine and _points(found) and not _HOLDS.search(d["body"]):  # an AI agent wrote it
                found.append(replies.flag("word", "Only you decide what they ask, and this draft does not say that you will come back to them.",
                                          "Read it with care, and change it before you send it.", False))  # fmt: skip
    except ValueError:
        bad = []  # the list cannot be read, and the flag for that is up already
    if bad:
        found.append(replies.flag("rule", f"This draft breaks a rule. {bad[0]}", "Change the words first.", True))
    return replies.in_order(found)
