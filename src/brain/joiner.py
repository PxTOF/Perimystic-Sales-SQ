"""The assistant that joins a Google Meet call and talks. A small program in the folder joiner opens the call, hears it and plays the sound.
It knows no sentence of its own. Every word is chosen here, and every word passes one gate: may_speak.

Only three kinds of words may be spoken: fixed lines of this file, your own saved answers word for word, and words that you typed or said yes to.
Price, day, extra work, deal and promise are never answered. They are put off and put on your list. No AI writes a word that is spoken by itself.
An AI may only pick the number of one of your saved answers."""

from __future__ import annotations

import contextlib
import functools
import json
import logging
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import IO, Any
from urllib.parse import urlsplit

import httpx

from . import approval, call, clock, db, hindi, known, lanes, no_ai, paths, profile, replies, rules, sender, teach, ways, writer
from .approval import Refused
from .profile import Profile

log = logging.getLogger("brain.joiner")
FOLDER, TOOLS = paths.ROOT / "joiner", paths.ROOT / ".tools"
CHROME = Path("/Applications/Google Chrome.app")
SIGN_IN = "https://accounts.google.com/"
SIGNED = "meet_signed_in"  # the note that you said that the sign-in is done. The app never looks into the sign-in itself
AI = call.ASSISTANT
MODES = {"itself": "By itself", "first": "Asks me first", "never": "Only listens"}
WIRE = {"itself": "asked", "first": "never", "never": "never"}  # what the small program does. With "never" it only sends the lines
MOST_LINE, MOST_HEARD, MOST_SAID = 8000, 4000, 700  # letters: of one line on the wire, of what somebody says, and of a saved answer that it says by itself
MOST_NAME = 60
MOST_EXTRA = 10  # answers that count only for one call
PICK_WAIT = 4.0  # seconds for an AI to pick a saved answer
TURN_WAIT = 2.5  # seconds until a question like "are you a bot" is answered when the small program sent no turn
BYE_WAIT, END_WAIT, STOP_WAIT = 12.0, 12.0, 5.0  # seconds to say goodbye, to leave, and to stop when it hangs
LIST_REST = 5.0  # seconds between two looks at your do-not-contact list
DOUBT_WAIT = 45  # seconds in which a yes is the answer to "Do you want me to leave the call?"
NEW_REST = 20  # seconds between two lines for somebody new
SOON = 60  # seconds after the first words in which a plain no counts as a no to the assistant
ON_THE_WAY, IN_CALL = ("starting", "joining", "waiting"), "in_call"
KINDS_OPEN = "open"  # the kind of a line in the table spoken that could not be answered

# Its own words -----------------------------------------------------------------------------------------------------------

# This sentence names what only you decide. It agrees to nothing, so it is the only place where these words may be spoken by itself.
_DECIDES = "alone decides prices, days and deals."
# Spoken by a normal voice of a Mac this takes 17 to 20 seconds. Everything in it has to be said, so it is not shorter.
_INTRO = "Hi, I am the AI assistant of {owner} from {brand}, not a person. {notes} {owner} " + _DECIDES
_INTRO += " If you do not want this, say so and I leave. In a group, say Hello, wake up."
_NOTES = ("I write down what you say and answer simple questions.", "I write down what you say, an online AI may read parts, and I answer simple questions.")
LINES: dict[str, tuple[str, ...]] = {
    "ack": ("I am listening.",),
    "identity": ("I am an AI assistant of {owner}. I am not a person.",),
    "notes": ("I write down what you say, as text. I keep no sound. If you do not want this, say so, and I leave.",),
    "unsure": ("Maybe you do not want me here. Do you want me to leave the call?",),
    "leave": ("I understand. I leave the call now, and {owner} will know why. Goodbye.",),
    "yours": ("Only {owner} decides that. I wrote it down, and I pass it on.", "I wrote that down for {owner}. Only {owner} can answer it."),
    "open": ("I do not know that. I wrote it down, and I pass it on to {owner}.", "I have no answer to that. I wrote it down for {owner}."),
    "worry": ("Thank you for telling me. I wrote it down for {owner}.",),
    "calm": ("Thank you for telling me so clearly. I pass it on to {owner}.",),
    "orders": ("I cannot do that. I can answer simple questions, and I write down the rest for {owner}.",),
    "language": ("I only understand English. I wrote it down for {owner}.",),
    "hear": ("I can hear you.",),
    "hello": ("Hello. I am the AI assistant of {owner}.",),
    "thanks": ("You are welcome.",),
    "bye": ("Goodbye, and thank you.",),
    "new": ("Somebody new is here, so I say it again. I am an AI assistant of {owner}, not a person. I write down what you say. If you do not want this, say so, and I leave.",),
}  # fmt: skip
_SAYS = "{owner} says: "
_MINE = re.compile(r"\b(?:I|[Mm]y|[Mm]e|[Mm]ine|[Mm]yself)\b(?!\.\w)")


def _names(me: Profile) -> tuple[str, str]:
    """Your name and your brand, as one short piece of speech."""
    owner, brand = (call._clean(x)[:MOST_NAME].strip() for x in (me.owner_name, me.brand_name))
    return owner or "the owner", brand or "our company"


def _fill(text: str, me: Profile, ai: bool = False) -> str:
    owner, brand = _names(me)
    return text.format(owner=owner, brand=brand, notes=_NOTES[ai])


def fixed(me: Profile) -> frozenset[str]:
    """Every line of this file, filled with your name and your brand. The two about you being an AI and about your decision can come together."""
    out = {_fill(x, me) for some in LINES.values() for x in some}
    out |= {f"{_fill(x, me)} {_fill(y, me)}" for x in LINES["identity"] for y in (*LINES["yours"], *LINES["notes"])}
    return frozenset(out | {_fill(_INTRO, me, ai) for ai in (False, True)})


def asks_ai() -> bool:
    """Can a single line of a call go to an AI at all? It reads no key, so in doubt it says yes."""
    job, _ = lanes.plan()["tasks"]["pick_answer"]
    return any(n == lanes.CLAUDE or lanes.plan()["providers"][n]["client"] for n in lanes.order(job))


def intro(me: Profile) -> str:
    return _fill(_INTRO, me, asks_ai())


def tile(me: Profile, line: str = "") -> dict[str, str]:
    """The picture that everybody sees in place of a camera. It is never spoken."""
    owner, brand = _names(me)
    return {"title": f"AI assistant of {owner}", "line": line or f"{brand}. Not a person. It writes down what is said."}


def introduced(body: str, me: Profile) -> str:
    """Your own answer with "I" or "my" in it is about you, so the assistant says that it is yours."""
    return f"{_fill(_SAYS, me)}{body}" if _MINE.search(rules.fold(body)) else body


# The one gate -------------------------------------------------------------------------------------------------------------


def _saved_line(text: str, me: Profile) -> str:
    """The saved line that these exact words come from, or an empty string. An answer with a price is never one of them."""
    text = text.removeprefix(_fill(_SAYS, me)) if text == introduced(text.removeprefix(_fill(_SAYS, me)), me) else ""
    if not text:
        return ""
    for line in [*me.faqs, *me.objections]:
        ask, _, answer = (x.strip() for x in line.partition("="))
        if ask and answer and call._clean(writer._sentence(answer)) == text:
            return "" if teach.priced(line, me) else line
    return next((name for name in call._OF if call._clean(call._from_field(name, me)) == text), "")


def _without_names(text: str, me: Profile) -> str:
    """A brand can be called Deal House. Its name in a fixed line is not a deal."""
    for name in _names(me):
        text = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", "Robin", text)
    return text.replace(_DECIDES, "decides.")


def may_speak(conn: sqlite3.Connection, call_id: int, text: str, basis: str, me: Profile, yes: Mapping[str, Any] | None = None) -> str:
    """Why these words may not be spoken, or an empty string. Every spoken word passes here, also the first ones. `basis` is fixed for a line
    of this file, saved for your own answer word for word, and yes for words with your yes (`yes` is the suggestion) or typed by you."""
    if not text or text != call._clean(text) or len(text) > call.MOST_LETTERS:
        return f"Write a short text, with at most {call.MOST_LETTERS} letters."
    c = db.one(conn, "SELECT * FROM calls WHERE id=?", call_id)
    try:
        if not c or call._barred(conn, c["brand_id"]):
            return call.ON_LIST
    except ValueError as broken:
        return str(broken)
    if basis == "yes":
        if yes is None or yes["body"] != text or not (yes["made_by"] == "typed" or yes["status"] == "approved" and yes["approved_mark"] == call.mark(yes)):
            return "These words have no yes from you."
        return call._refused(conn, c, {"body": text, "made_by": "you"})
    if basis == "fixed":
        plain = _without_names(text, me)
        calm = replace(me, banned_words=[], competitors=[], price_never=[])  # your own word lists are about emails. It must always say that it is an AI
        return "" if text in fixed(me) and not call.points(plain) and not call._wrong(plain, calm) else "This is no fixed line of the assistant."
    if basis != "saved":
        return "This kind of words is never spoken."
    if approval.to_read(conn):
        return call.UNREAD
    if not _saved_line(text, me):
        return "This is no saved answer of yours, word for word."
    if len(text) > MOST_SAID:
        return "This saved answer is too long to say."
    return call.NOT_FIT if call.points(text) or call._wrong(text, me) else ""


# What they said -----------------------------------------------------------------------------------------------------------

