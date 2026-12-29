"""The questions about your company on the page Ask your Brain: one simple question after the other, how far you are, and what the Brain
knows from it. Every answer is saved through onboard, so the same checks count as on the other pages."""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from typing import Any

from . import db, exclusions, onboard, profile, replies, rules
from .onboard import Box
from .profile import Profile

GROUPS = ("Your company", "Your offer", "How you sound", "Good answers", "Calls and limits")
NO_ANSWER = "Nothing was saved. You can answer this later."
GONE = "The answer is gone. The Brain does not use it any more."
_OWN = ("brand_name", "owner_name", "offer")  # our example words never count as an answer here
_CALL = ("minutes", "booking_link")  # these boxes stand in me.meet, so Meet options shows the same values
_NAMES = ("never_brands", "never_people")  # these go to the do-not-contact list and not into the settings
_EXAMPLES: dict[str, Any] = profile.EXAMPLE | {
    "minutes": "15 minutes", "booking_link": "https://example.com/book-a-call",
    "never_brands": ["Paper Moon Candles", "shop.example.com"], "never_people": ["Kim Sample", "kim@example.com"],
}  # fmt: skip


@dataclass(frozen=True)
class Question:
    name: str
    group: str
    short: str  # its name in lists
    ask: str
    say: str
    why: str  # why it matters, shown while there is no answer
    used_by: tuple[str, ...]
    after: str  # what the Brain learned, right after saving
    boxes: tuple[Box, ...]

    @property
    def needed(self) -> bool:
        """The Brain cannot write without it."""
        return any(b.name in profile.NEEDED for b in self.boxes)

    @property
    def fields(self) -> tuple[str, ...]:
        """The settings of this question."""
        return tuple(b.name for b in self.boxes if b.name not in _CALL + _NAMES)

    @property
    def example(self) -> str:
        """An answer of an invented company, with the name of each box when there is more than one."""
        shown = [(b.label, x if isinstance(x := _EXAMPLES[b.name], str) else "\n".join(x)) for b in self.boxes]
        return shown[0][1] if len(shown) == 1 else "\n\n".join(f"{label}:\n{text}" for label, text in shown)


