"""Which of your saved answers is the answer to exactly this line? The assistant in a call says a saved answer by itself, so here nothing is guessed.

They have to ask the same words in the same order, and nothing more. "Do you write the script, and is it free?" is not "Do you write the script?".
The helper beside a call may guess more, because you read its words first."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence

from . import call, hindi, memory, rules, writer
from .profile import Profile

# Words that change nothing. The second list counts when your answer says yes: "Do you film?" is not "Do you film us?".
_NOTHING = frozenset("a an the so and but well oh um uh hmm ah ok okay please kindly actually really basically sorry hi hello hey sir madam guys".split())
_NEARLY = frozenset("us me for to this that just usually normally".split())
_WHOLE = {"what's": "what is", "who's": "who is", "where's": "where is", "how's": "how is", "you're": "you are", "we're": "we are", "don't": "do not", "can't": "can not", "cannot": "can not", "i'm": "i am", "it's": "it is", "that's": "that is"}
_NICE = re.compile(r"^\W*(?:(?:ok|okay|so|and|well|great|good|nice|perfect|cool|alright|right|oh|yes|yeah|thanks|thank you(?: very much| so much)?|thanks a lot|hello|hi|hey|good (?:morning|evening|afternoon)|sorry|um+|uh+|hm+|i see|got it|understood)\b\W*)+$", re.I)


def _tokens(text: str, nearly: bool) -> list[str]:
    out = []
    for word in re.findall(rf"(?:[^\W_]|[{hindi.LETTERS}])+(?:'[^\W_]+)*", rules.fold(text).lower().replace("\u2019", "'")):
        for w in _WHOLE.get(word, word).split():
            if w not in _NOTHING and not (nearly and w in _NEARLY):
                out.append(w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w)
    return out


def the_question(line: str) -> str:
    """The line without a greeting or a thank you before it. When more than one sentence is left, all of them stay."""
    parts = [p for p in re.split(r"(?<=[.!?])\s+", line.strip()) if not _NICE.match(p)]
    return call._LEAD.sub("", " ".join(parts)) if parts else line


def _same_words(ask: str, said: str, nearly: bool) -> bool:
    want, got = _tokens(ask, nearly), _tokens(said, nearly)
    if len(want) > 3 and got[-2:] in (["for", "us"], ["for", "me"]) and want[-2:] != got[-2:]:
        got = got[:-2]  # "Do you write the script for us?" asks the same. "Do you film for us?" does not
    return bool(want) and (got == want or got[:2] == ["can", "you"] and ["do", "you", *got[2:]] == want)


_YOU = r"(?:you|your (?:company|studio|team|business|brand))"
_ABOUT: tuple[tuple[str, re.Pattern[str]], ...] = tuple((name, re.compile(rf"^(?:{rx})$")) for name, rx in (
    ("languages", rf"(?:in )?(?:what|which) languages? (?:do {_YOU} (?:speak|work in|work|know|use|offer)|can {_YOU} (?:speak|work in)|are you working in)|(?:do|can) (?:you|your team|your people) speak (?:english|spanish|french|german|hindi|italian|portuguese|dutch|arabic)"),
    ("service_area", rf"where (?:exactly )?(?:are {_YOU}|is {_YOU})(?: (?:based|located|from))?(?: exactly)?|where (?:exactly )?do {_YOU} (?:work|film|shoot|live|sit)|(?:what|which) (?:countries|cities|areas?|places|regions?) do {_YOU} (?:work in|cover|serve|film in)|(?:in )?(?:what|which) (?:country|city|area|region) (?:are|do) {_YOU}(?: (?:in|work in|work|based|based in))?"
        rf"|where is your (?:office|studio|shop|place|team)|what is your (?:location|area)|(?:are {_YOU}|is {_YOU}) (?:based|located) (?:in|near) [a-z]+(?: [a-z]+)?|do {_YOU} (?:also )?(?:work|film|shoot|travel) (?:abroad|online|remotely|everywhere|anywhere|outside (?!(?:[a-z]+ )?(?:hours?|times?|days?|scope|box|season|plan|brief)$)[a-z]+(?: [a-z]+)?|in other (?:cities|countries|places))"),
    ("proof", r"(?:do you have|have you got|are there|can you (?:show|give|tell) (?:us|me)|(?:can|could|may) (?:we|i) (?:see|look at)|show (?:us|me)) (?:any |some |an? |the |your )?(?:examples?|references?|portfolio|case studies|past work|old work|earlier work|proof|experience)(?: of (?:your|past) work)?|what experience do you have|(?:have you|did you) (?:done|do) (?:this|that|it|something like this) before|what have you (?:done|made)(?: before| so far)?"
        r"|what (?:kind|sort) of work have you done(?: before| so far)?|(?:who|what companies|which companies|what brands|which brands) have you worked (?:with|for)(?: before| so far)?"),
    ("why_us", rf"why (?:should (?:we|i|somebody|anybody) (?:pick|choose|take|work with) {_YOU}|{_YOU})|what makes {_YOU} (?:different|special|better|stand out)(?: from (?:the )?others)?|how are you different(?: from (?:the )?others)?"
        r"|what is (?:so )?(?:special|different) about you|what (?:sets|puts) you apart(?: from (?:the )?others)?|what do you do differently|why you and not (?:somebody|someone) else"),
    ("offer", r"what (?:exactly )?do you offer(?: exactly)?|how (?:do|can) you help(?: us| me)?(?: (?:small )?(?:shops|companies|brands|businesses))?|how does (?:it|this|that) work|what do (?:we|i) get|what services do you (?:have|offer|provide)|what are your services"),
    ("sold", rf"what (?:exactly )?(?:do {_YOU}|does {_YOU}) (?:exactly )?(?:do|sell|make)(?: exactly)?|(?:can you )?(?:tell (?:us|me) (?:something |more |a (?:bit|little) )?about|introduce) (?:you|yourself|your (?:company|studio|work|business|team))"
        r"|what is it (?:that )?you do(?: exactly)?|what (?:kind|sort) of (?:company|business|studio|agency) (?:are you|is this|is it)|what is your (?:company|business|studio) about"),
))  # fmt: skip


def answers(line: str, me: Profile, asks: bool, ways: Mapping[str, Sequence[str]] | None = None) -> list[tuple[str, str, str]]:
    """(words, where they come from, link) of your own answers to exactly this line. An answer to a worry also counts when nobody asks. `ways` are
    the other wordings that you saved for a question (ways.py). Each of them is compared as strictly as the question."""
    said, out, more = the_question(line), [], []
    for text in [*(me.faqs if asks else []), *me.objections]:
        ask, _, answer = (x.strip() for x in text.partition("="))
        if not ask or not answer:
            continue
        nearly = not call._AGREES.search(rules.fold(answer))
        exact = _same_words(ask, said, nearly)
        if exact or any(_same_words(one, said, nearly) for one in (ways or {}).get(memory._same(ask), ())):
            (out if exact else more).append((writer._sentence(answer), f'Your saved answer to: "{ask}"', call._ask_page(ask)))
    out += more  # the answer to exactly this question comes first
    if asks:
        whole = " ".join(w for x in re.findall(r"[^\W_]+(?:'[^\W_]+)*", rules.fold(said).lower()) for w in _WHOLE.get(x, x).split() if w not in ("so", "and", "actually", "really", "please", "guys", "the", "ok", "okay"))
        out += [(text, f"Your answer about {call._OF[name]}", call._ask_page(line)) for name, rx in _ABOUT if rx.match(whole) and (text := call._from_field(name, me))]
    return out