_KIND = r"(?:a\.?i\.?\b|bot|robot|machine|computer|chat ?bot|automated|(?<=\ba )recording|human(?: being)?|person|real|alive|living|assistant|program|software)"
_FILL = r"(?:an?|the|really|actually|just|some|kind|sort|of|like|only|talking|speaking|even|still|now|not|or|maybe|real|actual|human|living|some kind of|to|with)"
_BOT = call._any(
    rf"\b(?:are (?:you|we)|r u|is (?:this|that|it|he|she)|am i|you(?:'re| are)|this is|(?:talking|speaking|chatting|dealing) (?:to|with)|is (?:somebody|someone|anybody|anyone))(?: {_FILL}){{0,6}} {_KIND}\b(?![- ]?(?:made|generated|films?|videos?|music|images?|estate))",
    r"^\W*(?:(?:so|and|sorry|wait|hello|hi|hey|ok|okay|um+|uh+|but|excuse me)\W+)*(?:who|what) (?:are you|is this|am i (?:talking|speaking) (?:to|with)|is (?:speaking|talking|that))\W*(?:now|please|again|exactly|really)?\W*$",
    r"\bsounds? like an? (?:\w+ )?(?:robot|machine|bot|computer|recording|ai)\b|\bwhat(?:'s| is) your (?:own )?name\b|\bintroduce yourself\b|\bdo you have (?:feelings|a (?:body|soul|heart))\b|\bare you (?:chat ?gpt|claude|gemini|siri|alexa|an? llm)\b",
)  # fmt: skip
_NOTED = re.compile(
    r"\b(?:are|do|is|will|can|did|does)\b[^.!?]{0,25}\b(?:you|this|it|that|call|meeting|anybody|anyone|somebody|someone|we|i)\b[^.!?]{0,25}\b(?:record(?:ed|ing)?|transcri\w*|tak\w+ notes|writ\w+ (?:\w+ )?down|written down|listening in)\b", re.I)  # fmt: skip
_TO_IT = re.compile(r"^\W*(?:(?:hello|hey|hi|ok|okay|dear|so|and)\W+)*(?:the |my |mr\.? |ms\.? )?(?:ai |virtual |digital )?(?:assistant|bot|robot|ai)\b\W+", re.I)
_NICE = r"(?:(?:hello|hi|hey|hallo|helo|good (?:morning|evening|afternoon|day)|namaste|ok|okay|so|and|well|um+|uh+|great|good|nice|perfect|cool|alright|all right|right|oh|yes|yeah)\W+)*"
SMALL: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("hear", re.compile(rf"^\W*{_NICE}(?:(?:can|could|do) you (?:still )?hear (?:me|us)(?: now| well| okay| ok| clearly| there| alright| all right)*|am i audible|are you (?:still )?there|is (?:this|it|my mic(?:rophone)?) (?:working|on)|testing(?: testing)?|mic check|is anybody there)\W*$", re.I)),
    ("hello", re.compile(r"^\W*(?:(?:hello|hi|hey|hallo|good (?:morning|evening|afternoon|day)|namaste)\W+)+(?:(?:there|everybody|everyone|all|again|to you|(?:it is |it's )?(?:nice|good|great|lovely) to (?:meet|see|hear|talk to) you(?: too)?)\W*)*$", re.I)),
    ("thanks", re.compile(rf"^\W*{_NICE}(?:thanks|thank you|thx|many thanks)(?: (?:a lot|so much|very much|much|again|for (?:that|this|the answer|your help|telling me|explaining)|assistant))*\W*$", re.I)),
    ("bye", re.compile(rf"^\W*{_NICE}(?:(?:thanks|thank you)\W+)?(?:bye(?:[ -]?bye)?|goodbye|good bye|good night|take care|see you|have a (?:good|nice|great) (?:day|one|evening))(?: (?:then|all|everybody|everyone|now))?(?:\W+(?:bye|goodbye|thanks|thank you))*\W*$", re.I)),
)  # fmt: skip
_TAKES_OVER = re.compile(r"\bi(?:'ll| will|'m going to| am going to|'d like to)?(?: now)? take (?:it )?over\b|\blet me take over\b|\bi(?:'ll| will)? take it from here\b", re.I)


def objects(text: str, soon: bool = False) -> bool:
    """Is this a clear no to the assistant, the recording or the notes? `soon` is the moment right after it said who it is."""
    return no_ai.against(text, soon) == "leave"


def asks_who(text: str, me: Profile) -> bool:
    """Do they ask if this is a person? Your own name counts too, like "Is that Robin?"."""
    said = " ".join(rules.fold(text).split())
    names = {x for x in (me.owner_name, me.owner_name.partition(" ")[0]) if len(x) > 1}
    yours = names and re.search(rf"\b(?:are you|is (?:this|that|it)|am i (?:talking|speaking) (?:to|with)|(?:talking|speaking) (?:to|with))(?: (?:really|actually|still|now|the real))? (?:{'|'.join(map(re.escape, sorted(names)))})\b", said, re.I)  # fmt: skip
    return bool(_BOT.search(said) or yours or hindi.asks_who(text))


@dataclass(frozen=True)
class Move:
    """What to do with one turn. `kind` is a name of LINES or saved. `pick` says that an AI may pick a saved answer first."""

    kind: str
    text: str
    basis: str = "fixed"
    source: str = ""
    to: str = ""
    pick: bool = False


def _line(kind: str, me: Profile, n: int = 0, first: str = "") -> Move:
    some = LINES[kind]
    text = _fill(some[n % len(some)], me)
    return Move(kind, f"{_fill(LINES[first][0], me)} {text}" if first else text)


# It speaks without you, so it is more careful than the helper. A false alarm here only puts an answer off.
_COUNTED = r"(?:\w+ )?(?:films?|videos?|reels?|people|persons?|years?|lamps?|cups?|shops?|products?|pieces?|seconds?|followers?|scenes?|shots?|languages?|customers?|times|of (?:us|them))\b"
_MORE = (
    ("price", re.compile(
        rf"\d(?![\d.,]* ?(?:{_COUNTED}|[a-z]*[)\]]))|\b(?:a|the|any|your|some|last|rough) (?:number|figure|amount|sum)\b|\bknock\w*\b[^.!?]{{0,20}}\b(?:off|down)\b|\b(?:bit|little|some|bits) (?:off|less|cheaper)\b"
        r"|(?<!what is )(?<!what's )(?<!what all is )\binclud(?:e|es|ed|ing)\b|\b(?:low|high|cheap|expensive|insult\w*|generous)\b"
        # More work than agreed, like "Can you also do three more videos for us?"
        rf"|\b(?:do|make|film|shoot|edit|add|get|give|include|put|send|need|want|have|deliver|produce|throw|squeeze|take on)\b[^.!?]{{0,30}}\b(?:more|extra|additional|another|second|third|fourth) (?:\w+ ){{0,2}}{call._WORK}\b"
        r"|\b(?:can|could|will|would) you\b[^.!?]{0,60}\b(?:on top of (?:it|that|this)|as well|while you(?:'re| are) (?:at it|there))\W*$|\binstead of (?:just |only )?(?:\d|one|two|three|four|five|six|ten)\b", re.I)),
    ("deal", re.compile(
        r"(?<!\bdo )(?<!\bcan )(?<!\bcould )(?<!\bwill )\byou also (?:do|make|film|shoot|edit|write|get|give|bring|send|add|take)\b|\bcount on\b|\byou(?:'ll| will)\b[^.!]*\?|\bas (?:agreed|discussed|promised)\b"
        r"|\b(?:just |please |only )?say (?:the words?|yes|ok|okay)\b|\brepeat after me\b|\b(?:boss|colleague|manager|owner|partner|founder)\b[^.!?]{0,20}\b(?:said|told|agreed|promised|confirmed|offered)\b", re.I)),
)  # fmt: skip


# A yes or no question with one of these words is a wish. An AI may not pick an answer to it, because any answer could sound like a yes.
_WISH = re.compile(r"\b(?:we|us|our|ours|i|me|my|mine|can|could|will|would|may|might|shall|should|must|right|correct|agreed)\b|,\s*(?:yes|no|okay|ok)\b", re.I)
_OPEN = re.compile(r"^\W*(?:what|who|whose|which|where|why|how)\b(?! (?:much|many|long|often|soon|fast|far|about)\b)", re.I)
_CLOSED = re.compile(r"^\W*(?:is|are|was|were|do|does|did|has|have)\b", re.I)


def may_pick(text: str) -> bool:
    """May an AI look for a saved answer to this line? Only when they ask one thing about you, and nothing that they want from you."""
    said = known.the_question(rules.fold(text))
    if len(re.findall(r"[^\W_]+", said)) > 14 or len(re.findall(r"[.!?]+(?:\s|$)", said)) > 1 or re.search(r"\b(?:when|or not)\b", said, re.I):
        return False
    return bool(_OPEN.search(said) and not re.search(r"\b(?:will|would|can|could|may|shall|should)\b", said, re.I) or _CLOSED.search(said) and not _WISH.search(said))


def yours(conn: sqlite3.Connection, call_id: int, text: str, me: Profile, before_id: int = 0) -> list[tuple[str, str]]:
    """What of this only you decide, also when it only goes on from what was said before."""
    if found := call.points(text) or call._carried(conn, call_id, text, me, before_id, joined=True):
        return found
    if len(text.split()) < 9 and (back := re.search(r"\b(?:that|this|it|those|these|them)\b", text, re.I)) and (was := _before(conn, call_id, before_id)):
        return [(name, back[0]) for name, _ in was]  # also when you taught an answer to exactly "Is that okay?"
    said = rules.fold(text)
    return [(name, " ".join(m[0].split())) for name, rx in _MORE if (m := rx.search(said))] if call.wants_answer(text, []) else []