QUESTIONS = (
    Question("company", GROUPS[0], "Company name", "What is your company called?",
             "Write the name as your customers know it.",
             "Each email says which company it comes from.", ("Writer", "Auditor"), "Good. This is now the Brain of {brand}.",
             (Box("brand_name", "Company name", must="Write the name of your company first."),)),
    Question("sells", GROUPS[0], "What you sell", "What does your company sell?",
             "Say it like you would tell a friend. One or two short sentences are enough.",
             "The Brain needs it to see who can use your work.", ("Scout", "Writer", "Auditor", "Meet"), "Got it. The Brain knows what you sell.",
             (Box("sells", "We sell", rows=3),)),
    Question("area", GROUPS[0], "Where you work", "Where do you work?",
             "Name the cities or countries, or say that you work everywhere.",
             "It helps you to skip companies that are too far away.", ("Scout", "Writer", "Auditor", "Meet"), "Good. The Brain knows where you work.",
             (Box("service_area", "We work in", rows=2, chips=("Everywhere, we work online.", "Only in our own city.")),)),
    Question("languages", GROUPS[0], "Languages", "Which languages does your team speak?",
             "This is about you and your team. The app itself writes emails in English only.",
             "It helps to find companies that you can talk to.", ("Scout", "Writer", "Auditor", "Meet"), "Good. The Brain knows your languages.",
             (Box("languages", "We speak", chips=("English.", "English and Spanish.", "English and German.")),)),
    Question("links", GROUPS[0], "Your links", "Where can people find you online?",
             "Add your website and your social pages. Only your own links may stand in an email.",
             "The check stops every link that is not yours, so it must know your own ones.", ("Auditor",),
             "Saved. These links count as your own.",
             (Box("website", "Website"), Box("social_links", "Social pages", "one link on each line", rows=3))),
    Question("offer", GROUPS[1], "Your offer", "What do you offer in a first email?",
             "One small and clear thing works best. Leave prices and gifts out. The word free counts as a price too, like in a free audit "
             "or a free call.",
             "Each first email is built around your offer.", ("Writer", "Auditor", "Meet"), "That is your offer. Each first email is built around it.",
             (Box("offer", "Our offer", rows=3, must="Write what you offer."),)),
    Question("buyers", GROUPS[1], "Best customers", "Who is your best customer?",
             "What kind of company is it? How big? What does it need?",
             "Scout uses it to say if a company fits you.", ("Scout", "Writer"), "Good. The Brain knows who you look for.",
             (Box("target_client", "Our best customer", rows=3, must="Write who your best customer is."),)),
    Question("skip", GROUPS[1], "Who to skip", "Which kinds of companies do not fit you?",
             "Here we mean kinds of companies. Names of people and brands come later.",
             "Without it, you find out by yourself which companies do not fit.", ("Scout", "Writer"), "Noted. The Brain knows who does not fit you.",
             (Box("skip_clients", "Not for us", rows=3, adds=True,
                  chips=("Big chains", "Companies with their own team for this", "Alcohol, tobacco and betting")),)),
    Question("problem", GROUPS[1], "The problem you solve", "What problem do you solve?",
             "What is hard for your customers before they find you? Use their words.",
             "An email about a real problem is easier to answer.", ("Scout", "Writer", "Auditor", "Meet"), "Good. The Brain knows what hurts your customers.",
             (Box("problem", "Their problem", rows=3),)),
    Question("why", GROUPS[1], "Why you", "Why should people pick you?",
             "What do you do in another way than others? Write only what is true.",
             "It gives people a reason to answer you and not somebody else.", ("Writer", "Auditor", "Meet"), "Good. The Brain knows why people should pick you.",
             (Box("why_us", "Why us", rows=3),)),
    Question("proof", GROUPS[1], "Proof", "What can you prove?",
             "Write true things about your work, one on each line. The agents are told to say only these things about your work. An AI can be "
             "wrong, so read each email.",
             "Without it, the Brain has no true facts about your past work.", ("Writer", "Auditor", "Meet"),
             "Saved. The Writer takes claims about your work from these lines. Still read each email.",
             (Box("proof", "True things about our work", "one on each line", rows=4),)),
    Question("price", GROUPS[1], "Prices", "What should the Brain know about your prices?",
             "The price range is only for you. You see it before a call. It never goes to an AI or into an email. The words in the second box "
             "never stand in an email: the check stops an email that has them. An AI may see these words, so write no sums there.",
             "You see your price range before a call, so you do not have to look for it.", ("Writer", "Auditor", "Meet"),
             "Saved. Your price range is only for you.",
             (Box("price_range", "Price range", "only for you", rows=3),
              Box("price_never", "Words about money that we never use", "one on each line", rows=3, adds=True,
                  chips=("day rate", "bulk deal", "special price")))),
    Question("voice", GROUPS[2], "Voice", "How should your emails sound?",
             "Pick one, or use your own words. Only an AI can write in a voice, so this works only with an AI.",
             "Without it, the Brain does not know how you talk.", ("Writer",), "I like it. With an AI, the Writer tries to sound like this.",
             (Box("voice", "Our voice", rows=2, must="Pick a voice, or write your own.",
                  chips=("Warm and plain, like a good neighbour.", "Short and direct. No small talk.", "Calm and sure. No hype.",
                         "Light and playful, but kind.")),)),
    Question("words", GROUPS[2], "Your words", "Which words do you like, and which ones never?",
             "With an AI, the Writer tries to use the words you like. The check stops each email with a word that you never want.",
             "One wrong word can make an email sound like an ad.", ("Writer", "Auditor"), "Saved. The Brain knows your words.",
             (Box("words_use", "Words we like", "one on each line", rows=3),
              Box("banned_words", "Words we never want", "one on each line", rows=3, adds=True,
                  chips=("viral", "game changer", "cutting edge", "synergy")))),
    Question("rules", GROUPS[2], "Rules", "Are there rules for every email?",
             "Write what the agents must always do or never do, one on each line. Your own rules work only with an AI, and an AI can "
             "miss one. So read each email yourself.",
             "Without it, only the fixed rules count. They are always on.", ("Writer", "Auditor"),
             "Your rules are saved. They work only with an AI, and you still read each email yourself.",
             (Box("rules", "Our rules", "one on each line", rows=4, adds=True,
                  chips=("Never say that we used the product.", "Do not speak about other companies.", "Ask for one thing only.")),)),
    Question("sign", GROUPS[2], "Your name and goodbye", "Who writes the emails, and how do they end?",
             "People like to get an email from a person. If you leave the last lines empty, your name stands there.",
             "Each email ends with your name.", ("Writer", "Auditor"), "Nice to meet you, {owner}.",
             (Box("owner_name", "Your name", must="Write your name first."),
              Box("sign_off", "The last lines of an email", "if you want more than your name", rows=3))),
    Question("competitors", GROUPS[3], "Competitors", "Who else does what you do?",
             "Write the names of other companies, one on each line. The check stops an email that names one of them.",
             "Scout can see that a company does the same work as you.", ("Scout", "Writer", "Auditor", "Meet"), "Saved. The Brain knows your competitors.",
             (Box("competitors", "Our competitors", "one on each line", rows=4),)),
    Question("objections", GROUPS[3], "When people say no", "What do people say when they are not sure?",
             "Write what they say, then = and what you answer. One on each line. Leave prices out.",
             "With it, a draft for a hard answer can use your own words.", ("Writer", "Meet"), "Saved. The Brain knows what you answer.",
             (Box("objections", "What they say = what we answer", "one on each line", rows=5),)),
    Question("faqs", GROUPS[3], "Common questions", "What do people often ask you?",
             "Write the question, then = and your answer. One on each line. Leave prices out.",
             "With it, a draft for an answer can use what you really say.", ("Writer", "Meet"), "Saved. The Brain knows these answers.",
             (Box("faqs", "Question = our answer", "one on each line", rows=5),)),
    Question("call", GROUPS[4], "The next step", "What do you ask for at the end of an email?",
             "One easy question works best. Most people ask for a short first call. The Brain never books a call for you.",
             "Each email ends with one easy question.", ("Writer", "Auditor", "Meet"), "Good. The Brain knows your next step.",
             (Box("call_to_action", "The question at the end", rows=2, must="Write the question at the end, or pick one below it.",
                  chips=("Can we do a short call this week?", "Shall I send you two ideas?", "Who is the right person for this?")),
              Box("minutes", "How long is the first call?"),
              Box("booking_link", "Booking link", "if you have one. It is the same link as in Meet options"))),
    Question("contact", GROUPS[4], "Do not contact", "Who should we never write to?",
             "The first box is for kinds of people. An AI may see it, so write no names there. The other two boxes are for names. Names go on "
             "your do-not-contact list and stay on this Mac.",
             "Clients, friends and people who said no should never get an email.", ("Scout", "Writer", "Auditor", "Sender"),
             "Saved. The Brain knows who to leave alone.",
             (Box("contact_rules", "Kinds of people", "one on each line. An AI may see this", rows=3, adds=True,
                  chips=("Never write to schools or hospitals.", "Never write to private people.")),
              Box("never_brands", "Names of brands", "one on each line. They stay on this Mac", rows=3),
              Box("never_people", "Names of people", "one on each line. They stay on this Mac", rows=3))),
    Question("approval", GROUPS[4], "Only you decide", "What do only you decide?",
             "Prices, meeting times and deals are always yours. Add more things that nobody may promise for you, one on each line.",
             "Without it, only the fixed list counts. It is always on.", ("Writer", "Auditor", "Meet"),
             "Saved. The agents are told never to promise these things. Still read each email.",
             (Box("approval_rules", "Only I decide this too", "one on each line", rows=4, adds=True,
                  chips=("Samples and test work", "Delivery dates", "Changes to a contract")),)),
)  # fmt: skip
NAMES = tuple(q.name for q in QUESTIONS)
BY_NAME = {q.name: q for q in QUESTIONS}


# What is there ---------------------------------------------------------------------------------------------------------


def _question(name: str) -> Question:
    if name not in BY_NAME:
        raise ValueError("There is no such question.")
    return BY_NAME[name]


def _text(value: str | list[str]) -> str:
    return "\n".join(value) if isinstance(value, list) else value.strip()


def _given(me: Profile, field: str) -> str:
    """Your own answer in one field, or nothing. Our example words are not yours."""
    text = _text(getattr(me, field))
    return "" if field in _OWN and text == profile.EXAMPLE[field] else text


def values(me: Profile, name: str) -> dict[str, str]:
    """What stands in each box now. The boxes for names are always for new names."""
    special = {"minutes": str(me.meet.minutes[me.meet.first]), "booking_link": me.meet.booking_link} | dict.fromkeys(_NAMES, "")
    return {b.name: special[b.name] if b.name in special else _text(getattr(me, b.name)) for b in _question(name).boxes}


def _answer(q: Question, me: Profile, never: int) -> str:
    """Your answer as you typed it. The usual length of a call is not an answer, so it only stands next to one."""
    parts = [_given(me, f) for f in q.fields]
    if q.name == "call":
        parts.append(me.meet.booking_link)
    if q.name == "contact" and never:
        parts.append(f"{never} on your do-not-contact list")
    return "\n".join(x for x in parts if x)