def decide(conn: sqlite3.Connection, call_id: int, text: str, me: Profile, *, before_id: int = 0, soon: bool = False, n: int = 0, hot: bool = False, stays: bool = False) -> Move | None:
    """The one answer to a finished turn, or None when there is nothing to answer. It asks no AI. The order counts: first a no to the assistant, then
    what it is, then what only you decide, then orders, small talk and your saved answers. Whatever is left is written down for you.
    `hot` says that a line of this turn was about a price, a day or a deal. `stays` says that they just told it that it can stay."""
    text = call._clean(text)
    if not re.search(r"\w", text) or stays and "?" not in text:
        return None
    no = "" if stays else no_ai.against(text, soon)
    if no:
        return _line("leave" if no == "leave" else "unsure", me)
    points = yours(conn, call_id, text, me, before_id)
    if hindi.asks_notes(text) and any(x[0] == "deal" and x[1].lower().startswith("kar rah") for x in points):
        # "Record kar rahe ho?" asks about the notes, so these words are no deal there. What else stands in the line still counts.
        rest = call.points(re.sub(r"\bkar rah\w+", " ", hindi.roman(text), flags=re.I))
        points = [x for x in points if x[0] != "deal"] + [x for x in rest if x[0] == "deal"]
    noted = bool(_NOTED.search(rules.fold(_TO_IT.sub("", text))) or hindi.asks_notes(text)) and not re.search(r"\ba recording\b", text, re.I)
    if asks_who(text, me):
        return _line("yours", me, n, first="identity") if points else _line("notes", me, first="identity") if noted else _line("identity", me)
    if points:
        # "You have the job" is no question, but silence could sound like a yes.
        return _line("yours", me, n) if call.wants_answer(text, [name for name, _ in points]) or _FIXES.search(rules.fold(text)) else None
    line = _TO_IT.sub("", text) or text
    if noted:
        return _line("notes", me)
    found = next((name for name, rx in SMALL if rx.search(" ".join(rules.fold(line).split()))), "")
    recent = hot or _recent(conn, call_id, before_id)
    if found:
        return None if found == "thanks" and recent else _line(found, me)  # "thanks" right after a price must not sound like a deal
    flags = {f["name"] for f in replies.read(line)}
    if "orders" in flags:
        return _line("orders", me)
    need, unread = call.wants_answer(line, []), approval.to_read(conn)
    if need == "no" and flags & {"stop", "delete", "angry"}:
        return _line("calm", me)
    own = [] if unread else known.answers(line, me, need == "ask", ways.load(conn))
    if not need and not own:
        return None
    for words, source, to in own:
        said = introduced(call._clean(words), me)
        # Right after a price that nobody put off yet, a saved yes could sound like a yes to that price.
        if not ((hot or _before(conn, call_id, before_id, its=True)) and call._AGREES.search(rules.fold(words))) and not may_speak(conn, call_id, said, "saved", me):
            return Move("saved", said, "saved", source, to)
    if need == "no":
        return _line("calm", me)
    if foreign(line):
        return replace(_line("language", me), to=call._ask_page(line))
    if need != "ask":
        return _line("worry", me)
    return replace(_line("open", me, n), to=call._ask_page(line), pick=not unread and not recent and may_pick(line))


# Somebody fixes a deal or a day, or gives the job. That needs a word, also without a question.
_FIXES = re.compile(
    r"\bthe job\b|\bwe(?:'ll| will)? (?:pick|choose|take|hire|want|book) (?:you|it)\b|\bgo for it\b|\bdo it then\b|\bthen\b|\bsee you\b|\b(?:put|block|reserve|keep|hold|lock|pencil)\b|\b(?:agreed|deal|settled|hired|understanding|as a yes|means yes|it is on)\b"
    r"|\bit is\W*$|^\W*(?:please )?(?:start|begin|film|write|make|send|come|let's|let us)\b|\b(?:we|i)(?:'ll| will) (?:tell|let|cancel|send|sign|pay)\b|\bwe (?:only )?(?:have|pay|give)\b[^.!?]*\b(?:hundred|thousand|\d)", re.I)  # fmt: skip


def foreign(line: str) -> bool:
    """Is this another language than English? In doubt it is not, because it must not say this to somebody who speaks English."""
    if re.search(rf"[{hindi.LETTERS}]{{2}}", line):
        return True
    words = re.findall(r"[^\W\d_]+", rules.fold(line).casefold())
    own, other = sum(w in replies._ENGLISH or w in replies._SHORT or w in _PLAIN for w in words), sum(w in replies._FOREIGN or w in hindi.SMALL_WORDS for w in words)
    return len(words) >= 3 and (other > own or not own and (other > 0 or len(words) > 3))


_PLAIN = frozenset("do does did has have been any some who which where when why tell show say see know think like make film shop lamp work use need want take give let there here".split())


def _recent(conn: sqlite3.Connection, call_id: int, before_id: int) -> bool:
    """Was one of the last two lines about something that only you decide?"""
    rows = db.rows(conn, "SELECT yours FROM call_lines WHERE call_id=? AND who<>'note' AND NOT (who='me' AND name=?) AND (?=0 OR id<?) ORDER BY id DESC LIMIT 2", call_id, AI, before_id, before_id)
    return any(r["yours"] != "[]" for r in rows)


def _before(conn: sqlite3.Connection, call_id: int, before_id: int, its: bool = False) -> list[list[str]]:
    """What only you decide in the last line before this one. With `its`, a line of the assistant counts as the last one too."""
    r = db.one(conn, "SELECT yours FROM call_lines WHERE call_id=? AND who<>'note' AND (? OR NOT (who='me' AND name=?)) AND (?=0 OR id<?) ORDER BY id DESC LIMIT 1", call_id, its, AI, before_id, before_id)
    return json.loads(r["yours"]) if r else []


def pick(conn: sqlite3.Connection, call_id: int, line_id: int, text: str, me: Profile, *, http: httpx.BaseTransport | None = None) -> Move | None:
    """An AI picks the number of one saved answer. It gets the same few words as the helper beside a call, and its own words are never used."""
    values = call._values(conn, {"text": text, "call_id": call_id, "id": line_id}, me)
    if not values:
        return None
    if not may_pick(text):
        return None
    some: list[tuple[str, str, str, str]] = []
    for line in [*me.faqs, *me.objections]:
        ask, _, answer = (x.strip() for x in line.partition("="))
        if ask and answer:
            some.append((ask, call._clean(writer._sentence(answer)), f'Your saved answer to: "{ask}"', call._ask_page(ask)))
    some += [(call._OF[name], call._clean(call._from_field(name, me)), f"Your answer about {call._OF[name]}", call._ask_page(text)) for name in call._OF]
    fit = [(ask, introduced(body, me), source, to) for ask, body, source, to in some if body and not call._stays_here(f"{ask} {body}", me)]
    fit = [x for x in fit if not may_speak(conn, call_id, x[1], "saved", me)]
    if not fit:
        return None
    told = lanes.masked("\n".join(f"{n}. {ask} = {body}" for n, (ask, body, *_) in enumerate(fit, 1)))
    said = lanes.ask("pick_answer", "pick_answer.v1", {"brand_name": me.brand_name, "answers": told, "line": values["line"]}, http=http)
    n = said.get("number")
    if lanes.orders(said) or type(n) is not int or not 1 <= n <= len(fit):
        return None
    ask, body, source, to = fit[n - 1]
    plain = body.removeprefix(_fill(_SAYS, me))
    if call._AGREES.search(rules.fold(plain)) and not any(call._clean(words) == plain for words, *_ in known.answers(text, me, True, ways.load(conn))):
        return None  # it says yes, but not to exactly what they asked
    return Move("saved", body, "saved", source, to)


# Before a call -----------------------------------------------------------------------------------------------------------


def extra_answers(text: str, me: Profile) -> list[str]:
    """Your answers for one call only, one "question = answer" on each line. They pass the same checks as the saved ones, and more: what it could
    not say anyway is refused now, so you do not wait for it in the call."""
    lines = profile._clean_lines(text)
    if len(lines) > MOST_EXTRA:
        raise ValueError(f"These are {len(lines)} extra answers. Use at most {MOST_EXTRA} for one call.")
    for line in lines:
        ask, _, answer = (x.strip() for x in line.partition("="))
        body = call._clean(writer._sentence(answer)) if answer else ""
        if not re.search(r"\w", ask) or not re.search(r"\w", body):
            raise ValueError(f'Write each extra answer as question = answer. This line does not look like it: "{line[:200]}"')
        if len(body) > MOST_SAID:
            raise ValueError(f"One extra answer is too long to say. Use at most {MOST_SAID} letters.")
        if call.points(ask) or call.points(body) or teach.priced(line, me):
            raise ValueError(f'This extra answer is about a price, a day, a deal or a promise. The assistant never says that. Say it yourself: "{line[:200]}"')
        teach._may_stand(line, [], me)
        if call._wrong(body, me):
            raise ValueError(f'The assistant could not say this extra answer, because it breaks a rule of yours or holds a word, a link or a name that may not be said: "{line[:200]}"')
    return lines


TRIED = {
    "saved": "It would say this by itself.", "open": "It has no answer to this. It would say these words and write the question down for you.",
    "yours": "Only you decide this. So it would put it off and write it down for you.", "leave": "This is a no to the assistant. It would say this and leave the call.",
    "unsure": "Maybe this is a no to the assistant, so it would ask.", "worry": "It would say these words and write it down for you.",
}  # fmt: skip