def _done(q: Question, me: Profile, never: int) -> bool:
    if q.needed:
        return all(_given(me, f) for f in q.fields if f in profile.NEEDED)
    return bool(_answer(q, me, never)) or q.name in me.nothing_for


def state(me: Profile, never: int) -> dict[str, Any]:
    """How far you are, and what is still missing. `never` is the number of rows on the do-not-contact list."""
    rows = []
    for q in QUESTIONS:
        text = _answer(q, me, never)
        rows.append({"name": q.name, "group": q.group, "short": q.short, "done": _done(q, me, never), "needed": q.needed, "text": text,
                     "none": not text and not q.needed and q.name in me.nothing_for, "why": q.why, "used_by": q.used_by})  # fmt: skip
    missing = [r for r in rows if not r["done"]]
    done = len(rows) - len(missing)
    return {
        "percent": done * 100 // len(rows), "done": done, "total": len(rows), "missing": missing, "next": missing[0]["name"] if missing else "",
        "groups": [{"name": g, "rows": [r for r in rows if r["group"] == g]} for g in GROUPS],
    }  # fmt: skip


# Saving ----------------------------------------------------------------------------------------------------------------


class OnlyForYou(ValueError):
    """An AI may read a common question or an answer to a no, so these words can stand only in a private note."""


# "You hear the price after a call" names no price. Only these bare words are fine, and only in an answer to a common question.
_ONLY_A_WORD = re.compile(
    r"\b(?:pric(?:e|es|ed|ing)|fees?|budgets?|rate cards?|(?:our|my|the|your|total|extra|it|this|that|which|work|film|video) (?:costs?|rates?))\b", re.I)  # fmt: skip
_RANGE = r"(?:(?<![\d.,])\d\d? ?(?:-|\u2013|to) ?)?"
_TIME = re.compile(rf"\b{_RANGE}\w+[ -](?:seconds?|minutes?|hours?|days?|weeks?|months)\b", re.I)
# "3 films", "2 short calls" and "10 pieces" are a count and no sum. "50 per film" and "700 for 2 films" still hold a sum.
_COUNT = re.compile(
    rf"\b{_RANGE}(?<![\d.,])(?:1 (?:call|film|video|photo|part|round|draft|person)|(?:\d\d?|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)"
    r" (?:(?:short|small|quick|long|full|new|different) )?(?:calls|films|videos|photos|parts|rounds|drafts|people)|\d{1,4} (?:pieces|units|copies))\b", re.I)  # fmt: skip
_DEPOSIT = re.compile(r"\b(?:deposits?|down[- ]payments?)\b", re.I)
_LEAST = re.compile(r"\bminimum\b(?! (?:number|age|length|size)\b)|\bsmallest (?:order|job|project|package|amount|sum)\b", re.I)
_EACH = re.compile(r"[\w.,]+ (?:each|apiece|and up(?! to\b)|per (?!cent\b|week\b|month\b|year\b)\w+)\b", re.I)  # "80 each", "1500 and up"
_HOW_MANY = re.compile(r"\bhow (?:many|often|long)\b", re.I)


def priced(line: str, me: Profile) -> str:
    """The first price, gift or sum in one line "question = answer", or an empty string. An allowed price sentence counts too."""
    strict = replace(me, price_words=[])
    ask, _, reply = (x.strip() for x in line.partition("="))
    for text, fine in ((reply, _ONLY_A_WORD), (ask, rules.PRICE_WORDS)):
        found = rules.money(text, strict)
        if found and fine.fullmatch(found):
            found = rules.money(fine.sub(" it ", text), strict)
        if found:
            return found
    plain, many = _COUNT.sub(" ", reply), _HOW_MANY.search(ask)
    about = replies.PRICE.search(ask) or _ONLY_A_WORD.search(reply) or _DEPOSIT.search(line) or not many and _LEAST.search(ask)
    if about and (found := min(rules.numbers(_TIME.sub(" ", plain)), default="")):  # any number may be the price, but not "a call of 15 minutes"
        return found
    return "" if many else next((m[0] for m in _EACH.finditer(plain) if rules.numbers(m[0])), "")


def sums(text: str) -> set[str]:
    """Every number in the text. 4.3k and 4.3 thousand are 4300 too."""
    whole = lambda m: str(round(float(m[1].replace(",", ".")) * 1000))
    return rules.numbers(re.sub(r"(?<![\d.,])(\d{1,9}(?:[.,]\d{1,2})?) ?(?:k|thousand)\b", whole, rules.fold(text), flags=re.I))


def _may_stand(typed: str, old: list[str], me: Profile) -> None:
    """Refuses a new line "question = answer" that no AI may read. Ask, the page of the question and the command of an agent all come here.
    A line that stands there already is left alone."""
    for line in profile._clean_lines(typed):
        if line in old:
            continue
        if exclusions.named_in(line):
            raise OnlyForYou("This names somebody from your do-not-contact list, and no AI may see these names.")
        if any(len(n) > 1 for n in sums(line) & sums(me.price_range)):
            raise OnlyForYou("This holds a number of your price range, and no AI may see that.")
        if found := priced(line, me):
            raise OnlyForYou(f'This looks like a price or a sum: "{found}". An AI may read these answers, so no price stands there.')


def save(conn: sqlite3.Connection, name: str, typed: dict[str, str]) -> str:
    """Saves all boxes of one question, or none of them. Returns one line about what the Brain learned."""
    q = _question(name)
    new: dict[str, Any] = {}
    for box in q.boxes:
        value = typed.get(box.name, "").strip()
        if box.must and not value:
            raise ValueError(box.must)
        if box.name not in _NAMES:
            onboard.fits(box.name, value)
        if box.name in _OWN and value == profile.EXAMPLE[box.name]:
            raise ValueError("This is only our example. Write your own words.")
        new[box.name] = onboard.site(value) if box.name == "website" else value
    brands, people = (new.pop(k, "") for k in _NAMES)
    filled = any(v for k, v in new.items() if k != "minutes") or bool(brands or people)
    with onboard._LOCK:
        before = profile.load()
        if name in ("faqs", "objections"):
            _may_stand(new[name], getattr(before, name), before)
        had = bool(_answer(q, before, 0))
        if q.name == "call":
            meet = asdict(before.meet)
            length, meet["booking_link"] = new.pop("minutes"), new.pop("booking_link")
            if length:
                meet["minutes"][before.meet.first] = length
            new["meet"] = meet
        if filled:
            new["nothing_for"] = [x for x in before.nothing_for if x != name]
        profile.make(asdict(before) | new)  # everything is checked before the first thing is saved
        if brands or people:
            onboard.save_never(conn, brands, people)
        me = onboard.change(**new)
    return onboard.said(q.after, me) if filled else GONE if had else NO_ANSWER


def take(conn: sqlite3.Connection, name: str, typed: dict[str, str] | None) -> str:
    """Saves one answer and what follows from it: older audits count as old, and the first questions are done as soon as every answer
    that they need is there. None means that there is nothing to add."""
    before = profile.load()
    said = nothing(name) if typed is None else save(conn, name, typed)
    onboard.changed(conn, before)
    if not profile.load().missing() and onboard.place(conn) != onboard.DONE:
        db.note(conn, onboard.NOTE, onboard.DONE)
    return said


def nothing(name: str) -> str:
    """You have nothing to add here. It counts as done and changes no answer."""
    q = _question(name)
    if q.needed:
        raise ValueError("The Brain needs this answer to work.")
    with onboard._LOCK:
        me = profile.load()
        if _answer(q, me, len(exclusions.read()) if name == "contact" else 0):
            raise ValueError("There is an answer already. Empty the box and save it first.")
        if name not in me.nothing_for:
            onboard.change(nothing_for=[*me.nothing_for, name])
    return "Noted. There is nothing to add here."


# What the Brain knows --------------------------------------------------------------------------------------------------

# Usual first words. Only these get a small letter inside a sentence, so a name like Instagram stays as it is.
_SMALL = frozenset("a an all any big clean custom fresh good handmade large new one online our quality short simple small social the two".split())


def _dot(text: str) -> str:
    return text if re.search(r"[.!?:]$", text) else f"{text}."


def _inside(text: str) -> str:
    return text[0].lower() + text[1:] if text.split()[0].lower() in _SMALL else text