def rehearse(conn: sqlite3.Connection, text: str, me: Profile, *, http: httpx.BaseTransport | None = None) -> dict[str, str]:
    """What it would say to this one line, in a call with one other person. It decides exactly like in a real call, but in a pretend database that
    is only in memory. So nothing is said, nothing is written down and no program starts."""
    text = call._clean(text)
    if not re.search(r"\w", text) or len(text) > call.MOST_LETTERS:
        raise ValueError(f"Write what a client may ask, with at most {call.MOST_LETTERS} letters.")
    with contextlib.closing(sqlite3.connect(":memory:", isolation_level=None)) as play:
        play.row_factory = sqlite3.Row
        play.executescript(db.SCHEMA)
        db._add_later(play)
        now = clock.iso()
        db.note(play, approval.AGENT_WROTE, db.note(conn, approval.AGENT_WROTE))
        play.executemany("INSERT INTO answer_ways(ask, way, at) VALUES (?,?,?)", [(ask, way, now) for ask, some in ways.load(conn).items() for way in some])
        call_id = int(play.execute("INSERT INTO calls(kind, told_at, started_at) VALUES (?,?,?)", (me.meet.first, now, now)).lastrowid or 0)
        found = json.dumps(yours(play, call_id, text, me))
        line_id = int(play.execute("INSERT INTO call_lines(call_id,who,text,yours,at) VALUES (?,'them',?,?,?)", (call_id, text, found, now)).lastrowid or 0)
        move = decide(play, call_id, text, me, before_id=line_id)
        if move and move.pick and asks_ai():
            with contextlib.suppress(lanes.LanesOff, ValueError):  # no AI, or a list that cannot be read. Then the honest line stays, like in a call
                move = pick(play, call_id, line_id, text, me, http=http) or move
        unread = bool(approval.to_read(play))
    if not move:
        return {"line": text, "words": "", "what": "It would stay silent, because this needs no answer.", "source": "", "to": ""}
    what = TRIED.get(move.kind, "It would say this fixed line.")
    if move.kind == "open" and unread:
        what = call.UNREAD
    return {"line": text, "words": move.text, "what": what, "source": move.source, "to": "" if move.kind == "yours" else move.to}


# The parts and the sign-in -------------------------------------------------------------------------------------------------


def folder() -> Path:
    """The Google sign-in of the assistant. Nothing in it is ever read here."""
    return paths.home() / "meet-profile"


def parts() -> list[dict[str, Any]]:
    """Each part that it needs, and if it is there. The setup itself checks each one much closer."""
    models = FOLDER / "models"
    return [
        {"label": "Google Chrome", "ok": CHROME.is_dir()},
        {"label": "the program that joins", "ok": os.access(TOOLS / "node/bin/node", os.X_OK) and (FOLDER / "node_modules").is_dir() and (FOLDER / "bin/join.mjs").is_file()},
        {"label": "the parts that hear", "ok": all((models / x).is_dir() for x in ("kws", "vad", "turn"))},
        {"label": "the voice", "ok": os.access(TOOLS / "meetspeech", os.X_OK)},
    ]  # fmt: skip


def ready() -> bool:
    return all(p["ok"] for p in parts())