def _say(start: str, text: str) -> str:
    """One line stays one sentence. More lines stand below it, as you typed them."""
    return f"{start}:\n{text}" if "\n" in text else f"{start}: {_dot(text)}"


def _words(start: str, words: list[str]) -> str:
    return f"{start}: {_dot(', '.join(words))}"


def _pairs(start: str, lines: list[str]) -> str:
    out = []
    for line in lines:
        said, equal, answer = line.partition("=")
        out.append(f'"{said.strip()}" You answer: {_dot(answer.strip())}' if equal and said.strip() and answer.strip() else line)
    return "\n".join([f"{start}:", *out])


def _yours(me: Profile) -> str:
    return _words("Always on, only you decide", [x[0].lower() + x[1:] for x in profile.ALWAYS_YOURS])


def _sells(me: Profile) -> str:
    text = me.sells.strip()
    if "\n" in text or re.match(r"(?:we|i|you|they|it|he|she|my|this)\b", text, re.I):
        return _say("What you sell", text)
    return f"{me.brand_name or 'Your company'} sells {_dot(_inside(text))}"


def _call(me: Profile) -> str:
    end = [_say("At the end of an email you ask", me.call_to_action.strip()), f"The first call takes {me.meet.minutes[me.meet.first]} minutes."]
    return "\n".join([*end, *([f"People can pick a time here: {me.meet.booking_link}"] if me.meet.booking_link else [])])


_LEARNED: dict[str, Callable[[Profile], str]] = {
    "company": lambda me: f"Your company is called {_dot(me.brand_name.strip())}",
    "sells": _sells,
    "area": lambda me: _say("Where you work", me.service_area),
    "languages": lambda me: _say("Your team speaks", me.languages),
    "links": lambda me: "\n".join(["Your own links:", *([me.website] if me.website else []), *me.social_links]),
    "offer": lambda me: _say("In a first email you offer", me.offer),
    "buyers": lambda me: _say("Your best customers", me.target_client),
    "skip": lambda me: _say("These do not fit you", me.skip_clients),
    "problem": lambda me: _say("The problem you solve", me.problem),
    "why": lambda me: _say("Why people should pick you", me.why_us),
    "proof": lambda me: _say("What is true about your work", _text(me.proof)),
    "price": lambda me: "\n".join(
        ([_say("Your price range, only for you", me.price_range)] if me.price_range else [])
        + ([_words("These words never stand in an email", me.price_never)] if me.price_never else [])),
    "voice": lambda me: _say("How you want to sound", me.voice),
    "words": lambda me: "\n".join(
        ([_words("You like these words", me.words_use)] if me.words_use else [])
        + ([_words("You never want these words", me.banned_words)] if me.banned_words else [])),
    "rules": lambda me: _say("Your rules for every email", _text(me.rules)),
    "sign": lambda me: f"{me.owner_name.strip()} writes the emails." + (f"\n{_say('They end with', me.sign_off)}" if me.sign_off else ""),
    "competitors": lambda me: _words("These companies do the same work as you", me.competitors),
    "objections": lambda me: _pairs("When people are not sure", me.objections),
    "faqs": lambda me: _pairs("What people ask", me.faqs),
    "call": _call,
    "contact": lambda me: _say("Who you never write to", _text(me.contact_rules)) if me.contact_rules else "",
    "approval": lambda me: "\n".join([_yours(me), *([_say("You decide this too", _text(me.approval_rules))] if me.approval_rules else [])]),
}  # fmt: skip


def learned(me: Profile, never: int) -> list[dict[str, Any]]:
    """What your Brain knows, in plain words. What only you decide always stands there, because nobody can switch it off."""
    out = []
    for group in GROUPS:
        rows = []
        for q in QUESTIONS:
            if q.group != group or not (_done(q, me, never) or q.name == "approval"):
                continue
            answered, none = bool(_answer(q, me, never)), "You said that there is nothing to add here."
            text = _LEARNED[q.name](me) if answered or q.name == "approval" else none
            if q.name == "approval" and not answered and q.name in me.nothing_for:
                text = f"{text}\n{none}"
            if q.name == "contact" and never:
                names = "1 name is" if never == 1 else f"{never} names are"
                text = "\n".join(x for x in (text, f"{names} on your do-not-contact list. They stay on this Mac.") if x)
            rows.append({"name": q.name, "short": q.short, "text": text, "used_by": q.used_by})
        if rows:
            out.append({"name": group, "rows": rows})
    return out