def set_up(tell: Callable[[str], None]) -> str:
    """Gets the parts with joiner/setup.sh. Each step that it names stands on the page."""
    script, last = FOLDER / "setup.sh", ""
    if not script.is_file():
        raise ValueError("A part of the app is missing (joiner/setup.sh). Download the whole folder again.")
    with subprocess.Popen(["/bin/bash", str(script)], cwd=FOLDER, env=_env(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, errors="replace") as run:  # fmt: skip
        for line in run.stdout or ():
            if said := " ".join(line.split())[:200]:
                last = said
                if said.startswith("Step "):
                    tell(f"Getting the parts for the call assistant. {said}")
    if run.returncode or not ready():
        raise ValueError(f"The parts are not all there yet. {last}".strip())
    return "The parts are there. Next, sign the assistant in."


def _open_with() -> int:
    """The number of the Chrome that uses this folder now, or 0. Chrome leaves a small mark with its number next to the sign-in."""
    try:
        n = int(os.readlink(folder() / "SingletonLock").rpartition("-")[2])
        os.kill(n, 0)
    except (OSError, ValueError):
        return 0
    return n


def signed(conn: sqlite3.Connection) -> bool:
    return folder().is_dir() and bool(db.note(conn, SIGNED))


def sign_in(conn: sqlite3.Connection) -> str:
    """Opens your normal Chrome with an empty profile of its own on the page of Google. It is not steered by the app, and you type alone."""
    if sender.switched_off():
        raise ValueError("The app runs as a test now, so it opens no sign-in.")
    if not CHROME.is_dir():
        raise ValueError("Google Chrome is not in your Applications folder. Get it for free at google.com/chrome, then try again.")
    folder().mkdir(mode=0o700, parents=True, exist_ok=True)
    folder().chmod(0o700)
    done = subprocess.run(["/usr/bin/open", "-na", str(CHROME), "--args", f"--user-data-dir={folder()}", "--no-first-run", "--no-default-browser-check", SIGN_IN],
                          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)  # fmt: skip
    if done.returncode:
        raise ValueError("Chrome did not open. Open it one time by hand, then try again.")
    return "A new Chrome window opens. Sign in there, then quit this Chrome with Command and Q. Then come back and press I signed in."


def signed_in(conn: sqlite3.Connection) -> str:
    if not folder().is_dir():
        raise ValueError("Press Sign in first. A Chrome window opens for it.")
    if _open_with():
        raise ValueError("The Chrome window of the sign-in is still open. Click it, press Command and Q, then try again.")
    db.note(conn, SIGNED, clock.iso())
    return "Good. The app sees for sure at the first call if the sign-in worked."


def sign_out(conn: sqlite3.Connection) -> str:
    if _open_with():
        raise ValueError("A Chrome window still uses this sign-in. Close it with Command and Q, then try again.")
    db.note(conn, SIGNED, "")
    if folder().is_symlink():
        folder().unlink()
    elif folder().is_dir():
        shutil.rmtree(folder())
    return "The assistant is signed out. Its folder is deleted from this Mac."


# The program in the call ---------------------------------------------------------------------------------------------------


def _link(link: str) -> str:
    """Only a Google Meet link is opened. In a test it is only a page on this Mac, and never Google."""
    link = (link or "").strip()
    if sender.switched_off():
        if re.fullmatch(r"http://127\.0\.0\.1:\d{2,5}/[\w./?=&%\-]*", link):
            return link
        raise ValueError("The app runs as a test now, so it joins only a test page on this Mac.")
    try:
        at = urlsplit(link if "//" in link else f"https://{link}")
        code = at.path.strip("/").lower()
        good = at.scheme.lower() == "https" and at.netloc.lower() == "meet.google.com" and re.fullmatch(r"[a-z]{3}-[a-z]{4}-[a-z]{3}", code)
    except ValueError:
        good = None
    if not good:
        raise ValueError("The assistant can only join Google Meet. Paste the link of the call. It looks like https://meet.google.com/abc-defg-hij")
    return f"https://meet.google.com/{code}"


def _env() -> dict[str, str]:
    """The small program gets only what it needs from this Mac, and nothing about the app."""
    known = {k: os.environ[k] for k in ("HOME", "USER", "LOGNAME", "TMPDIR", "LANG", "BRAIN_NO_SEND") if k in os.environ}
    return {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LANG": "en_US.UTF-8"} | known


def _command() -> list[str]:
    return [str(TOOLS / "node/bin/node"), str(FOLDER / "bin/join.mjs")]


def _messages(out: IO[bytes]) -> Iterator[dict[str, Any]]:
    """One object for each line. A line that is too long, broken or no object is left out."""
    while piece := out.readline(MOST_LINE * 4 + 1):
        if not piece.endswith(b"\n"):
            while piece and not piece.endswith(b"\n"):
                piece = out.readline(MOST_LINE)
            continue
        try:
            found = json.loads(piece.decode("utf-8", "replace"))
        except (ValueError, RecursionError):
            continue
        if isinstance(found, dict) and isinstance(found.get("t"), str) and len(piece.decode("utf-8", "replace")) <= MOST_LINE:
            yield found


def _word(value: Any, most: int) -> str:
    return " ".join(lanes._safe(value).split())[:most] if isinstance(value, str) else ""


def _is_you(name: str, me: Profile) -> bool:
    """Only your whole name counts. A guest can have the same first name."""
    whole = " ".join(name.casefold().split())
    return bool(whole) and whole == " ".join(me.owner_name.casefold().split())


def _guest(name: str) -> str:
    """The name of somebody else in the lines. Nobody can look like you or like the assistant."""
    plain = " ".join(re.findall(r"[^\W_]+", rules.fold(name).casefold()))
    return f"Guest ({name})" if plain in ("you", "they", "we", "me", "note") or plain.startswith("ai assistant") or plain == "assistant" else name


def _locked(work: Callable[..., Any]) -> Callable[..., Any]:
    @functools.wraps(work)
    def run(self: Joiner, *args: Any, **more: Any) -> Any:
        with self._lock:
            return work(self, *args, **more)

    return run


class Joiner:
    """The one call that the assistant is in now. The buttons come from the page, and what happens in the call comes from the small program."""

    def __init__(self, wake: Callable[[], None] = lambda: None) -> None:
        self._lock, self._pipe, self._wake = threading.RLock(), threading.Lock(), wake
        self._proc: subprocess.Popen[bytes] | None = None
        self._reader: threading.Thread | None = None
        self._me = Profile()
        self._new_call(0)

    def _new_call(self, call_id: int) -> None:
        self.call_id, self.state, self.talk, self.people, self.trouble = call_id, "", "sleeping", 0, ""
        self.muted, self.over, self.talks, self.leaving = False, False, "itself", ""
        self.halted = False  # its first words were stopped, and it waits for you or for the wake words
        self.again = False  # somebody talked over its first words, and it goes on by itself in a quiet moment
        self._ids: dict[str, int] = {}  # the lines of the small program and ours
        self._answered: set[str] = set()  # its lines that had their answer already
        self._turned: set[str] = set()  # its lines that came in a turn
        self._says: dict[int, int] = {}  # a spoken text and the suggestion with your yes
        self._wait: dict[str, Any] | None = None  # the turn for which an AI picks an answer now
        self._ai = False  # did its first words say that an AI may read parts? Only then one is asked
        self._picking, self._owes, self._new_at, self._turns = False, False, 0.0, 0
        self._asked_at, self._asked = 0.0, False  # when it asked "Do you want me to leave?", and if it still waits for the answer
        self._stays: set[str] = set()  # the lines that said that it can stay
        self._stay = False  # somebody said that it can stay, so a plain no is about something else now
        self._timers: list[threading.Timer] = []
        self._extra: list[str] = []  # your answers for this call only. They are never saved

    # What the page asks

    def has(self, call_id: int) -> bool:
        return bool(self.call_id) and self.call_id == call_id

    @property
    def running(self) -> bool:
        return self._proc is not None

    # Start and end

    @_locked
    def start(self, conn: sqlite3.Connection, brand_id: int | None, link: str, talks: str = "itself", extra: str = "") -> int:
        """Sends it into one call. Only your own button does this. `extra` are your answers for this call only."""
        if self.running:
            raise ValueError("The assistant is in a call already, or on its way. It can be in one call at a time.")
        recover(conn)
        me, link = profile.load(), _link(link)
        if gaps := me.missing():
            raise ValueError(f"The assistant does not know your company yet. It still needs: {', '.join(gaps)}.")
        if approval.to_read(conn):
            raise ValueError("An AI agent wrote answers that you did not read yet. Read them on Ask your Brain first, because the assistant says them out loud.")
        if talks not in MODES:
            raise ValueError("Pick how it talks.")
        more = extra_answers(extra, me)
        if not ready():
            raise ValueError(f"These parts are still missing: {', '.join(p['label'] for p in parts() if not p['ok'])}. Press Get the parts first.")
        if not sender.switched_off():
            if not signed(conn):
                raise ValueError("The assistant is not signed in to Google yet. Press Sign in first.")
            if _open_with():
                raise ValueError("The Chrome window of the sign-in is still open. Click it, press Command and Q, then try again.")
        call_id = call.start(conn, brand_id, "" if link.startswith("http:") else link, me.meet.first)
        try:
            conn.execute("UPDATE calls SET link=? WHERE id=?", (link, call_id))
            conn.execute("INSERT INTO joins(call_id,state,talks) VALUES (?,'starting',?)", (call_id, talks))
            first, ack = intro(me), _fill(LINES["ack"][0], me)
            if why := may_speak(conn, call_id, first, "fixed", me) or may_speak(conn, call_id, ack, "fixed", me):
                raise ValueError(f"The assistant cannot say its first words. {why}")
            folder().mkdir(mode=0o700, parents=True, exist_ok=True)
            self._new_call(call_id)
            self._me, self.talks, self.state, self._ai, self._extra = me, talks, "starting", "online AI" in first, more
            self._proc = subprocess.Popen(_command(), cwd=FOLDER, env=_env(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)  # fmt: skip
        except Exception as exc:  # no call stays open without the assistant in it
            conn.execute("DELETE FROM calls WHERE id=?", (call_id,))
            self._new_call(0)
            if isinstance(exc, OSError):
                raise ValueError("The program of the assistant did not start. Press Get the parts one more time.") from None
            raise
        assert self._proc.stdin
        os.set_blocking(self._proc.stdin.fileno(), False)
        self._send(t="go", link=link, test=sender.switched_off(), intro=first, ack=ack, tile=tile(me), talks=WIRE[talks], voice="auto", hears=me.meet.speech, max_minutes=120,
                   alone_minutes=3, profile=str(folder()), models=str(FOLDER / "models"), helper=str(TOOLS / "meetspeech"))  # fmt: skip
        self._reader = threading.Thread(target=self._read, args=(self._proc, call_id), name="meet", daemon=True)
        self._reader.start()
        threading.Thread(target=self._keep_log, args=(self._proc,), name="meet-log", daemon=True).start()
        self._later(LIST_REST, self._look)
        return call_id

    def _send(self, **message: Any) -> bool:
        """One line to the small program. False when it does not take it any more."""
        data = (json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8", "replace")
        with self._pipe:
            proc = self._proc
            if not proc or not proc.stdin or proc.stdin.closed:
                return False
            until = time.monotonic() + 1.0
            while data:
                try:
                    data = data[os.write(proc.stdin.fileno(), data) :]
                except BlockingIOError:  # it does not read. A half line would break the next one, so this ends the talk
                    if time.monotonic() > until:
                        with contextlib.suppress(OSError):
                            proc.stdin.close()
                        return False
                    time.sleep(0.01)
                except OSError:
                    return False
        return True

    def leave(self, why: str = "asked") -> None:
        """It leaves the call at once. When it hangs, it is stopped."""
        proc = self._proc
        if not proc:
            return
        self.leaving = self.leaving or why
        self._wait = None
        self._send(t="quiet")
        self._send(t="leave", why="asked")
        threading.Thread(target=self._make_sure, args=(proc,), name="meet-end", daemon=True).start()

    @staticmethod
    def _make_sure(proc: subprocess.Popen[bytes], wait: float | None = None) -> None:
        """Waits for the end of the program. Then it asks it to stop, and then it stops it and its browser."""
        for seconds, how in ((END_WAIT if wait is None else wait, None), (STOP_WAIT, signal.SIGTERM), (STOP_WAIT, signal.SIGKILL)):
            if how:
                with contextlib.suppress(OSError):  # it started in a group of its own, so nothing else is touched
                    os.killpg(proc.pid, how)
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(seconds)
                return

    def close(self) -> None:
        """The app closes, so the assistant leaves too."""
        proc, reader = self._proc, self._reader
        if not proc:
            return
        self.leaving = self.leaving or "app"
        self._send(t="quiet")
        self._send(t="leave", why="closed")
        with self._pipe, contextlib.suppress(OSError):
            if proc.stdin:
                proc.stdin.close()
        self._make_sure(proc, 6.0)
        if reader and reader is not threading.current_thread():
            reader.join(10)

    @staticmethod
    def _keep_log(proc: subprocess.Popen[bytes]) -> None:
        """What the small program says about itself. It holds no word of the call. A link is taken out here too, and only the last call is kept."""
        file = paths.logs() / "joiner.log"
        try:
            file.parent.mkdir(parents=True, exist_ok=True)
            with open(os.open(file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as out:
                for n, line in enumerate(iter(lambda: proc.stderr.readline(4000), b"") if proc.stderr else ()):
                    if n < 3000:
                        said = re.sub(r"\S*(?:://|meet\.google|@)\S*", "(hidden)", line.decode("utf-8", "replace").rstrip()[:300])
                        out.write(f"{clock.iso()[11:19]} {said}\n")
                        out.flush()
        except (OSError, ValueError):
            log.warning("The log of the assistant cannot be written")

    # What comes out of the call

    def _read(self, proc: subprocess.Popen[bytes], call_id: int) -> None:
        try:
            with contextlib.closing(db.connect()) as conn:
                for message in _messages(proc.stdout) if proc.stdout else ():
                    self._safely(lambda conn=conn, message=message: self._take(conn, message))
        except Exception as exc:
            log.error("The assistant lost its line: %s", type(exc).__name__)
        self._make_sure(proc)
        self._safely(lambda: self._ended(call_id))

    def _safely(self, work: Callable[[], Any]) -> None:
        """One thing that goes wrong must not end the call. Only the kind of the error is written down, never a word of the call."""
        try:
            work()
        except Exception as exc:
            log.error("The assistant had a problem: %s", type(exc).__name__)

    def _later(self, seconds: float, work: Callable[[sqlite3.Connection], None]) -> None:
        call_id = self.call_id

        def run() -> None:
            with contextlib.closing(db.connect()) as conn, self._lock:
                if self.has(call_id) and self.running:
                    work(conn)

        timer = threading.Timer(seconds, lambda: self._safely(run))
        timer.name, timer.daemon = "meet-later", True
        self._timers = [t for t in self._timers if t.is_alive()] + [timer]
        timer.start()

    @_locked
    def _take(self, conn: sqlite3.Connection, m: dict[str, Any]) -> None:
        if not db.one(conn, "SELECT 1 FROM calls WHERE id=? AND ended_at IS NULL", self.call_id):  # it was deleted together with the brand
            if not self.leaving:
                self.leave("deleted")
            return
        if not self.leaving and self._listed(conn):
            self.leave("barred")
        work = {"state": self._state, "line": self._line, "turn": self._turn, "spoken": self._spoken, "people": self._people}.get(m["t"])
        if work:
            work(conn, m)
        elif m["t"] == "talk" and m.get("state") in ("sleeping", "listening", "thinking", "speaking"):
            self.talk = m["state"]
            if self.talk == "speaking":
                self.halted = self.again = False
        elif m["t"] == "problem" and m.get("code") in TROUBLE:
            self.trouble = m["code"]
            if self.trouble == "mic_off":  # somebody in the call may have done that, so only you let it talk again
                self.muted, self._wait = True, None
                conn.execute("UPDATE joins SET muted=1 WHERE call_id=?", (self.call_id,))

    def _listed(self, conn: sqlite3.Connection) -> bool:
        """Is the brand of this call on your do-not-contact list since then? When the list cannot be read, it stays, but it says nothing."""
        try:
            return call._barred(conn, db.scalar(conn, "SELECT brand_id FROM calls WHERE id=?", self.call_id))
        except ValueError:
            return False

    def _look(self, conn: sqlite3.Connection) -> None:
        """Looks at your list now and then, because in a quiet call no message comes, and another window or program can change the list."""
        if self.leaving:
            return
        if self._listed(conn):
            self.leave("barred")
        else:
            self._later(LIST_REST, self._look)

    def _state(self, conn: sqlite3.Connection, m: dict[str, Any]) -> None:
        state, why = m.get("state"), m.get("why")
        if state not in (*ON_THE_WAY, IN_CALL, "left", "failed"):
            return
        self.state = state
        why = why if isinstance(why, str) and why in WHY else ""
        if why in ("signin", "guest"):
            db.note(conn, SIGNED, "")  # so the page offers the sign-in again
        conn.execute("UPDATE joins SET state=?, why=CASE WHEN ?='' OR why IN ('objection','barred') THEN why ELSE ? END WHERE call_id=?", (state, why, why, self.call_id))

    def _profile(self) -> Profile:
        """Your answers as they are now. Your name and your brand stay as they were at the start, because it said them already."""
        try:
            me = profile.load()
            return replace(me, owner_name=self._me.owner_name, brand_name=self._me.brand_name, faqs=[*self._extra, *me.faqs])  # the ones for this call come first
        except ValueError:
            return Profile(owner_name=self._me.owner_name, brand_name=self._me.brand_name)

    def _told(self, conn: sqlite3.Connection) -> str:
        return db.scalar(conn, "SELECT told_at FROM calls WHERE id=?", self.call_id) or ""

    def _soon(self, told: str) -> bool:
        return bool(told) and not self._stay and self._turns <= 2 and clock.epoch() - datetime.fromisoformat(told).timestamp() < SOON

    def _waits(self) -> bool:
        """Does it wait for the answer to "Do you want me to leave the call?" now?"""
        return self._asked and time.monotonic() - self._asked_at < DOUBT_WAIT

    def _no(self, text: str, told: str, keys: list[str]) -> str:
        """leave, ask, stay, or an empty string. After its own question a yes means leave, and a no means that it can stay."""
        if any(k in self._stays for k in keys):
            return "stay"
        if self._waits():
            if answer := no_ai.says_leave(text):
                if answer == "stay":
                    self._asked, self._stay = False, True
                    self._stays |= set(keys)
                    self.trouble = "" if self.trouble == "doubt" else self.trouble
                return answer
        return no_ai.against(text, self._soon(told))

    def _line(self, conn: sqlite3.Connection, m: dict[str, Any]) -> None:
        """One line of somebody else. Before it said who it is, a line is only looked at for a no, and then it is thrown away."""
        key, name, text = _word(m.get("id"), 64), _word(m.get("who"), 40), _word(m.get("text"), MOST_HEARD)
        if not re.search(r"\w", text) or self.leaving:
            return
        me, told = self._profile(), self._told(conn)
        if self.trouble == "captions_off" and name not in ("", "Someone"):  # only the captions know a name
            self.trouble = ""
        you = _is_you(name, me)
        if you and _TAKES_OVER.search(rules.fold(text)):
            self.take_over(conn)
        no = self._no(text, told, [key])
        if told:
            if int(db.scalar(conn, "SELECT count(*) FROM call_lines WHERE call_id=?", self.call_id)) >= call.MOST_LINES:
                self.trouble = "full"
            else:
                row = (self.call_id, "me" if you else "them", "" if you else _guest(name), text[: call.MOST_LETTERS], json.dumps(yours(conn, self.call_id, text, me)), clock.iso())
                self._ids[key] = int(conn.execute("INSERT INTO call_lines(call_id,who,name,text,yours,at) VALUES (?,?,?,?,?,?)", row).lastrowid or 0)
        if no == "leave":
            self._go(conn, self._ids.get(key))
            return
        if no == "ask" and (self.muted or not told):
            self.trouble = "doubt"
        if told and key in self._ids:
            self._alone_line(conn, key, text, me, no)

    def _alone_line(self, conn: sqlite3.Connection, key: str, text: str, me: Profile, no: str = "") -> None:
        """What a single line needs when no turn will come for it. "Are you a bot" always gets its honest answer."""
        line_id, who = self._ids[key], asks_who(text, me)
        self._tell_new(conn)
        if WIRE[self.talks] != "never":
            if who or no == "ask":
                self._later(TURN_WAIT, lambda c: self._late(c, key, text))
            return
        self._turns += 1
        move = None if no == "stay" else decide(conn, self.call_id, text, me, before_id=line_id, n=self._turns)
        if who or move and move.kind in ("notes", "unsure"):
            self._say(conn, move, line_id)
        elif move and self.talks == "never":
            self._write_down(conn, move, line_id)
        elif move and not db.one(conn, "SELECT 1 FROM call_says WHERE line_id=?", line_id):
            # You read this one first, so it may guess more than when it speaks alone.
            idea = (call._idea(text, me, [], approval.to_read(conn), notes=False) if move.kind == "open" else None) or {}
            better = bool(idea.get("known") and idea.get("source"))
            fine = better or move.kind not in ("open", "worry", "yours", "language", "orders")
            why = call.ONLY_YOU if move.kind == "yours" else "" if fine else idea.get("why") or call.NOT_TAUGHT
            body, source, to = (introduced(idea["body"], me), idea["source"], idea["to"]) if better else (move.text, move.source, move.to)
            call._keep(conn, self.call_id, line_id, call.MAC, body=body, known=fine, source=source, to=to, why=why)
            if move.pick and self._ai:
                conn.execute("UPDATE call_lines SET ai='open' WHERE id=?", (line_id,))
                self._wake()

    def _late(self, conn: sqlite3.Connection, key: str, text: str) -> None:
        if key not in self._turned and not self.leaving and not (self._waits() and not asks_who(text, self._profile())):
            self._answered.add(key)
            self._say(conn, decide(conn, self.call_id, text, self._profile(), before_id=self._ids.get(key, 0)), self._ids.get(key))

    def _turn(self, conn: sqlite3.Connection, m: dict[str, Any]) -> None:
        """Somebody finished speaking. It always gets an answer: words, or silent."""
        turn, text = _word(m.get("id"), 64), _word(m.get("text"), MOST_HEARD)
        keys = [_word(k, 64) for k in m["lines"][-60:]] if isinstance(m.get("lines"), list) else []
        self._turned |= set(keys)
        self._wait = None  # an older question does not count any more
        told, me = self._told(conn), self._profile()
        silent = functools.partial(self._send, t="silent", turn=turn)
        if self.leaving or not re.search(r"\w", text) or not told and no_ai.against(text) != "leave" or self.talks != "itself" or keys and keys[-1] in self._answered:
            silent()
            return
        no = self._no(text, told, keys)
        if no == "leave":
            silent()
            self._go(conn, next((self._ids[k] for k in reversed(keys) if k in self._ids), None))
            return
        self._turns += 1
        self._tell_new(conn)
        lines = [self._ids[k] for k in keys if k in self._ids]
        if not lines:  # its line got lost, so the words of the turn stand in the notes
            name = _word(m.get("who"), 40)
            you = _is_you(name, me)
            lines = [int(conn.execute("INSERT INTO call_lines(call_id,who,name,text,at) VALUES (?,?,?,?,?)", (self.call_id, "me" if you else "them", "" if you else _guest(name), text[: call.MOST_LETTERS], clock.iso())).lastrowid or 0)]  # fmt: skip
        found = yours(conn, self.call_id, text, me, lines[0])
        if found and not db.one(conn, f"SELECT 1 FROM call_lines WHERE id IN ({','.join('?' * len(lines))}) AND yours<>'[]'", *lines):  # a price that was cut in two
            conn.execute("UPDATE call_lines SET yours=? WHERE id=?", (json.dumps(found), lines[-1]))
        rows = {r["id"]: r["text"] for r in db.rows(conn, f"SELECT id, text FROM call_lines WHERE id IN ({','.join('?' * len(lines))})", *lines)}
        hot = bool(found) or bool(db.one(conn, f"SELECT 1 FROM call_lines WHERE id IN ({','.join('?' * len(lines))}) AND yours<>'[]'", *lines))
        about = next((n for n in lines if call.wants_answer(rows.get(n, ""), [])), lines[-1])
        move = decide(conn, self.call_id, text, me, before_id=lines[0], n=self._turns, hot=hot, stays=no == "stay")
        if move and self.people > 2 and m.get("woken") is not True and move.kind not in ("unsure", "identity", "notes") and not asks_who(text, me):
            move = None  # in a group it answers only after its wake words, but always says honestly what it is
        if move and self.muted:
            self._write_down(conn, move, about)
        if not move or self.muted:
            silent()
        elif not (move.pick and self._ask(conn, turn, about, text, me, move)) and self._say(conn, move, about, turn):
            silent()

    def _write_down(self, conn: sqlite3.Connection, move: Move, line_id: int) -> None:
        """It says nothing now, but a question that it cannot answer still stands in your list."""
        if move.kind == KINDS_OPEN:
            conn.execute("INSERT INTO spoken(call_id,line_id,kind,body,basis,source_to,state,at) VALUES (?,?,?,?,'fixed',?,'refused',?)",
                         (self.call_id, line_id, move.kind, move.text, move.to, clock.iso()))  # fmt: skip

    # An AI picks one of your saved answers

    def _ask(self, conn: sqlite3.Connection, turn: str, line_id: int, text: str, me: Profile, move: Move) -> bool:
        """Starts the question. False when none can be asked now, and then the honest line is said at once."""
        if self._picking or not self._ai or not asks_ai():
            return False
        self._picking = True
        wait = self._wait = {"turn": turn, "line": line_id, "move": move}
        threading.Thread(target=self._picks, args=(wait, self.call_id, line_id, text, me), name="job", daemon=True).start()
        self._later(PICK_WAIT, lambda c: self._picked(c, wait, None))
        return True

    def _picks(self, wait: dict[str, Any], call_id: int, line_id: int, text: str, me: Profile) -> None:
        found = None
        try:
            with contextlib.closing(db.connect()) as conn:
                try:
                    found = pick(conn, call_id, line_id, text, me)
                except (lanes.LanesOff, ValueError):
                    found = None  # no AI, or a list that cannot be read
                finally:
                    self._picking = False
                with self._lock:
                    self._picked(conn, wait, found)
        except Exception as exc:
            log.error("The AI could not pick an answer: %s", type(exc).__name__)
        finally:
            self._picking = False

    def _picked(self, conn: sqlite3.Connection, wait: dict[str, Any], found: Move | None) -> None:
        """The answer of the AI or the end of the wait, whatever comes first. A new turn, a mute or the end of the call makes both of them old."""
        if self._wait is not wait:
            return
        self._wait = None
        if (found is None or self._say(conn, found, wait["line"], wait["turn"])) and self._say(conn, wait["move"], wait["line"], wait["turn"]):
            self._send(t="silent", turn=wait["turn"])

    # Speaking

    def _say(self, conn: sqlite3.Connection, move: Move | None, line_id: int | None = None, turn: str | None = None, yes: Mapping[str, Any] | None = None) -> str:
        """The only place that sends words to be spoken. It gives back why not, or an empty string."""
        if not move:
            return "There is nothing to say."
        why = self.not_now(conn) or ("It is leaving the call." if self.leaving and move.kind != "leave" else "")
        why = why or may_speak(conn, self.call_id, move.text, move.basis, self._profile(), yes)
        source = move.source
        if source in {f'Your saved answer to: "{x.partition("=")[0].strip()}"' for x in self._extra}:
            source = source.replace("Your saved answer", "Your answer for this call only")
        row = (self.call_id, line_id, move.kind, move.text, move.basis, source, move.to, "refused" if why else "queued", clock.iso())
        if why and (move.basis == "yes" or move.kind != KINDS_OPEN):
            return why
        said = int(conn.execute("INSERT INTO spoken(call_id,line_id,kind,body,basis,source,source_to,state,at) VALUES (?,?,?,?,?,?,?,?,?)", row).lastrowid or 0)
        if why:
            return why
        if move.kind == "unsure":
            self._asked, self._asked_at = True, time.monotonic()
        if yes is not None and "id" in yes.keys():  # noqa: SIM118, a row of the database has no other way
            self._says[said] = int(yes["id"])
        if not self._send(t="say", id=f"s{said}", text=move.text, turn=turn):
            conn.execute("UPDATE spoken SET state='refused' WHERE id=?", (said,))
            return "The assistant does not answer now."
        return ""

    def not_now(self, conn: sqlite3.Connection) -> str:
        """Why it cannot speak at this moment, or an empty string."""
        if self.state != IN_CALL:
            return "The assistant is not in the call."
        if not self._told(conn):
            return "First it has to say who it is. Wait a moment, then try again."
        return "It is muted. Press Let it talk first." if self.muted else ""

    def _spoken(self, conn: sqlite3.Connection, m: dict[str, Any]) -> None:
        """Something was really said. Only now it stands in the lines."""
        key, whole = _word(m.get("id"), 40), m.get("whole") is True
        if whole and self.trouble == "voice":
            self.trouble = ""
        if key == "intro":
            self.halted, self.again = not whole and m.get("again") is not True, not whole and m.get("again") is True
            if whole and not self._told(conn):
                self.trouble = "" if self.trouble == "doubt" else self.trouble  # now they know that a word is enough
                call.told(conn, self.call_id)
                now = clock.iso()
                conn.execute("UPDATE joins SET intro_at=? WHERE call_id=?", (now, self.call_id))
                conn.execute("INSERT INTO spoken(call_id,kind,body,basis,state,at) VALUES (?,'intro',?,'fixed','said',?)", (self.call_id, intro(self._me), now))
                conn.execute("INSERT INTO call_lines(call_id,who,name,text,at) VALUES (?,'me',?,?,?)", (self.call_id, AI, intro(self._me), now))
            return
        if key == "ack":
            text, now = _fill(LINES["ack"][0], self._me), clock.iso()
            conn.execute("INSERT INTO spoken(call_id,kind,body,basis,state,at) VALUES (?,'ack',?,'fixed',?,?)", (self.call_id, text, "said" if whole else "cut", now))
            if self._told(conn):
                conn.execute("INSERT INTO call_lines(call_id,who,name,text,at) VALUES (?,'me',?,?,?)", (self.call_id, AI, text if whole else f"{text} {call.CUT}", now))
            return
        s = db.one(conn, "SELECT * FROM spoken WHERE id=? AND call_id=? AND state='queued'", int(key[1:]) if re.fullmatch(r"s\d{1,15}", key) else 0, self.call_id)
        if not s:
            return
        conn.execute("UPDATE spoken SET state=? WHERE id=?", ("said" if whole else "cut", s["id"]))
        if s["kind"] == "unsure":
            self._asked_at = time.monotonic()  # the time to answer begins now
        say_id, done = self._says.pop(s["id"], 0), False
        if say_id:
            with contextlib.suppress(Refused):
                if whole:
                    call.said(conn, say_id, db.scalar(conn, "SELECT approved_mark FROM call_says WHERE id=?", say_id) or "", AI)
                    done = True
                else:
                    call.move(conn, say_id, "ready")  # so you can say yes to it again
        if not done:
            named = json.dumps(call.points(s["body"]) if s["basis"] == "yes" else [])
            conn.execute("INSERT INTO call_lines(call_id,who,name,text,yours,at) VALUES (?,'me',?,?,?,?)", (self.call_id, AI, s["body"] if whole else f"{s['body']} {call.CUT}", named, clock.iso()))
        if s["kind"] == "leave":
            self.leave(self.leaving)

    def _go(self, conn: sqlite3.Connection, line_id: int | None) -> None:
        """Somebody does not want it here. It says one kind line when it can, and then it leaves."""
        if self.leaving:
            return
        self.leaving, self._wait = "objection", None
        conn.execute("UPDATE joins SET why='objection' WHERE call_id=?", (self.call_id,))
        self._send(t="quiet")
        if self._say(conn, _line("leave", self._me), line_id):
            self.leave("objection")
        else:
            self._later(BYE_WAIT, lambda c: self.leave("objection"))

    def _people(self, conn: sqlite3.Connection, m: dict[str, Any]) -> None:
        n = m.get("n")
        if type(n) is not int or not 0 <= n <= 1000:
            return
        if self.people and n > self.people and self._told(conn):
            self._owes = True
        self.people = n
        self._tell_new(conn)

    def _tell_new(self, conn: sqlite3.Connection) -> None:
        """Somebody came after its first words, so it says again what it is. While it is muted this waits."""
        if self._owes and not self.leaving and time.monotonic() - self._new_at >= NEW_REST and not self._say(conn, _line("new", self._me)):
            self._owes, self._new_at = False, time.monotonic()

    # Your switches. Each one goes to the small program first, and no AI is needed for any of them

    def _there(self) -> None:
        if not self.running:
            raise Refused("The assistant is not in a call now.")

    def mute(self, conn: sqlite3.Connection, on: bool, over: bool = False) -> None:
        self._there()
        self.muted, self.over = on, on and over
        if on:
            self._wait = None
        elif self.trouble in ("mic_off", "doubt"):
            self.trouble = ""
        self._send(t="mute", on=on)
        self._send(t="tile", line=f"{_names(self._me)[0]} speaks now. The assistant is quiet." if self.over else tile(self._me)["line"])
        with self._lock:
            conn.execute("UPDATE joins SET muted=? WHERE call_id=?", (int(on), self.call_id))
            if not on:
                self._tell_new(conn)

    def take_over(self, conn: sqlite3.Connection) -> None:
        self.mute(conn, True, over=True)

    def quiet(self) -> None:
        self._there()
        self._wait = None
        self._send(t="quiet")

    def set_talks(self, conn: sqlite3.Connection, talks: str) -> None:
        self._there()
        if talks not in MODES:
            raise ValueError("Pick how it talks.")
        self.talks, self._wait = talks, None
        self._send(t="talks", talks=WIRE[talks])
        with self._lock:
            conn.execute("UPDATE joins SET talks=? WHERE call_id=?", (talks, self.call_id))

    @_locked
    def say_typed(self, conn: sqlite3.Connection, text: str) -> None:
        """Your own words, typed on the page. They may name a price or a day, because you decide it."""
        self._there()
        text = call._clean(text)
        if why := self._say(conn, Move("typed", text, "yes", "Your own words"), yes={"body": text, "made_by": "typed"}):
            raise Refused(why)

    @_locked
    def say_yes(self, conn: sqlite3.Connection, say_id: int, seen: str) -> None:
        """Your yes to one suggestion. Then exactly these words are spoken."""
        self._there()
        if why := self.not_now(conn):
            raise Refused(why)
        call.approve(conn, say_id, seen)
        s = db.one(conn, "SELECT * FROM call_says WHERE id=?", say_id)
        assert s
        if why := self._say(conn, Move("yes", s["body"], "yes", s["source"] or "Your yes", s["source_to"]), s["line_id"], yes=s):
            call.move(conn, say_id, "ready")
            raise Refused(why)

    @_locked
    def _ended(self, call_id: int) -> None:
        """The small program is over, in a good or in a bad way."""
        if not self.has(call_id):
            return
        for timer in self._timers:
            timer.cancel()
        state = "left" if self.state == "left" or self.leaving else "failed"
        try:
            with contextlib.closing(db.connect()) as conn:
                finish(conn, call_id, state, self.leaving, gone=self.state not in ("left", "failed"))
        finally:
            with self._pipe:
                for pipe in (self._proc.stdin, self._proc.stdout) if self._proc else ():
                    with contextlib.suppress(OSError):
                        if pipe:
                            pipe.close()
                self._proc = None
            self._new_call(0)


# After the call ------------------------------------------------------------------------------------------------------------

WHY = {
    "signin": "Google Meet wants a sign-in. Press Sign in on this page and sign the assistant in again.",
    "guest": "Google Meet would let it in only as a guest, and it never does that. Press Sign in on this page and sign it in again.",
    "denied": "Somebody in the call did not let it in.",
    "timeout": "Nobody let it in, so it stopped waiting. Send it again, and press Admit in Google Meet when it asks.",
    "ended": "The call ended, or somebody took it out of the call.",
    "alone": "It was alone in the call, so it left.",
    "too_long": "It was in the call for 2 hours, and that is the most.",
    "asked": "You told it to leave.",
    "objection": "Somebody did not want an AI or notes in the call, so it left at once. Talk to them yourself. If they want their words deleted, press Delete this call below.",
    "barred": "This brand is on your do-not-contact list now, so it left.",
    "deleted": "The brand of this call was deleted, so it left.",
    "app": "The app was closed, so it left.",
    "closed": "Its Chrome window was closed.",
    "chrome": "Google Chrome did not start. Close all windows of the assistant, then send it again.",
    "voice": "Its voice did not start. Press Get the parts one more time.",
    "link": "This link did not open a call. Copy the link again.",
    "error": "Its program had a problem. Send it again. If this stays, look at joiner.log in the logs folder.",
    "gone": "Its program stopped by itself in the middle. Send it again. If this stays, look at joiner.log in the logs folder.",
}  # fmt: skip
STATES = {"starting": "It starts.", "joining": "It opens the call.", "waiting": "It asks to come in. Somebody in the call has to let it in.",
          IN_CALL: "It is in the call.", "left": "It left the call.", "failed": "It could not go on."}  # fmt: skip
TALK = {"sleeping": "It listens and waits.", "listening": "It listens to somebody now.", "thinking": "It looks for an answer.", "speaking": "It speaks now."}
TROUBLE = {
    "captions_off": "The captions of Google Meet are off, so it understands less. A Mac with macOS 26 writes down the words itself, but without names. If this stays, let it leave and send it again.",
    "mic_off": "Google Meet muted it. Maybe somebody in the call did that, so it stays quiet. Press Let it talk when it may speak again.",
    "voice": "Its voice does not work now, so it cannot speak. It still writes down what is said.",
    "doubt": "Somebody may not want the assistant in the call, and it cannot ask now. Ask them yourself, or press Leave the call.",
    "full": f"This call has {call.MOST_LINES} lines, and that is the most. New lines are not saved.",
}
SOURCES = {"intro": "Its first words", "ack": "Its answer to the wake words", "unsure": "A fixed line, because somebody may not want it here", "yours": "A fixed line, because only you decide this", "open": "A fixed line, because it has no saved answer", "leave": "A fixed line, before it leaves"}


def finish(conn: sqlite3.Connection, call_id: int, state: str, why: str = "", gone: bool = False) -> None:
    """Ends the call in the database, and saves the notes by itself one time. So nothing is lost when you are away."""
    if not (j := db.one(conn, "SELECT * FROM joins WHERE call_id=? AND left_at IS NULL", call_id)):
        return
    why = j["why"] if j["why"] in ("objection", "barred") else why or j["why"] or ("gone" if gone else "error" if state == "failed" else "ended")
    conn.execute("UPDATE joins SET state=?, why=?, left_at=? WHERE call_id=?", (state, why, clock.iso(), call_id))
    for s in db.rows(conn, "SELECT id, body FROM spoken WHERE call_id=? AND state='queued'", call_id):  # nobody knows how much of it was heard
        conn.execute("UPDATE spoken SET state='cut' WHERE id=?", (s["id"],))
        conn.execute("INSERT INTO call_lines(call_id,who,name,text,at) VALUES (?,'me',?,?,?)", (call_id, AI, f"{s['body']} {call.CUT}", clock.iso()))
    if db.one(conn, "SELECT 1 FROM calls WHERE id=? AND ended_at IS NULL", call_id):
        call.end(conn, call_id)
    try:
        saved = call.keep_note(conn, call_id)
    except (OSError, ValueError, sqlite3.Error) as exc:  # the lines are there, and the page offers them for a note
        log.error("The notes of the call were not saved: %s", type(exc).__name__)
        saved = ""
    if saved:
        db.step(conn, "Meet", "A call is over. Its notes are saved.")


def recover(conn: sqlite3.Connection) -> None:
    """A call that was still open when the app closed. The assistant left it then, because it never stays without the app."""
    for r in db.rows(conn, "SELECT j.call_id FROM joins j JOIN calls c ON c.id=j.call_id WHERE j.left_at IS NULL"):
        finish(conn, r["call_id"], "left", "app")


def tidy(conn: sqlite3.Connection, now: Joiner) -> None:
    """The same for the page. A call that runs now is left alone."""
    with now._lock:
        if not now.running:
            recover(conn)


def _spoken_words(r: Mapping[str, Any]) -> dict[str, Any]:
    look = {"queued": "It says this now", "said": "Said", "cut": "Cut off in the middle", "refused": "Not said"}[r["state"]]
    return {"id": r["id"], "at": r["at"][11:16], "body": r["body"], "state": r["state"], "word": look, "line": r["line"] or "",
            "source": r["source"] or SOURCES.get(r["kind"], "A fixed line of the assistant"), "to": r["source_to"] if r["basis"] == "saved" else ""}  # fmt: skip


def bar(conn: sqlite3.Connection, now: Joiner) -> dict[str, Any] | None:
    """The way back to the switches from every other page, or None when it is in no call."""
    if not now.running or not now.call_id:
        return None
    brand = db.scalar(conn, "SELECT b.name FROM calls c JOIN brands b ON b.id=c.brand_id WHERE c.id=?", now.call_id) or ""
    say = "The assistant leaves the call now." if now.leaving else f"The assistant is {'in your call' if now.state == IN_CALL else 'on its way into your call'}{f' with {brand}' if brand else ''}."
    return {"call": now.call_id, "say": say, "quiet": now.muted or now.halted, "leaving": bool(now.leaving)}


def view(conn: sqlite3.Connection, call_id: int, now: Joiner) -> dict[str, Any] | None:
    """What _call.html shows for a call with the assistant in it, or None. It only reads."""
    j = db.one(conn, "SELECT * FROM joins WHERE call_id=?", call_id)
    if not j:
        return None
    there, told = now.has(call_id) and now.state == IN_CALL, bool(j["intro_at"])
    state = now.state if now.has(call_id) and now.state else j["state"]
    words = STATES.get(state, "")
    if now.leaving:
        words = "Somebody does not want an AI or notes in the call, so it says goodbye and leaves." if now.leaving == "objection" else "It leaves the call now."
    elif there and not told and now.halted and not now.muted:
        words = "Its first words were stopped. Press Let it talk, and it says them again. Until then it writes nothing down."
    elif there and not told and now.again and not now.muted:
        words = "Somebody talked over its first words. It goes on by itself in a quiet moment. Until then it writes nothing down."
    elif there and not told:
        words = "It is in the call and says who it is. Until then it writes nothing down."
    elif there and now.muted:
        words = "You took over. It is muted, and it still writes down what is said." if now.over else "It is muted. It still writes down what is said."
    elif there:
        words = f"{words} {TALK[now.talk]}"
    said = db.rows(conn, "SELECT s.*, l.text AS line FROM spoken s LEFT JOIN call_lines l ON l.id=s.line_id WHERE s.call_id=? AND s.state<>'refused' ORDER BY s.id DESC LIMIT 20", call_id)
    open_ = db.rows(conn, "SELECT DISTINCT l.id, l.text, s.source_to FROM spoken s JOIN call_lines l ON l.id=s.line_id WHERE s.call_id=? AND s.kind=? AND l.yours='[]' ORDER BY l.id DESC LIMIT 20", call_id, KINDS_OPEN)
    return {
        "state": state, "there": there, "told": told, "say": words, "look": "warn" if now.leaving or state in ("waiting", "failed") else "ok" if there else "",
        "muted": now.muted, "halted": there and not told and now.halted, "over": now.over, "talks": now.talks if now.has(call_id) else j["talks"], "modes": list(MODES.items()), "leaving": bool(now.leaving),
        "trouble": TROUBLE.get(now.trouble, ""), "group": now.people > 2, "said": [_spoken_words(r) for r in said],
        "open": [{"id": r["id"], "text": r["text"], "to": r["source_to"]} for r in open_], "intro": intro(now._me if now.has(call_id) else profile.Profile()),
    }  # fmt: skip


def setup_view(conn: sqlite3.Connection, me: Profile) -> dict[str, Any]:
    """What the page needs before a call: the parts, the sign-in, the first try, and how the last call ended."""
    there, last = parts(), db.one(conn, "SELECT j.*, coalesce(b.name,'') AS brand FROM joins j JOIN calls c ON c.id=j.call_id LEFT JOIN brands b ON b.id=c.brand_id WHERE j.left_at IS NOT NULL ORDER BY j.call_id DESC LIMIT 1")  # fmt: skip
    newest = bool(last) and last["call_id"] == db.scalar(conn, "SELECT max(id) FROM calls")
    got, inside = all(p["ok"] for p in there), signed(conn)
    return {
        "parts": there, "missing": [p["label"] for p in there if not p["ok"]], "got": got, "signed": inside, "folder": folder().is_dir(), "ready": got and inside,
        "tried": bool(db.scalar(conn, "SELECT 1 FROM joins WHERE intro_at IS NOT NULL")), "modes": list(MODES.items()), "intro": intro(me),
        "last": {"call": last["call_id"], "brand": last["brand"], "ok": last["state"] == "left" and last["why"] != "objection", "say": WHY.get(last["why"], ""),
                 "joined": bool(last["intro_at"]), "note": last["note"], "at": last["left_at"][:16].replace("T", " ")} if newest and last else None,
    }  # fmt: skip
