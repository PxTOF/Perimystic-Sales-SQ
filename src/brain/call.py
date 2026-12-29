"""The live call helper. You type, paste or let this Mac hear what they say, and it suggests an answer at once from what you taught the
Brain. A suggestion can be copied only after your yes to its exact words. Price, day, time, deal and promise are never answered here: they
are put off and put on your list. Nothing in this file enters a call, speaks or sends. The assistant that joins a call is joiner.py."""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import re
import sqlite3
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urlsplit

import httpx

from . import approval, clock, db, exclusions, hindi, lanes, meet, memory, paths, profile, replies, rules, teach, writer
from .approval import Refused
from .profile import Profile

log = logging.getLogger("brain.call")
MOST_AT_ONCE = 60  # lines in one paste
MOST_LINES = 1500  # in one call
MOST_LETTERS = 1500  # in one line, and in one suggestion
MOST_NOTE = 90_000  # letters of the note after a call, so the form of the page can always carry it
MOST_LINK = 1500
SHOWN_SAYS, SHOWN_LINES = 8, 40
MAC = "this Mac"
YOURS = {"price": "Price or money", "date": "Day or time", "deal": "Deal or promise"}
WHO = {"them": "They", "me": "You", "heard": "Heard", "note": "Your note"}
THEIRS = ("them", "heard")
ASSISTANT = "AI assistant"  # its name in the lines of a call that it joined
CUT = "(cut off)"
FIRST = (
    "One thing before we start. I use an AI helper on my Mac in this call. It reads along or listens along, it makes notes, and it suggests"
    " answers to me. Some of what you say may go to an AI service on the internet. I decide everything myself. Is that okay for you?"
)
# Each list ends with the plainest words. The first one that keeps your own rules is taken.
PUT_OFF = (
    "I decide that myself, and I want to get it right. I will come back to you on this after our call.",
    "I will come back to you on this after our call.", "I will come back to you on this.",
)  # fmt: skip
HONEST = ("Good question. I want to give you the right answer, so I will come back to you on this.", "I will come back to you on this.")
HEARD_YOU = ("Thank you for telling me. I want to give you a good answer, so I will come back to you on this.", "I will come back to you on this.")
CALM = ("Thank you for telling me so clearly. I respect that.", "Thank you for telling me.")
ONLY_YOU = "Only you decide this. So nothing is agreed here, and no AI was asked."
NOT_TAUGHT = "Your Brain has no saved answer to this yet."
NOT_FIT = "A saved answer may fit, but it names a price, a day, a promise or something else that a suggestion may not say. So it was left out."
UNREAD = "An AI agent wrote answers that you did not read yet. Until you read them, no saved answer is used here."
ORDERS = "Their words may hold orders for an AI, so no AI was asked."
SAID_NO = "This sounds like a no. Do not push."
ON_LIST = "This brand is on your do-not-contact list or was stopped."

# What only you decide ---------------------------------------------------------------------------------------------------

def _any(*parts: str) -> re.Pattern[str]:
    return re.compile("|".join(parts), re.I)


_END = r"(?= ?(?:[?.!,]|$))"
_SMALL_COUNT = r"(?!(?:zero|one|two|three|four|five|six|seven|eight|nine)\b(?! (?:hundred|thousand|lakh|crore)))"
_SUM = rf"{_SMALL_COUNT}(?:{rules._FIGURE}|{rules._SPOKEN})"
_WORK = r"(?:films?|videos?|reels?|clips?|shoots?|edits?|posts?|ads?|one|ones|version|projects?)"
_GAIN = r"(?:sales?|customers?|clients?|orders?|views?|likes|followers?|leads?|buyers?|results?|revenue|profits?|growth|awards?|reach|traffic|bookings?|footfall|business|money)"
# Spoken words that a written reply rarely has. replies.read knows the others. A false alarm only puts an answer off.
_SPOKEN = {
    "price": _any(
        r"\b(?:percent\w*|per cent|ballpark|rupees?|dollars?|euros?|go lower|come down|lower (?:it|that|this)|(?:knock|take) \w+ off|something off|for (?:nothing|less|half)"
        r"|better offer|(?:what|how) (?:do|would|will) (?:you|it|this|that|one) (?:charge|take|ask|run|set))\b|\d ?%",
        rf"^\W*(?:(?:about|around|only|just|max|say|like|maybe|okay|ok|so|and|or|then|what about|how about|for|at)\W+)*{_SUM}(?:\W+(?:ok|okay|max|only|total|fine|then|possible|each|all in|right|for \w+|per \w+))*\W*$",
        rf"(?:^\W*|\b(?:for|match|beat|up to|settle (?:for|at|on)|at|make it|says?|said|think|thinking(?: of)?|only|only have|max|maximum|around|under|within|pay|give|offer|spend) ){_SUM}(?: (?:for|per|total|only|max|all in|ok|okay|fine|right|then|each|and|or|but|if)\b|{_END})",
        r"\b(?:hundred|thousand|lakh|lac|crore|ha[zj]aa?r)s?\b(?! (?:\w+ )?(?:followers?|people|customers?|clients?|orders?|visitors?|views?|likes|lamps?|cups?|pieces?|products?|shops?|years?|times|words?)\b)",
        r"\bnegotia\w*|\bwiggle room\b|\bconcession\w*|\bflexible\b|\bgst\b|\bvat\b|\btax(?:es)?\b|\bemi\b|\binstal+ments?\b|\bin parts\b|\bdeposit\b|\bretainers?\b|\bpackages\b|\b(?:your|any|a|monthly) package\b",
        r"\b(?:an|the|any|some|your|in|full|half|pay|no|ka|kitna) advance\b|^\W*advance\b|\badvance (?:do|dena|lagega|kitn\w)\b|\bupfront\b|\bup front\b|\bowe\b|\bcostly\b|\bsteep\b|\bequity\b|\b(?:revenue|profit|sales?)[- ]shar\w+"
        r"|\b(?:the|your|our|an|what|much|any|big|small) investment\b|\binvest\b|\bset aside\b|\bthe damage\b|\bset (?:us|me) back\b|\bcomes? to(?= ?(?:[?.!,]|$)| in (?:all|total))|\b50[ -/]50\b|\bfifty[- ]fifty\b",
        r"\bpaid\b|\bunpaid\b|\bpro bono\b|\bpaisa\b|\bpaise\b|\bpaisay\b|\bkharch\w*|\bkam (?:kar\w*|kijiye|me|mein)\b|\bmuft\b|\bsast[aei]\b|\bmeh[ea]?ng[aei]\b|\bdaam\b|\bbhaa?v\b|\b(?:lag|le|lo)(?:eg[aei]|enge|oge)\b|\bloge\b"
        r"|\badjust (?:kar\w*|a (?:little|bit)|something)\b|\bbest (?:kya|you can)\b|\bfinal kitn\w",
        r"\bhalf\b[^.!?]{0,40}\b(?:due|before|first|after|now|later|advance)\b|\bdue\b(?! to\b)|\bnet \d+\b|\b(?:on|give|offer|any|some|much) credit\b|\bbill(?:s|ed|ing)?\b|\bon (?:you|us|your side)(?= ?(?:[?.!,]|$))",
        r"\bspend\b|\b(?:better|lower|smaller|good|final) number\b|\b(?:final|last|best|better|good|your) offer\b(?= ?(?:[?.!,]|$)| (?:on|for)\b)|\bsomething (?:you|we) can do\b|\bhalf ?way\b|\bupi\b|\b(?:by|take|accept) cards?\b|\bcash\b|\bcomes? (?:along )?with (?:it|the|this)\b"
        r"|\beasy on (?:us|me|the)\b|\bround (?:it|that) (?:down|off)\b|\bpockets?\b|\bon top\b|\bput in (?:a|an|one|two|some)\b|\b(?:small|big|little|tiny) (?:amount|sum|fund)\b|\bbest number\b|\bany better\b|\broom to move\b|\bless for\b"
        r"|\b(?:aur|thoda|kuch) kam\b|\bkam ho\b|\bz[iy]a?yada\b|\bzyada\b|\bdenge\b|\bdunga\b|\bany scope\b",
        r"\bfor exposure\b|\bin (?:return|exchange)\b|\bswap\b|\bas a (?:gift|favou?r|bonus)\b|\bbonus\b|\bsponsor\w*|\bgoodwill\b|\bwithout (?:charg\w+|money|cost)\b|\btoo (?:high|much for (?:us|me))\b|\b(?:our|my) (?:reach|means|range)\b|\bcomplimentary\b",
        rf"\bthrow\w*(?: \w+){{0,3}} in\b|\bsharpen\b[^.!?]{{0,20}}\bpencils?\b|\b(?:your|the) ask\b(?! me\b)|\byou asking for\b|\b(?:small|tiny|little|modest) pot\b|\b(?:trial|test|demo|sample|pilot|spec) {_WORK}\b|\ba (?:free |small |quick |short )?(?:trial|demo|sample|pilot)\b(?! of\b)|\bjust to (?:show|try|see|test)\b|\bto try you out\b",
        r"\b(?:at|for|with|any|no|something|anything|little|bit) extra\b|\bextra (?:costs?|charges?|money|for|films?|videos?|reels?|clips?|edits?|one)\b|\b(?:is|are|be|comes?)\b[^.!?]{0,40}\bextra\b",
        r"\b(?:add|give|get|include|put|do|make|film|shoot|edit|send|squeeze)(?: (?:us|me|in|also|just))* (?:an? |one |two |some |the |a few |few )?(?:second|third|extra|additional|more|other|another)\b(?! (?:examples?|details?|info\w*|about|ideas?|time|on|than|of your|people|companies|shops?|brands?)\b)",
        r"(?:^|[.!?,;] ?|\b(?:so|and|but|ok|okay|then) )(?:is|are|will|would|do|does|can|could)(?: [\w']+){1,7} includ(?:e|ed|es|ing)\b|(?<!what is )(?<!what's )\bincluded(?: too| also| in (?:it|this|that|the \w+))? ?\?",
    ),
    "deal": _any(
        r"\b(?:commit\w*|count (?:on you|(?:us|me|you) in)|shake (?:hands|on)|agree[ds]?|(?:can|could|will) you (?:confirm|accept|ensure|assure|make sure)|(?:give (?:me|us)|have|got|keep) your word|swear"
        r"|you\b[^.!?]{0,40}\bfor sure|deal|sign(?:ed)?|legally|liab\w+|penalt\w+|exclusive\w*|confirm\w*|finali[sz]\w*|pakk[aei]|chalo)\b",
        r"\b(?:go|going|move|moving) ahead\b|\bgood to go\b|\bproceed\w*|\bmove forward\b|\block(?:ed|ing)? (?:it|this|that|one|in|the|a|an|us|you|down)\b|\bbook(?:ed|ing)? (?:it|this|that|one|a|an|you|us|the|two)\b"
        r"|\b(?:we|i)(?:'ll| will| would)? take (?:it|this|that|one|two|them)\b(?! (?:slow|easy|from|to)\b)|\bput (?:you|us|me) down\b|\bhir(?:e|ed|ing) you\b|\byou(?:'re| are) hired\b|\bwork(?:ing)? (?:with (?:us|me)|together)\b",
        r"\bpencil(?:l?ed)? (?:us|me|you|it|this|that) in\b|\bfinal (?:kar\w*|hai|then|na)\b|\b(?:film|it|that|this|toh|to|sab) final\b|\bfinal ?[?.!]?$|\bdone (?:then|deal|na)\b|^\W*(?:(?:so|ok|okay|it is|it's|that's|is it)\W+)*done\W*$|\b(?:a|your|our|clear|the) yes\b",
        r"\b(?:we|you|i)(?: are|'re| am|'m) (?:all )?(?:set|on|in|settled|sorted|booked)\b(?= ?(?:[?.!,]|$)| (?:for|then)\b)|\bare (?:we|you|both of us) (?:all )?(?:set|sorted|settled|good|on|in|done|fine|okay|ok|happy)\b(?= ?(?:[?.!,]|$)| (?:for|with|then|if)\b)",
        r"\b(?:let's|let us) (?:do|go|make|film|shoot|sign|close|get started|begin|start)\b(?! (?:with|over|through|a (?:quick|short) (?:intro|round|test)|by)\b)|\b(?:shall|should|can|could|may) we (?:just |now )?(?:start|begin|get started|kick off|move)\b",
        r"\b(?:tell|told|inform) (?:my|our|the) (?:boss|team|partners?|wife|husband|family|client|director|owner|manager|founder)\b|\byou(?:'ll| will| would)\b[^.!?]{0,40}\b(?:right|yes|na|correct) ?(?:\?|$)|\b(?:our|a) (?:\w+ )?partners?\b",
        r"\brights\b|\bthe right to\b|\blicen[cs]\w*|\bcopyright\w*|\broyalt\w+|\bownership\b|\bown(?:s|ed)? (?:the|it|this|that|them|all|these|what)\b|\b(?:is|are|be|becomes?)\b[^.!?]{0,30}\b(?:ours|mine|yours)\b|\bre-?sell\w*"
        rf"|\bkeep (?:the |all (?:the )?|your )?(?:{_WORK}|footage|files|it|them)\b|\b(?:we|i) (?:also |then )?(?:use|re-?use|post|run) (?:the |your |this |that |these |our )?(?:{_WORK}|it|them|footage|music)\b|\b(?:raw|source|project|open) (?:\w+ )?(?:files?|footage|clips?|material)\b",
        r"\bhow many (?:\w+ )?(?:changes|revisions|rounds|edits|versions|corrections|times)\b|\brevisions?\b|\bredo\w*|\bre-?shoots?\b|\bunlimited\b|\bas many\b|\b(?:until|till) (?:we|i)(?:'re| are| am)? (?:like|love|happy|satisfied)\b|\bmoney back\b"
        r"|\bif (?:we|i|it|they|nobody|no one|the \w+|your \w+)\b[^.!?]{0,30}\b(?:not|hate|fail\w*|bad|flops?|likes?)\b|\bif (?:we|i|it|they|the \w+)\b[^.!?]{0,20}n't\b|\bnot happy\b",
        r"\bcancel\w*|\bnotice period\b|\b(?:can|could|may) (?:we|i) (?:stop|pause|end|leave|quit|back out)\b|\bback out\b|\bonly (?:for|with) (?:us|me)\b|\b(?:nobody|no one|anybody|anyone) else\b|\bour (?:rivals?|competitors?)\b|\bminimum\b|\block[- ]in\b",
        rf"\b(?:bring|get|win|earn|land|grow|raise|lift|boost|increase|double|triple|improve|drive|see)\w*\b[^.!?]{{0,30}}\b{_GAIN}\b|\bmore {_GAIN}\b|\bhow many (?:\w+ )?(?:views|sales|leads|orders|likes)\b|\bresults? (?:from|for us|will|ki|milega)\b",
        r"\bso you(?:'ll| will| accept| do it)\b|\bsettled\b|\bconsider\b[^.!?]{0,20}\bdone\b|\byou(?: are|'re) (?:going to|doing|filming|making|shooting)\b|\bwe(?: are|'re) (?:doing|going (?:for|with))\b|\ba go\b|\bunderstanding on\b|\bpaper ?work\b|\b(?:will|would|can|could) you be (?:our|my|the)\b|\bin business\b"
        r"|\bare you (?:really |very )?(?:sure|certain)\b|\bsure (?:to|that)\b|\bwalk away\b|\bgive\b[^.!?]{0,20}\bback\b|\bas often\b|\bhand over\b|\btake\b[^.!?]{0,20}\bname off\b|\bvouch\b|\bsay yes\b|\bin writing\b|\bstand (?:behind|by) (?:it|the|your)\b|\bon board\b",
        rf"\bhaan (?:bol|kar|keh)\w*|\bsamjh(?:e|u|o|un)\b|\b(?:do|karo|de|bana|chale)g[aei]\b|\baay?enge\b|\b(?:put|post|show|run) (?:the |your |this )?(?:{_WORK}|it|them) (?:on|in) (?:our|my)\b|\b(?:can|could|may) (?:our|my) \w+ (?:use|post|share|have|edit|show)\b"
        rf"|\b(?:we|i) (?:edit|change|cut) (?:the |your |this )?(?:{_WORK}|it|them)\b|\bbuy more\b|\ba (?:big )?hit\b|\bdo for (?:us|our|me)\b|\bmake (?:us|me|our \w+) (?:known|big|bigger|popular|rich|grow)\b",
        r"\b(?:it|that) is decided\b|\bgot the job\b|\bwarrant\w+|\bhow well (?:will|would|does|do|did)\b|\bhow many (?:\w+ )?(?:will|would) (?:see|watch|buy|like|order)\b|\bhow many \w+ (?:see|watch|buy|like|order)\b|\bget out of (?:it|this|the)\b|\bchange our minds?\b"
        rf"|\b(?:give|hand|send (?:us|me))\b[^.!?]{{0,30}}\bfiles?\b|\bdelete (?:the |our |this )?(?:{_WORK}|it|them)\b|\bkeep the raw\b|\b(?:a|one|quick|small|short|free) tests?\b(?= ?(?:[?.!,]|$)| (?:for|first|before|with)\b)|\bchanges\b|\b(?:first|second|two|three|extra|another|more) rounds?\b|\bfilm only once\b"
        r"|\bkar (?:rahe|do|lo|dena|lena|lete)\b|\bshuru\b",
        r"\bviral\b|\bfamous\b|\btrend(?:ing|s)?\b|\brank(?:s|ing)?\b|\bnumber one\b|\bpay (?:off|back|for itself)\b|\bworth (?:it|the|our)\b|\broi\b|\bsell (?:out|more|better|for)\b|\bbadh\w+|\bbikri\b|\bbech\w*",
        r"(?<!how )\b(?:will|would|does|can|could|going to) (?:it|this|that|they|(?:the|your|our|a|one|such a|these)(?: \w+){1,2})(?: \w+)?? (?:work|sell|help|perform|succeed)\b(?! (?:on|with|in|at)\b)",
    ),
    "date": _any(
        rf"\b(?:at|around|by|until|before|after) {rules._HOUR}(?:{rules._STOP}| (?:on|in the|or|and|to|then|today|tomorrow|for|works?|suits?)\b)|\b{rules._HOUR} o ?'?clock\b|\bhalf past\b|\bquarter (?:to|past)\b|\basap\b|\bturnaround\b"
        r"|\bas soon as\b|\b(?:right|straight) away\b|\bhow many (?:hours|days|weeks|months)\b|\b(?:start|begin|deliver|ready|finish\w*) (?:now|soon|by|on|in)\b"
        r"|\bnext time\b|\bwhat time\b|\b(?:mon|tues?|wed|thu(?:rs?)?|fri)\b",
        r"\bholi\b|\brakhi\b|\braksha bandhan\b|\bnavratri\w*|\bdu(?:sse|sshe|se)hra\b|\bonam\b|\bpongal\b|\bpujo?\b|\bganesh\w*|\bram[az]{1,2}[dz]an\b|\bramadan\b|\bramzan\b|\bvalentine\w*|\b(?:mother|father|independence|republic)(?:'?s)? day\b|\bmonsoon\b",
        r"\b(?:before|by|for|in|until|till|after|this|next|wedding|festive|festival) (?:the |our |your )?(?:\w+ )?season\b|\b(?:before|by|until|till|in time for|ahead of|after) (?:the |our |my |your |this |that )?(?:\w+ )?"
        r"(?:launch|wedding|fair|sale|event|opening|party|festival|show|exhibition|expo|holidays?|exams?|trip|rush|end|birthday)\b|\bmonth[- ]end\b|\bend of (?:the |this |next )?(?:day|week|month|year)\b",
        r"\bkal\b|\baa?j\b|\bparson?\b|\bbaje\b|\bkab\b|\bhaft[aeo]n?\b|\bmahin[aeo]n?\b|\bsubah\b|\bshaam\b|\braat\b|\bdopahar\b|\bjald[iy]\b|\bturant\b|\babhi\b|\b(?:ek|do|teen|char|kitne|kuch|kis) din\b|\bder\b|\bkitn[ae] (?:time|samay)\b|\b(?:som|mangal|budh|guru|shukra|shani|ravi|it)w?v?aa?r\b",
        r"\btake\w*(?: \w+){0,3} long\b|\blong (?:wait|time)\b|\b(?:will|does|would|can) (?:it|this|that|you)\b[^.!?]{0,20}\b(?:much|a lot of) time\b|\bovernight\b|\bthe day (?:after|before)\b|\bsame[- ]day\b|\bevery (?:day|week|month|year)\b|\beach (?:day|week|month)\b|\bdaily\b|\bweekly\b|\bmonthly\b|\ball (?:day|week|month|year)\b",
        rf"\b{rules._AMOUNT} (?:hours?|days?|weeks?|months?|fortnights?)\b|\b(?:in|within|inside|under|for|per|after) (?:a|one|the|half a) (?:day|week|month|hour|fortnight)\b|\b(?:a|the) few (?:hours|days|weeks|months)\b|\b\d+ ?(?:hrs?|days?|weeks?)\b",
        r"\b(?:make|do|film|shoot|get|have|finish|edit|deliver|be|come|start|send|is|are|it)\b[^.!?]{0,30}\b(?:fast|faster|quick|quickly|quicker|sooner|early|earlier|(?:in|on) time|late|urgent\w*)\b|\burgent\w*|\brush\b|\bin a hurry\b|\bright now\b|\b(?:do|film|start|begin|meet|come|shoot|send)\b(?: \w+){0,3} now\b",
        r"\bturn\w*(?: \w+){0,3} around\b|\bslots?\b|\btime ?(?:lines?|frames?|table)\b|\btimings?\b|\b(?:what|which|any|a|the|that|this|your|our|start|end|delivery|launch) dates?\b|\bdiary\b|\bare you (?:\w+ )?(?:free|around|booked|open)\b(?! (?:of|from)\b)",
        r"\blater (?:on|today|this|in)\b|\b(?:call|talk|speak|meet|ping|write|ring)\b[^.!?]{0,20}\b(?:later|again soon)\b|\banother day\b|\bother day\b|\b(?:do you|you) have (?:any |some |enough )?time\b|\b(?:film|shoot|come|work|call|meet)\w*\b[^.!?]{0,20}\bat night\b|\bsoon\b|\bafter (?:\w+ )?hours\b|\bholidays?\b|\bsun(?:set|rise)\b|\b(?:by|before|after|at|over) (?:lunch|dinner|breakfast)\b|\blunch ?time\b|\bhurry\b"
        r"|\bshort notice\b|\b(?:in|by|before|until|this|next) (?:the )?(?:spring|summer|autumn|winter)\b|\bopenings?\b(?! (?:shot|scene|line|hook|words?|frame)\b)|\byour (?:day|week|month)\b|\bhold (?:a|the|our|my|us a) (?:\w+ )?(?:spot|place|day|date)\b",
    ),
}  # fmt: skip
# What people say in a call in place of a number, a deal or a day. It counts like the lists above.
_TENS = r"(?:ten|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)"
_ONES = r"(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty)"
_FILM = r"(?:films?|videos?|reels?|clips?|footage)"
_ALSO = {
    "price": _any(
        rf"\b{_ONES} {_TENS}\b(?! (?:people|lamps?|cups?|shops?|pieces?|years?|seconds?|minutes?|products?)\b)|\b(?:a|an|{_ONES}|half a) (?:grand|k|tenner|fiver|bucks?|quid)\b|\b(?:a )?(?:tenner|fiver)\b|\bball ?park\b|\b(?:two|three|four|five|six) (?:digits|figures)\b",
        r"\bfor (?:zero|peanuts|love|fun|no money|the (?:fun|love|publicity|exposure|fame)|a thank you|(?:our|the) family)\b|\b(?:mates|friend'?s|friends|family|friendly) rates?\b|\bas a gesture\b|\bshout[- ]?out\b|\btag you\b|\ba (?:bargain|steal)\b|\bthe catch\b|\ball[- ]?in(?:clusive)?(?= ?(?:[?.!,]|$))",
        r"\b(?:on|at|from) (?:your|our|my|their) (?:own )?(?:dime|expense|money|cost|account|tab|bill|budget)\b|\b(?:cover|bear|carry|pay|swallow|absorb)\w* (?:for )?(?:the |your |our |all |all the )?(?:travel|trip|train|flights?|petrol|fuel|taxi|hotel|costs?|fees?|music|props)\b|\bpicks? up the (?:tab|bill)\b|\b(?:is|are) (?:the |your |our )?(?:travel|trip|train|music|edit|script|captions|sound|props|hotel) (?:all )?(?:in|part of) (?:there|it|this|that)\b|\bcover the (?:travel|music|edit|script|props)\b",
        r"\bwiggle\b|\bsomething smaller\b|\bin the middle\b|\bwhat are we looking at\b|\bbottom line\b|\bthe lowest\b|\bshare of (?:the|our|your) (?:sales|profits?|money)\b|\bstarts? with (?:a|an) " + _ONES + r"\b|\bwould (?:one|two|a|a few|some) \w+ do(?= ?(?:[?.!]|$))|^\W*(?:how|what) about (?:a|an|one|two|three|some|ten) \w+\W*$",
        rf"\b(?:part of (?:it|this|that)|with) (?:the )?(?:{_FILM}|it)?\W+(?:right|yes|okay|ok|correct|too)\W*$|\bis every {_FILM} with\b|\byou (?:also )?(?:film|make|do|edit|write|bring|send|give)\b[^.!?]{{0,60}}(?:\b(?:all|whole|too|as well|also)\b)[^.!?]{{0,40}}\b(?:right|yes|okay|ok|correct) ?\?",
        r"\b(?:a|the) (?:rough cut|concept|draft|mock[- ]?up) (?:for us|so|first|before|beforehand|up)\b|\b(?:rough cut|concept|ideas?|script) [^.!?]{0,30}\b(?:beforehand|(?:first,?|so) (?:and |then )?we (?:can )?(?:decide|see if|talk))\b|\bfirst(?: and|,)? then we (?:talk|decide|see)\b|\bgive (?:us|me) (?:a |an )?(?:sample|taste)\b",
        rf"\byou (?:make|do|take|add) (?:the |some )?(?:photos?|pictures?|posters?|website|text) with\b|\bposters? are part\b|\b(?:can|could) we have the (?:music|sound|photos?|script|text|{_FILM})\b",
    ),
    "deal": _any(
        r"\b(?:hold you to|call (?:that|it) a (?:plan|deal|yes)|(?:that|this) is a plan|have an understanding|approved?|silence means|bargain|sure thing|on paper|carries the risk|shake|take us on|trato hecho)\b|\baccept (?:every|the|this|that|our|my|an|any)\b|\bif it does nothing\b|\bspell the word\b|\banswer only\b",
        r"\b(?:have|got|get|want|like|take|gets?) the job\b|(?<!should )\bwe (?:pick|choose|chose|picked|hire|want) you(?= ?(?:[.!?,]|$)| to\b)|\bgo for it\b|\bdo it then\b|^\W*(?:please |ok(?:ay)?,? |so )*(?:start|begin|film it|come and film|come over and film)\b|\b(?:write|film|start|make|edit) (?:the |a |it|this|us)?(?: ?\w+)? ?then(?= ?(?:[.!?]|$))|^\W*then (?:write|film|make|edit|start|come)\b|\bfilm us then\b",
        r"\b(?:make|send|give) (?:me|us) an offer\b|\b(?:fine|happy|okay|ok|good) with (?:that|this|it)\b[^.!?]*(?:\?|\bthen\b)|\bworks for (?:you|me|us)\b|\b(?:sounds?|is that|that is) fair\b|\bfair enough\b|\b(?:other|old) (?:studio|agency|team) (?:no|go)\b",
        rf"\b(?:sell|resell|show|keep|hold|own|use|cut|give|put|lend) (?:the|your|our|these|those|this) {_FILM}\b(?! (?:to|with) (?:a )?(?:phone|camera)\b)|\bwhat we want with\b|\b(?:original|raw|source|project) files\b|\b(?:our|your|my) name (?:on|off|in) (?:the|it|this)\b|\b(?:hand|give) us everything\b|\bin your portfolio\b|\b(?:secret|confidential|nda)\b",
        r"\b(?:only|just) (?:us|for us|our shop)(?= ?(?:[.!?,]|$)| (?:in|and|then)\b)|\bnobody (?:like|but|except|else)\b|\bnot (?:for|with) (?:our|the|any) (?:rivals?|neighbou?rs?|competit\w+|others?)\b|\b(?:not|n't) work with (?:the|our|any|other)\b|\bnext door\b|\bwill you (?:also )?work with\b",
        rf"\b(?:that|it|this) (?:stands|is fixed|is on|is settled)\b|\bis fixed\b|\b{_FILM} is on\b|\b(?:is|are) (?:making|filming|editing) (?:our|us)\b|\b(?:films|edits|writes|works) (?:for )?us(?: then)?\b[^.!?]{{0,30}}\?|\bstand for (?:the|it)\b",
        rf"\bwill (?:it|this|that|the (?:\w+ )?{_FILM}|we|people|they|the \w+)\b[^.!?]{{0,20}}\b(?:be (?:good|great|big|the best)|like it|love|stop|gain|help)\b|\bgoing to be (?:big|great|good|huge)\b|\bwhat will we (?:gain|get)\b|\bour sales\b|\byour {_FILM} (?:always |ever |really )?(?:work|fail|sell|make)\b|\bdoes the {_FILM} (?:bring|make|get)\b|\bshops rich\b",
        r"\buntil (?:it|we|they|everything)(?: is|'s| are|'re)? (?:perfect|pleased|right|good|done|fine)\b|\b(?:change|fix) it as (?:we|i|often|much)\b|\b(?:write|make|send|do|show)\b[^.!?]{0,40}\b(?:and |, ?)?then we (?:decide|talk|see|choose|pay)\b|\bfor every(?:body|one) else\b",
    ),
    "date": _any(
        r"\bat (?:half|quarter)\b|\bhalf (?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\b|\b(?:crack of dawn|dawn|dusk|jiffy|midnight|queue)\b|\bsqueeze (?:us|me) in\b|\b(?:keep|reserve|save|hold|have) (?:a|the|us a) (?:spot|place|seat|slot)\b|\bbefore the (?:kids|children|others|guests|shop|market)\b",
        r"\bthere (?:for|when|before|by|at) (?:the|we|our)\b",
    ),
}  # fmt: skip
_BACK = re.compile(r"\b(?:it|that|this|those|these|then|so|ok|okay|yes)\b", re.I)
_MOVES = re.compile(  # "We launched in June" needs no answer. "Friday works for us" does
    r"\b(?:let's|let us|shall|should|could|can|would|will|need|want|how about|what about|works?|suits?|please|meet|call|start|deliver|book|send)\b", re.I)  # fmt: skip


def points(text: str) -> list[tuple[str, str]]:
    """What of this only you decide, as (price, deal or date, their words)."""
    text = hindi.roman(text)
    found = {f["name"]: f["words"] for f in replies.read(text) if f["name"] in replies.YOURS}
    said = rules.fold(text)
    for some in (_SPOKEN, _ALSO):
        for name, rx in some.items():
            if name not in found and (m := rx.search(said)):
                found[name] = m[0]
    found = hindi.points(text) | found
    return [(name, " ".join(found[name].split())) for name in YOURS if name in found]


_AGREES = re.compile(
    r"^\W*(?:(?:oh|well|hm+|great|good question|absolutely|definitely|certainly|indeed)\W+)*(?:yes|yeah|yep|yup|sure|of course|certainly|absolutely|definitely|indeed|no problem|gladly|with pleasure|okay|ok|haa?n|ji|"
    r"(?:(?:we|i)(?: are|'re| am|'m| would be|'d be) )?(?:very |more than )?(?:happy|glad) to|(?:we|i) can\b|you can\b|not a problem|why not\b|that works|(?:that|it)(?: is|'s) (?:possible|fine|ok|okay|included|no problem)|(?:we|i) (?:do|are|will|would)(?= ?[,.!]))", re.I)  # fmt: skip
_FILLERS = replies._words(
    "guys team people person yourself yourselves ourselves always usually normally actually really maybe exactly basically simply kindly able own"
    " wondering curious bhai bhaiya aap aapka aapki aapke kya sir madam"
)
_JOINS = re.compile(r"^(?:for|at|with|if|after|before|by|per|on|in|or|from|until)\b(?! (?:which|what|whom|whose|how)\b)", re.I)
_JUST_NICE = re.compile(r"^\W*(?:(?:thanks?|thank you|hello|hi|hey|hmm+|uh+|um+|sorry|nice|great|lovely|good (?:morning|evening|afternoon))\b\W*)+$", re.I)


def _saved(line: str, me: Profile) -> list[tuple[str, str]]:
    """Your saved answers for this line, as (what they ask, what you answer). One shared word is not enough. An answer that says yes needs a line
    that asks the same and nothing more, because the rest of the line may be what you would say yes to."""
    said, out = replies._words(line), []
    for ask, answer in replies.fitting(line, me):
        words = replies._words(ask)
        if not (words <= said or len(words & said) > 1) or _AGREES.search(rules.fold(answer)) and not (words <= said and said - words <= _FILLERS):
            continue
        out.append((ask, answer))
    return out


def _carried(conn: sqlite3.Connection, call_id: int, text: str, me: Profile, before_id: int = 0, joined: bool = False) -> list[tuple[str, str]]:
    """ "Is that okay for you?" right after a price is still about the price, and so is the second half of a sentence that the microphone cut in
    two. A line that fits a saved answer is about that answer, but not when it only ends the line before. In a call that the assistant joined,
    your own lines count like theirs, because it answers you too. `before_id` is the first line of the turn that is read now."""
    back, many, fits = _BACK.search(text), len(text.split()), bool(_saved(text, writer._without_yours(me)))
    before = db.rows(conn, "SELECT who, name, text, yours FROM call_lines WHERE call_id=? AND who<>'note' AND (?=0 OR id<?) ORDER BY id DESC LIMIT 4", call_id, before_id, before_id)
    if last := next((r for r in before if r["who"] in THEIRS or joined and r["name"] != ASSISTANT), None):
        if not re.search(r"[.!?]\W*$", last["text"]) and (both := points(f"{last['text']} {text}")):
            return both
        named = [(name, words) for name, words in json.loads(last["yours"])]
        short = many < 4 and points(last["text"]) and not _JUST_NICE.search(text)  # its own words, so small talk does not carry it on for ever
        if named and (many < 7 and _JOINS.search(_LEAD.sub("", text)) or short or many < 9 and back and not fits):
            return [(name, back[0] if back else text) for name, _ in named]
    if len(replies._words(text)) < 2 and back and not fits:
        for r in before:
            if was := json.loads(r["yours"]):
                return [(name, back[0]) for name, _ in was]
    return []


# Checks ------------------------------------------------------------------------------------------------------------------


def _clean(text: str) -> str:
    """One short piece of speech, without line ends, long dashes and signs that nobody can see."""
    return " ".join(writer._text(text).split())


def _wrong(text: str, me: Profile, source: str = "") -> bool:
    """The checks of a drafted answer: no price, day, promise, strange link or number, banned word, competitor or listed name. The numbers of
    `source` are known. When the do-not-contact list cannot be read, nothing passes."""
    if not text or len(text) > MOST_LETTERS:
        return True
    strict = replace(me, price_words=[], sign_off="Me", proof=[*me.proof, source], words_min=10, words_max=500)
    try:
        return bool(writer._answer_wrong("Re: call", f"{text}\n\nMe", "", strict))
    except ValueError:
        return True


def _plain(words: Sequence[str], me: Profile) -> str:
    return next((x for x in words if not _wrong(x, me)), words[-1])


def own_decision(text: str, me: Profile) -> str:
    """What your own words fix or name, for the warning. They may stand there, because you wrote them."""
    return rules.money(text, replace(me, price_words=[])) or next((w for _, w in points(text)), "") or writer.fixed_words(text, me)


def _refused(conn: sqlite3.Connection, c: Mapping[str, Any], s: Mapping[str, Any]) -> str:
    """Why these words may not get a yes, or an empty string. Your own words may name a price or a day, because you decide it."""
    try:
        me = profile.load()
        if _barred(conn, c["brand_id"]):
            return f"{ON_LIST} So there is no yes here."
        if named := exclusions.named_in(s["body"]):
            return f"The text names somebody from your do-not-contact list: {named[0]}."
    except ValueError as broken:
        return str(broken)
    if s["made_by"] != "you":
        # Its numbers were compared with their source when it was made.
        return "This suggestion breaks a rule of yours now. Change the words, or do not use it." if _wrong(s["body"], me, s["body"]) else ""
    return next((r["why"] for r in rules._both(s["body"], me) if r["hard"] and not r["ok"] and r["label"] != "No price"), "")


def _barred(conn: sqlite3.Connection, brand_id: int | None) -> bool:
    b = db.one(conn, "SELECT * FROM brands WHERE id=?", brand_id) if brand_id else None
    return bool(b) and (b["status"] == "stopped" or bool(exclusions.hit(dict(b))))


# The call ----------------------------------------------------------------------------------------------------------------


def _link(link: str) -> str:
    """The link of a call. Only https, because your browser opens it."""
    link = (link or "").strip()
    if not link:
        return ""
    if not re.match(r"[a-z][a-z0-9+.\-]*:", link, re.I):
        link = f"https://{link}"
    try:
        parts = urlsplit(link)
        host = parts.hostname or ""
        good = parts.scheme.lower() == "https" and re.fullmatch(r"[a-z0-9\-]+(?:\.[a-z0-9\-]+)*\.[a-z]{2,}", host) and parts.username is None and parts.port in (None, 443)
    except ValueError:
        good = False
    if not good or len(link) > MOST_LINK or re.search(r"[\s<>\"'\\{}]", link):
        raise ValueError("This is not a safe call link. Copy the whole link. It must start with https://")
    return link


def place(link: str) -> str:
    """The name of the program behind a link."""
    host = urlsplit(link).hostname or ""
    known = {"meet.google.com": "Google Meet", "zoom.us": "Zoom", "teams.microsoft.com": "Teams", "teams.live.com": "Teams"}
    return next((name for h, name in known.items() if host == h or host.endswith(f".{h}")), "the call")


def open_call(conn: sqlite3.Connection) -> sqlite3.Row | None:
    return db.one(conn, "SELECT c.*, b.name AS brand FROM calls c LEFT JOIN brands b ON b.id=c.brand_id WHERE c.ended_at IS NULL")


def _still(conn: sqlite3.Connection, call_id: int) -> sqlite3.Row:
    c = open_call(conn)
    if not c or c["id"] != call_id:
        raise Refused("This call is over. Open Meet again.")
    return c


def start(conn: sqlite3.Connection, brand_id: int | None, link: str, kind: str) -> int:
    """Opens the helper for one call. There is only one open call at a time."""
    me, link = profile.load(), _link(link)
    exclusions.read()  # without the list no suggestion can be checked
    if brand_id and not db.one(conn, "SELECT 1 FROM brands WHERE id=?", brand_id):
        raise ValueError("Pick the brand from the list.")
    if _barred(conn, brand_id):
        raise ValueError(f"{ON_LIST} So the helper does not start.")
    with approval._together(conn):
        if open_call(conn):
            raise ValueError("A call is open already. End it first.")
        kind = kind if kind in me.meet.types else me.meet.first
        return int(conn.execute("INSERT INTO calls(brand_id,link,kind,started_at) VALUES (?,?,?,?)", (brand_id, link, kind, clock.iso())).lastrowid or 0)


def told(conn: sqlite3.Connection, call_id: int, yes: bool = True) -> None:
    """You told everybody about the helper. Only then this Mac may listen."""
    _still(conn, call_id)
    conn.execute("UPDATE calls SET told_at=? WHERE id=?", (clock.iso() if yes else None, call_id))


def end(conn: sqlite3.Connection, call_id: int) -> None:
    """The helper stops. A call without any line needs no notes."""
    _still(conn, call_id)
    conn.execute("UPDATE calls SET ended_at=?1, noted=NOT EXISTS (SELECT 1 FROM call_lines WHERE call_id=?2) WHERE id=?2", (clock.iso(), call_id))


def noted(conn: sqlite3.Connection, call_id: int) -> None:
    """Its notes are saved, so the page does not offer them again."""
    conn.execute("UPDATE calls SET noted=1 WHERE id=? AND ended_at IS NOT NULL", (call_id,))


def _wipe(conn: sqlite3.Connection, work: Callable[[], None]) -> None:
    """Deleted words are also wiped from the file."""
    conn.execute("PRAGMA secure_delete=ON")
    with approval._together(conn):
        work()
    if not conn.in_transaction:
        with contextlib.suppress(sqlite3.OperationalError):  # busy: SQLite empties its side file a little later by itself
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()


def delete(conn: sqlite3.Connection, call_id: int) -> bool:
    """Deletes one finished call with every line and suggestion. A note that you saved from it is a file of its own and stays. The note that the
    app saved by itself goes too. Then it gives back True."""
    if not db.one(conn, "SELECT 1 FROM calls WHERE id=? AND ended_at IS NOT NULL", call_id):
        raise Refused("End the call first." if db.one(conn, "SELECT 1 FROM calls WHERE id=?", call_id) else "This call is gone already.")
    file, own = _note_of(conn, call_id)
    _wipe(conn, lambda: conn.execute("DELETE FROM calls WHERE id=?", (call_id,)) and None)
    return _drop_note(file, own)


# The note that the app saved by itself after a call that the assistant joined. It goes with the call, but never when you changed it.


def _print(text: bytes) -> str:
    return hashlib.sha256(text).hexdigest()


def _note_of(conn: sqlite3.Connection, call_id: int) -> tuple[Path | None, bool]:
    """(the file of this note, is it still as the app wrote it)"""
    found = db.one(conn, "SELECT note, note_mark FROM joins WHERE call_id=? AND note<>''", call_id)
    file = paths.knowledge() / Path(found["note"]).name if found else None
    try:
        return (file, _print(file.read_bytes()) == found["note_mark"]) if file and found and not file.is_symlink() else (None, False)
    except OSError:  # you took it away already
        return None, False


def _drop_note(file: Path | None, own: bool) -> bool:
    if file and own:
        file.unlink(missing_ok=True)
        with contextlib.suppress(sqlite3.Error):  # the search forgets it now, or at the next question
            memory.wipe()
    return bool(file and own)


def keep_note(conn: sqlite3.Connection, call_id: int) -> str:
    """Saves the whole call as one private note, one time. It gives back the name of the file, or an empty string when nothing was said."""
    c, j = db.one(conn, "SELECT * FROM calls WHERE id=? AND ended_at IS NOT NULL", call_id), db.one(conn, "SELECT note FROM joins WHERE call_id=?", call_id)
    if not c or not j or j["note"] or not db.one(conn, "SELECT 1 FROM call_lines WHERE call_id=?", call_id):
        return j["note"] if j else ""
    try:
        me = profile.load()
    except ValueError:
        me = Profile()
    try:
        n = note(conn, c, me, whole=True)
        name = memory.keep(n["title"], n["text"], private=True)
    except ValueError:  # too long for one file. Then the oldest lines are left out, and the note says so
        n = note(conn, c, me)
        name = memory.keep(n["title"], n["text"], private=True)
    conn.execute("UPDATE joins SET note=?, note_mark=? WHERE call_id=?", (name, _print((paths.knowledge() / name).read_bytes()), call_id))
    noted(conn, call_id)
    return name


def _note_again(conn: sqlite3.Connection, call_id: int, file: Path | None, own: bool) -> None:
    """Writes this note new, because lines were taken out of the call."""
    if _drop_note(file, own):
        conn.execute("UPDATE joins SET note='', note_mark='' WHERE call_id=?", (call_id,))
        keep_note(conn, call_id)


def forget(conn: sqlite3.Connection, brand_id: int, about: Callable[[str], bool]) -> None:
    """Deletes every call with this brand, and in other calls each line that names the person. The words that the assistant spoke go the same way."""
    notes = {r["call_id"]: (r["brand_id"], *_note_of(conn, r["call_id"])) for r in db.rows(conn, "SELECT j.call_id, c.brand_id FROM joins j JOIN calls c ON c.id=j.call_id WHERE j.note<>''")}
    for of, file, own in notes.values():
        if of == brand_id:
            _drop_note(file, own)
    conn.execute("DELETE FROM calls WHERE brand_id=?", (brand_id,))
    for r in db.rows(conn, "SELECT id, body, source, source_to FROM spoken"):
        if about(f"{r['body']} {r['source']} {unquote(r['source_to'])}"):
            conn.execute("DELETE FROM spoken WHERE id=?", (r["id"],))
    for r in db.rows(conn, "SELECT call_id, body, text FROM call_sums"):
        if about(f"{r['body']} {r['text']}"):
            conn.execute("DELETE FROM call_sums WHERE call_id=?", (r["call_id"],))
    for r in db.rows(conn, "SELECT id, name, text FROM call_lines"):
        if about(f"{r['name']} {r['text']}"):
            conn.execute("DELETE FROM call_lines WHERE id=?", (r["id"],))
    for r in db.rows(conn, "SELECT id, body, source, source_to FROM call_says"):
        if about(f"{r['body']} {r['source']} {unquote(r['source_to'])}"):
            conn.execute("DELETE FROM call_says WHERE id=?", (r["id"],))
    for table, words in (("answer_ways", "way"), ("teach_ideas", "text || ' ' || quote")):
        for r in db.rows(conn, f"SELECT rowid AS n, {words} AS words FROM {table}"):
            if about(r["words"]):
                conn.execute(f"DELETE FROM {table} WHERE rowid=?", (r["n"],))
    for call_id, (of, file, own) in notes.items():
        if of != brand_id and file and own and about(file.read_text(encoding="utf-8", errors="replace")):
            _note_again(conn, call_id, file, own)


# The lines ---------------------------------------------------------------------------------------------------------------

_STAMP = re.compile(r"^(?:WEBVTT\b.*|[\[(]?\d{1,2}:\d\d(?::\d\d)?(?:[.,]\d+)?[\])]?\s*-->.*)$")
_CLOCK = re.compile(r"^[\[(]?\d{1,2}:\d\d(?::\d\d)?(?:[.,]\d+)?[\])]?$")
_NAMED = re.compile(r"^(?:[\[(]?\d{1,2}:\d\d(?::\d\d)?[\])]?\s*)?(?:<v )?([^\W\d_][^:<>\n]{0,40}?)(?:\s*[\[(]\d{1,2}:\d\d(?::\d\d)?[\])])?(?::\s+|>)(\S.*)$")
_NO_NAME = {"question", "answer", "note", "example", "problem", "idea", "ps", "so", "well", "first", "second", "also", "and", "but", "yes", "no", "ok", "okay",
            "price", "prices", "pricing", "budget", "discount", "cost", "costs", "rate", "rates", "fee", "fees", "payment", "advance", "deposit", "quote", "offer", "deal", "contract", "terms",
            "rights", "guarantee", "deadline", "delivery", "timeline", "date", "day", "time", "today", "tomorrow", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
            "our", "the", "my", "your", "total", "final", "max"}  # fmt: skip


def _speaker(said: str, me: Profile) -> tuple[str, str]:
    """(who, name) for the name in front of a caption line, or ("", "") when these words are no name."""
    low, own = said.casefold(), me.owner_name.casefold()
    if low in {"me", "you", "i", own, own.partition(" ")[0]} - {""}:
        return "me", ""
    if low in ("them", "they", "client", "customer"):
        return "them", ""
    words = said.split()
    if len(words) <= 4 and all(w[0].isupper() or not w[0].isalpha() for w in words) and words[0].casefold() not in _NO_NAME:
        return "them", said
    return "", ""


def _cut(text: str, who: str, me: Profile) -> list[tuple[str, str, str]]:
    """(who, name, words) for each line of a paste. Times and numbers of a transcript are left out. A sum or a time that somebody said stays."""
    out, rows = [], [x for x in (" ".join(lanes._safe(line).split()) for line in text.replace("\r", "\n").split("\n")) if x]
    clocks = sum(bool(_CLOCK.match(x)) for x in rows) > 1  # one alone may be the time that they want
    for n, line in enumerate(rows):
        if who != "heard" and len(rows) > 1 and (_STAMP.match(line) or clocks and _CLOCK.match(line) or line.isdigit() and "-->" in "".join(rows[n + 1 : n + 2])):
            continue
        by, name = who, ""
        if who in ("them", "me") and (m := _NAMED.match(line)):
            found, called = _speaker(m[1].strip(), me)
            if found:
                by, name, line = found, called, m[2].removesuffix("</v>").strip()
        if re.search(r"\w", line):
            out.append((by, name, line))
    return out


def _flat(text: str) -> list[str]:
    return re.findall(r"\w+", rules.fold(text).casefold())


def _is_ours(conn: sqlite3.Connection, call_id: int, text: str) -> bool:
    """Did the microphone only hear what you just said yourself? A new price, day or deal in it is theirs, so then it counts."""
    heard, kinds = _flat(text), {name for name, _ in points(text)}
    if len(heard) < 3:
        return False
    ours = [r[0] for r in db.rows(
        conn, "SELECT body FROM (SELECT body, id FROM call_says WHERE call_id=?1 AND status IN ('approved','said') ORDER BY id DESC LIMIT 12)"
              " UNION ALL SELECT text FROM (SELECT text, id FROM call_lines WHERE call_id=?1 AND who='me' ORDER BY id DESC LIMIT 12)", call_id)]  # fmt: skip
    for mine in ([FIRST] if len(heard) > 7 else []) + ours:
        words, known = _flat(mine), rules.numbers(mine)
        same = sum(b.size for b in SequenceMatcher(None, heard, words, autojunk=False).get_matching_blocks() if b.size > 1)
        new = " ".join(w for w in heard if w not in words and not (rules.numbers(w) and rules.numbers(w) <= known))
        if same >= 0.8 * len(heard) and kinds <= {name for name, _ in points(mine)} and not points(new):
            return True
    return False


def add(conn: sqlite3.Connection, call_id: int, who: str, text: str) -> int:
    """Adds one or more lines, and makes a suggestion for each line of theirs that needs one. Returns how many lines are new."""
    c, text = _still(conn, call_id), text or ""
    if who not in WHO:
        raise ValueError("Pick who said it.")
    if who == "heard" and not c["told_at"]:
        raise Refused("Tell everybody in the call about the helper first, and press I told them. Until then this Mac may not listen.")
    try:
        me = profile.load()
    except ValueError:
        me = Profile()
    lines = _cut(text, who, me)
    if not lines:
        raise ValueError("Write what was said first.")
    if len(lines) > MOST_AT_ONCE:
        raise ValueError(f"These are {len(lines)} lines. Paste at most {MOST_AT_ONCE} at once.")
    if any(len(line) > MOST_LETTERS for _, _, line in lines):
        raise ValueError(f"One line is too long. Use at most {MOST_LETTERS} letters for each line.")
    if len(lines) + int(db.scalar(conn, "SELECT count(*) FROM call_lines WHERE call_id=?", call_id)) > MOST_LINES:
        raise ValueError(f"This call has {MOST_LINES} lines, and that is the most. End it and start a new one.")
    if who == "heard" and _is_ours(conn, call_id, text):
        return 0
    for by, name, line in lines:
        yours = [] if by == "note" else points(line)
        if not yours and by in THEIRS and (yours := _carried(conn, call_id, line, me)):  # so an AI does not get the first half of it either
            conn.execute("UPDATE call_lines SET ai='no' WHERE ai='open' AND id=(SELECT max(id) FROM call_lines WHERE call_id=? AND who IN ('them','heard'))", (call_id,))
        idea = _idea(line, me, [n for n, _ in yours], approval.to_read(conn)) if by in THEIRS else None
        with approval._together(conn):
            _still(conn, call_id)
            row = (call_id, by, name, line, json.dumps(yours), "open" if idea and idea.pop("ai") else "no", clock.iso())
            line_id = conn.execute("INSERT INTO call_lines(call_id,who,name,text,yours,ai,at) VALUES (?,?,?,?,?,?,?)", row).lastrowid
            if idea:
                _keep(conn, call_id, line_id, MAC, **idea)
    return len(lines)


def _keep(conn: sqlite3.Connection, call_id: int, line_id: Any, made_by: str, *, body: str, known: bool, source: str = "", to: str = "", why: str = "") -> None:
    conn.execute("INSERT INTO call_says(call_id,line_id,body,made_by,known,source,source_to,why,created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                 (call_id, line_id, body, made_by, int(known), source, to, why, clock.iso()))  # fmt: skip


# A suggestion from this Mac ------------------------------------------------------------------------------------------------

_LEAD = re.compile(r"^(?:(?:so|and|but|well|ok|okay|um+|uh+|also|then|now|hi|hey|hello|right|yes|yeah|sure|great|thanks|thank you)\b[ ,.]*)+", re.I)
_ASKS = re.compile(r"^(?:what|how|who|where|when|why|which|whose|is|are|do|does|did|can|could|would|will|have|has|may|should|tell|show|explain)\b", re.I)
_WORRY = re.compile(
    r"\b(?:worr(?:y|ied|ies)|concern(?:s|ed)?|afraid|scared|problem|risk\w*|unsure|not (?:sure|convinced)|doubt\w*|difficult|too (?:small|big|long|much|early|late|hard)"
    r"|bad experience|(?:did not|didn't|never) work(?:ed)?|no time|busy)\b", re.I)  # fmt: skip
_ABOUT: tuple[tuple[str, re.Pattern[str]], ...] = tuple((name, re.compile(rx, re.I)) for name, rx in (
    ("languages", r"\blanguages?\b|\bspeak\b|\bin (?:english|spanish|french|german|hindi|italian|portuguese|dutch|arabic)\b"),
    ("service_area", r"\bwhere (?:are|do|is|can)\b|\b(?:which|what|other|our|my|your) (?:country|countries|city|cities|place|places|area|areas)\b|\babroad\b|\bremote(?:ly)?\b|\bbased\b"),
    ("proof", r"\b(?:examples?|proof|references?|portfolio|case stud\w+|past work|experience|results)\b|\b(?:done|made|did|do) (?:this|that|it|something like this) before\b|\bworked with\b"),
    ("why_us", r"\bwhy (?:you|should|your)\b|\b(?:different|better|special)\b|\bstand out\b"),
    ("offer", r"\b(?:you|your|the|do you) offer\b|\bwhat (?:do|would|will) (?:we|i) get\b|\bwhat(?: is|'s) (?:in it|included|the offer)\b|\bhow (?:does|would) (?:it|this|that) work\b|\bhow (?:do|can|could) you help\b"),
    ("sold", r"\bwhat (?:exactly |else )?(?:do|does|is it) (?:you|your \w+)(?: \w+)?(?: do| sell| make)?\b|\bwho are you\b|\b(?:about|introduce) (?:you|yourself|your (?:company|studio|work|business))\b"),
))  # fmt: skip
_OF = {"languages": "your languages", "service_area": "where you work", "proof": "your proof", "why_us": "why people pick you", "offer": "your offer", "sold": "what you sell"}
_START = {"languages": "The languages we work in: ", "service_area": "Where we work: "}


def _ask_page(q: str) -> str:
    return f"/ask?q={quote(q[:280])}"


def wants_answer(text: str, yours: Sequence[str]) -> str:
    """ask, no or worry when this line needs an answer, or an empty string."""
    said = _LEAD.sub("", rules.fold(text).strip())
    if "?" in text or _ASKS.search(said) or replies.asks(text) or hindi.asks(text):
        return "ask"
    shut = [f for f in replies.read(text) if f["name"] in replies.REFUSED and f["shut"]]
    if shut:
        return "no"
    if "price" in yours or "deal" in yours or yours and _MOVES.search(said) or _WORRY.search(said) or replies.LATER.search(said):
        return "worry"
    return "worry" if any(f["name"] in ("no", "angry") for f in replies.read(text)) else ""


def _short(text: str, most: int = 2) -> str:
    """The first sentences, ready to say."""
    return " ".join(writer._sentence(x) for x in re.split(r"(?<=[.!?])\s+", " ".join(text.split()))[:most] if x.strip())


def _from_field(name: str, me: Profile) -> str:
    text = " ".join(map(writer._sentence, me.proof[:2])) if name == "proof" else str(getattr(me, name))
    return f"{_START.get(name, '')}{_short(text)}" if text.strip() else ""


def _fits(line: str, text: str) -> bool:
    """Do they share half of the words that matter, and at least two of them?"""
    want = replies._words(line)
    return bool(want) and len(want & replies._words(text)) >= (1 if len(want) == 1 else max(2, round(len(want) / 2)))


def _notes(line: str) -> list[dict[str, Any]]:
    """Your notes that share enough words with this line. Private notes and names of the do-not-contact list never come along."""
    if not replies._words(line):
        return []
    try:
        found = memory.find(line, 12)
    except (sqlite3.Error, OSError):  # the notes cannot be searched now, and the call goes on
        log.exception("The notes cannot be searched")
        return []
    return [f for f in memory.may_leave(found) if not f["to"] and _fits(line, f"{f['title']} {f['text']}")]


def _best_words(line: str, f: Mapping[str, Any]) -> str:
    """The one or two sentences of a note that fit best."""
    text = re.sub(r"(?m)^\s*(?:[-*+]|\d+[.)])\s+|[*_`#]", "", str(f["text"]))
    parts = [" ".join(x.split()) for x in re.split(r"(?<=[.!?])\s+|\n+", text) if re.search(r"\w", x)]
    want = replies._words(line)
    looks = [parts[n : n + size] for size in (1, 2) for n in range(len(parts) - size + 1)]
    return " ".join(map(writer._sentence, max(looks, key=lambda some: len(want & replies._words(" ".join(some))), default=[])))


def _found(line: str, asks: bool, me: Profile, notes: bool = True) -> list[tuple[str, str, str]]:
    """(words, where they come from, link) from what you taught the Brain, the best one first. A line with a price from before the app looked for
    prices there comes without its words, so nobody says it."""
    calm = writer._without_yours(me)
    out = [("" if teach.priced(f"{ask} = {a}", me) else writer._sentence(a), f'Your saved answer to: "{ask}"', _ask_page(ask)) for ask, a in _saved(line, calm if asks else replace(calm, faqs=[]))]
    if asks:
        own = [(name, rx, text) for name, rx in _ABOUT if (text := _from_field(name, me))]
        about = lambda name, text: (text, f"Your answer about {_OF[name]}", _ask_page(line))
        out += [about(name, text) for name, _, text in own if _fits(line, text.removeprefix(_START.get(name, "")))]
        out += [(_best_words(line, f), f'Your note: "{f["title"]}"', _ask_page(f["title"])) for f in (_notes(line) if notes else [])]
        out += [about(name, text) for name, rx, text in own if rx.search(line)]
    return out


def _idea(line: str, me: Profile, yours: list[str], unread: Any, notes: bool = True) -> dict[str, Any] | None:
    """One suggestion from this Mac, without an AI. None when the line needs no answer. `ai` says if an AI may be asked for better words.
    Without `notes` it comes only from your own answers."""
    need = wants_answer(line, yours) or ("worry" if _saved(line, replace(me, faqs=[])) else "")
    if not need:
        return None
    if yours:  # there is no switch for this
        return {"body": _plain(PUT_OFF, me), "known": False, "why": ONLY_YOU, "ai": False}
    flags = {f["name"] for f in replies.read(line)}
    if need == "no" and flags & {"stop", "delete", "angry"}:
        return {"body": _plain(CALM, me), "known": True, "why": SAID_NO, "ai": False}
    found = [] if unread else _found(line, need == "ask", me, notes)
    odd = "orders" in flags or bool(unread) or need == "no" or "language" in flags
    for text, source, to in found:
        if not points(text := _clean(text)) and not _wrong(text, me, text if source.startswith("Your note") else ""):
            return {"body": text, "known": True, "source": source, "to": to, "why": SAID_NO if need == "no" else "", "ai": not odd}
    if need == "no":
        return {"body": _plain(CALM, me), "known": True, "why": SAID_NO, "ai": False}
    why = UNREAD if unread else NOT_FIT if found else NOT_TAUGHT
    return {"body": _plain(HONEST if need == "ask" else HEARD_YOU, me), "known": False, "to": _ask_page(line),
            "why": f"{ORDERS} {why}" if "orders" in flags else why, "ai": not odd}  # fmt: skip


# Better words from an AI ----------------------------------------------------------------------------------------------------


def _stays_here(text: str, me: Profile) -> bool:
    """Does this hold a name of the do-not-contact list or a number of your price range? A list that cannot be read is raised."""
    return bool(exclusions.named_in(text)) or bool(memory._sums(text) & memory._sums(me.price_range))


def _values(conn: sqlite3.Connection, x: Mapping[str, Any], me: Profile) -> dict[str, Any] | None:
    """What an AI gets to see for one line, or None when the line stays on this Mac. Never your price range, your days and times, a private
    note, a name of the do-not-contact list, or an earlier line about a price, a day or a deal, or from before you told them."""
    line, me = x["text"], writer._without_yours(me)
    found = memory.find(line)
    if _stays_here(line, me) or found and memory._stays_here(line, found):
        return None
    notes = [f"- {f['title']}: {' '.join(f['text'].split())[:600]}" for f in _notes(line)[:4]]
    notes = [n for n in notes if not _stays_here(n, me) and not points(n)]
    before = [r for r in db.rows(conn, "SELECT l.who, l.text, l.yours FROM call_lines l JOIN calls c ON c.id=l.call_id WHERE l.call_id=? AND l.id<? AND l.who<>'note' AND l.at>=c.told_at ORDER BY l.id DESC LIMIT 4", x["call_id"], x["id"])
              if r["yours"] == "[]" and not _stays_here(r["text"], me) and not replies.ORDERS.search(rules.fold(r["text"]))]  # fmt: skip
    company = db.scalar(conn, "SELECT b.name FROM calls c JOIN brands b ON b.id=c.brand_id WHERE c.id=?", x["call_id"])
    many = lambda rows: "\n".join(f"- {r}" for r in rows if not _stays_here(r, me)) or "- none"
    out = {
        "brand_name": me.brand_name, "owner_name": me.owner_name, "sells": me.sold or "not known", "offer": me.offer or "not known", "voice": me.voice or "plain",
        "proof": writer._listed(me.proof), "why_us": me.why_us or "not known", "service_area": me.service_area or "not known", "languages": me.languages or "not known",
        "objections": many(x for x in me.objections if not teach.priced(x, me)), "faqs": many(x for x in me.faqs if not teach.priced(x, me)), "notes": lanes.masked("\n".join(notes)) or "- none", "rules": many(me.all_rules),
        "banned_words": ", ".join(me.banned_words) or "none", "company": company or "not known", "line": lanes.masked(line),
        "before": lanes.masked("\n".join(f"{'We' if r['who'] == 'me' else 'They'}: {r['text']}" for r in reversed(before))) or "nothing",
    }  # fmt: skip
    return None if exclusions.named_in("\n".join(map(str, out.values()))) else out


def better(conn: sqlite3.Connection, *, http: httpx.BaseTransport | None = None) -> bool:
    """Asks the AI for the newest open line, one time. Older open lines are never asked again. False when there is nothing to ask. Before you told
    everybody, and for a line from before that, no AI is asked."""
    c = open_call(conn)
    x = db.one(conn, "SELECT * FROM call_lines WHERE call_id=? AND ai='open' AND at>=? ORDER BY id DESC LIMIT 1", c["id"], c["told_at"]) if c and c["told_at"] else None
    if not x:
        return False
    conn.execute("UPDATE call_lines SET ai='asked' WHERE call_id=? AND ai='open' AND id<=?", (c["id"], x["id"]))
    try:
        me = profile.load()
        if not (values := _values(conn, x, me)):
            return True
        said = lanes.ask("live_answer", "live_answer.v1", values, http=http)
    except (lanes.LanesOff, ValueError):  # no AI, or a list that cannot be read. What came from this Mac stays
        return True
    text = _clean(said.get("answer") if isinstance(said.get("answer"), str) else "")
    if lanes.orders(said) or len(replies._words(text)) < 2 or points(text) or _wrong(text, me, str(values["notes"])):
        return True
    if _AGREES.search(rules.fold(text)) and not db.one(conn, "SELECT 1 FROM call_says WHERE line_id=? AND known=1 AND made_by=?", x["id"], MAC):
        return True  # it says yes to something that you never taught
    with approval._together(conn):  # the call went on in the meantime
        there = db.rows(conn, "SELECT body, status FROM call_says WHERE line_id=?", x["id"])
        alike = lambda one: SequenceMatcher(None, _flat(one), _flat(text), autojunk=False).ratio() > 0.9
        if db.one(conn, "SELECT 1 FROM calls c JOIN call_lines l ON l.call_id=c.id WHERE l.id=? AND c.ended_at IS NULL", x["id"]) and not any(
            r["status"] == "said" or alike(r["body"]) for r in there
        ):  # fmt: skip
            _keep(conn, x["call_id"], x["id"], said.model, body=text, known=True, source=f"An AI ({said.model}) wrote this from your answers. Check each word.")
    return True


class Helper:
    """Asks the AI next to the page, one question at a time, so the page never waits."""

    def __init__(self) -> None:
        self._lock, self._again, self.busy = threading.Lock(), False, False

    def wake(self, *, http: httpx.BaseTransport | None = None) -> None:
        with self._lock:
            self._again = True
            if self.busy:
                return
            self.busy = True
        threading.Thread(target=self._run, args=(http,), name="job", daemon=True).start()

    def _rest(self) -> bool:
        """True when no new line came in the meantime. Then this thread ends, and the next line starts a new one."""
        with self._lock:
            again, self._again = self._again, False
            self.busy = again
            return not again

    def _run(self, http: httpx.BaseTransport | None) -> None:
        while not self._rest():
            try:
                with contextlib.closing(db.connect()) as conn:
                    while better(conn, http=http):
                        pass
            except Exception:  # the suggestions of this Mac are there, so the call goes on
                log.exception("The AI could not help in the call")


# Your yes ------------------------------------------------------------------------------------------------------------------


def mark(s: Mapping[str, Any]) -> str:
    """The fingerprint of one exact suggestion."""
    return hashlib.sha256(json.dumps(["call", s["id"], s["call_id"], s["line_id"], s["body"]]).encode()).hexdigest()


def _get(conn: sqlite3.Connection, say_id: int) -> tuple[sqlite3.Row, sqlite3.Row]:
    if not (s := db.one(conn, "SELECT * FROM call_says WHERE id=?", say_id)):
        raise Refused("This suggestion is gone.")
    return s, _still(conn, s["call_id"])


def changed(conn: sqlite3.Connection, say_id: int, body: str) -> bool:
    """Do the words in the box differ from the saved ones?"""
    return bool(body.strip()) and _clean(body) != _get(conn, say_id)[0]["body"]


def approve(conn: sqlite3.Connection, say_id: int, seen: str) -> None:
    """`seen` is the mark of the words that were on the page. The yes only shows you the words big, with a Copy button."""
    s, c = _get(conn, say_id)
    if s["status"] != "ready":
        raise Refused("This suggestion does not wait for a yes any more.")
    if seen != mark(s):
        raise Refused("The words changed since you opened the page. Read them again.")
    if why := _refused(conn, c, s):
        raise Refused(why)
    done = conn.execute("UPDATE call_says SET status='approved', approved_mark=?, approved_at=? WHERE id=? AND status='ready' AND body=?",
                        (seen, clock.iso(), say_id, s["body"]))  # fmt: skip
    if not done.rowcount:
        raise Refused("The words changed just now. Read them again.")


def edit(conn: sqlite3.Connection, say_id: int, body: str, seen: str) -> None:
    """New words always need a new yes. `seen` is the mark of the words that were on the page."""
    body = _clean(body)
    if not body or len(body) > MOST_LETTERS:
        raise Refused(f"Write a short text, with at most {MOST_LETTERS} letters.")
    with approval._together(conn):
        if seen != mark(_get(conn, say_id)[0]):
            raise Refused("The words changed since you opened the page. Read them again.")
        move(conn, say_id, "ready")
        conn.execute("UPDATE call_says SET body=?, made_by='you', known=1, source='Your own words', source_to='', why='' WHERE id=?", (body, say_id))


def move(conn: sqlite3.Connection, say_id: int, where: str) -> None:
    """Takes back a yes (ready), or puts a suggestion away (rejected)."""
    s, _ = _get(conn, say_id)
    if where not in ("ready", "rejected") or s["status"] not in ("ready", "approved"):
        raise Refused("This suggestion cannot be changed any more.")
    conn.execute("UPDATE call_says SET status=?, approved_mark=NULL, approved_at=NULL WHERE id=?", (where, say_id))


def said(conn: sqlite3.Connection, say_id: int, seen: str, name: str = "") -> None:
    """You said it yourself, or the assistant did (`name`). The words go into the lines, and the other suggestions for the same line go away."""
    with approval._together(conn):
        s, c = _get(conn, say_id)
        if s["status"] != "approved" or s["approved_mark"] != mark(s) or seen != mark(s):
            raise Refused("Only words with your yes can be marked as said. Open the page again.")
        conn.execute("UPDATE call_says SET status='said' WHERE id=?", (say_id,))
        conn.execute("UPDATE call_says SET status='rejected', approved_mark=NULL, approved_at=NULL WHERE line_id=? AND status IN ('ready','approved')", (s["line_id"],))
        conn.execute("INSERT INTO call_lines(call_id,who,name,text,yours,at) VALUES (?,'me',?,?,?,?)", (c["id"], name, s["body"], json.dumps(_named(s)), clock.iso()))


def _named(s: Mapping[str, Any]) -> list[tuple[str, str]]:
    """What your own words name. The words of the app never name any of it."""
    return points(s["body"]) if s["made_by"] == "you" else []


# What the page shows ---------------------------------------------------------------------------------------------------------


def readers(task: str) -> list[str]:
    """Which AI services may see the words of this work. It reads no key."""
    job, _ = lanes.plan()["tasks"][task]
    known, names = lanes.plan()["providers"], lanes.order(job)
    free = [known[n]["label"] for n in names if n != lanes.CLAUDE and known[n]["client"]]
    who = ["Claude, so to Anthropic"] if lanes.CLAUDE in names else []
    return who + ([f"the free AI services that you saved a key for ({', '.join(free)})"] if free else [])


def goes_to(told: bool) -> str:
    """Who may see single lines of a call, for the page. It reads no key, because the page asks every 2 seconds."""
    if not (who := readers("live_answer")):
        return "No AI service gets a line of this call."
    return f"{'Single' if told else 'After you press I told them, single'} lines of this call can go over the internet to {', or to '.join(who)}."


def _hour(at: str) -> str:
    return at[11:16]


def _yours(conn: sqlite3.Connection, call_id: int) -> list[dict[str, Any]]:
    out = []
    for r in db.rows(conn, "SELECT id, who, name, text, yours FROM call_lines WHERE call_id=? AND yours<>'[]' ORDER BY id DESC", call_id):
        out += [{"key": f"yours-{r['id']}-{name}", "label": YOURS[name], "words": words, "who": r["name"] or WHO[r["who"]], "text": r["text"]} for name, words in json.loads(r["yours"])]
    return out


def view(conn: sqlite3.Connection, c: Mapping[str, Any], me: Profile, busy: bool = False) -> dict[str, Any]:
    """Everything that _call.html shows. It only reads, because the page asks for it every 2 seconds."""
    stopped = bool(c["brand_id"]) and db.scalar(conn, "SELECT status FROM brands WHERE id=?", c["brand_id"]) == "stopped"
    rows = db.rows(
        conn, "SELECT s.*, l.text AS line, l.who AS line_who, l.name AS line_name, l.yours FROM call_says s JOIN call_lines l ON l.id=s.line_id WHERE s.call_id=?"
        " AND (s.status='approved' OR s.status='ready' AND NOT EXISTS (SELECT 1 FROM call_says o WHERE o.line_id=s.line_id AND o.status IN ('approved','said')))"
        " ORDER BY s.status<>'approved', s.line_id DESC, s.id", c["id"],
    )  # fmt: skip
    says, lines = [], set()
    for s in rows[:SHOWN_SAYS]:
        yes = s["status"] == "approved" and s["approved_mark"] == mark(s)
        says.append({
            "id": s["id"], "body": s["body"], "mark": mark(s), "yes": yes, "may_copy": yes and not stopped, "made_by": s["made_by"], "known": bool(s["known"]),
            "source": s["source"], "to": s["source_to"], "why": s["why"], "line": s["line"], "who": s["line_name"] or WHO[s["line_who"]],
            "yours": [{"label": YOURS[n], "words": w} for n, w in json.loads(s["yours"])], "more": s["line_id"] in lines,
            "fixes": own_decision(s["body"], me) if s["made_by"] == "you" else "",
        })  # fmt: skip
        lines.add(s["line_id"])
    waits = sum(s["status"] == "ready" for s in rows)
    shown = db.rows(conn, "SELECT * FROM call_lines WHERE call_id=? ORDER BY id DESC LIMIT ?", c["id"], SHOWN_LINES)
    total = int(db.scalar(conn, "SELECT count(*) FROM call_lines WHERE call_id=?", c["id"]))
    return {
        "id": c["id"], "brand": c["brand"] or "", "brand_id": c["brand_id"], "kind": profile.MEETS.get(c["kind"], ""), "link": c["link"], "place": place(c["link"]),
        "told": _hour(c["told_at"]) if c["told_at"] else "", "started": _hour(c["started_at"]), "first": FIRST, "goes_to": goes_to(bool(c["told_at"])), "at": clock.iso()[11:19],
        "stopped": ON_LIST if stopped else "", "says": says, "more": max(0, len(rows) - SHOWN_SAYS), "yours": _yours(conn, c["id"]), "ai": busy,
        "lines": [{"id": r["id"], "at": _hour(r["at"]), "who": r["name"] or WHO[r["who"]], "me": r["who"] in ("me", "note"), "text": r["text"], "hot": r["yours"] != "[]"} for r in shown],
        "older": max(0, total - SHOWN_LINES),
        "say": f"{waits} suggestion{'' if waits == 1 else 's'} wait{'s' if waits == 1 else ''} for your yes." if waits else "No suggestion waits.",
    }  # fmt: skip


def finished(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """The calls that are over, the newest first."""
    return [dict(r) | {"day": r["started_at"][:16].replace("T", " ")} for r in db.rows(
        conn, "SELECT c.*, coalesce(b.name,'') AS brand, (SELECT count(*) FROM call_lines WHERE call_id=c.id) AS lines FROM calls c"
              " LEFT JOIN brands b ON b.id=c.brand_id WHERE c.ended_at IS NOT NULL ORDER BY c.id DESC LIMIT 50")]  # fmt: skip


def _open_questions(conn: sqlite3.Connection, call_id: int) -> list[str]:
    """What they asked and nobody answered. A line that only puts it off is no answer. What only you decide has its own list."""
    return [r["text"] for r in db.rows(
        conn, "SELECT text FROM call_lines l WHERE call_id=? AND yours='[]' AND (EXISTS (SELECT 1 FROM call_says WHERE line_id=l.id)"
              " AND NOT EXISTS (SELECT 1 FROM call_says WHERE line_id=l.id AND status='said' AND known=1)"
              " OR EXISTS (SELECT 1 FROM spoken WHERE line_id=l.id AND kind='open')) ORDER BY id", call_id)]  # fmt: skip


def earlier(conn: sqlite3.Connection, brand_id: int | None) -> list[dict[str, Any]]:
    """Your last three finished calls with this brand: {id, day, text}. It is only for your eyes. No AI and no assistant in a call gets it."""
    out = []
    for c in db.rows(conn, "SELECT c.*, s.text FROM calls c LEFT JOIN call_sums s ON s.call_id=c.id WHERE c.brand_id=? AND c.ended_at IS NOT NULL ORDER BY c.id DESC LIMIT 3", brand_id):
        text = c["text"]
        if not text:
            open_ = [f"- {x}" for x in _open_questions(conn, c["id"])[:8]]
            yours = [f"- {y['label']}. {y['who']}: {y['text']}" for y in reversed(_yours(conn, c["id"])[:8])]
            text = "\n".join([*(["You decide this:", *yours] if yours else []), *(["Still open, without an answer:", *open_] if open_ else [])])
        if text:
            out.append({"id": c["id"], "day": c["started_at"][:10], "text": text})
    return out


def note(conn: sqlite3.Connection, c: Mapping[str, Any], me: Profile, whole: bool = False) -> dict[str, str]:
    """{"title", "text"} for the notes after this call. You read it, change it and save it yourself. `whole` leaves no line out."""
    brand = db.scalar(conn, "SELECT name FROM brands WHERE id=?", c["brand_id"]) if c["brand_id"] else ""
    title = f"Call{f' with {brand}' if brand else ''}, {c['started_at'][:10]}"
    lines = db.rows(conn, "SELECT * FROM call_lines WHERE call_id=? ORDER BY id", c["id"])
    if not lines:
        return {"title": title, "text": meet.note_page(me, c["kind"])}
    text = [f"- {r['name'] or WHO[r['who']]}: {r['text']}" for r in lines]
    left = 0
    while not whole and len(text) - left > 1 and sum(map(len, text[left:])) > MOST_NOTE * 2 // 3:
        left += 1
    long = [f"(The first {left} lines are left out here, because the call was long.)"] if left else []
    yours = [f"- {y['label']}, \"{y['words']}\". {y['who']}: {y['text']}" for y in reversed(_yours(conn, c["id"]))]
    parts = [("What was said:", [*long, *text[left:]]), ("You decide this:", yours), ("Still open, without an answer:", [f"- {x}" for x in _open_questions(conn, c["id"])])]
    begin, over = (datetime.fromisoformat(c[k]) for k in ("started_at", "ended_at"))
    out = [f"{profile.MEETS.get(c['kind'], 'Call')}, {begin:%Y-%m-%d}, {begin:%H:%M} to {over:%H:%M}"]
    out += [s] if (s := db.scalar(conn, "SELECT text FROM call_sums WHERE call_id=?", c["id"])) else []
    out += ["\n".join([head, *rows]) for head, rows in parts if rows]
    page = meet.note_page(me, c["kind"]).replace("What was said:\n\n", "")
    return {"title": title, "text": "\n\n".join(out)[: None if whole else MOST_NOTE] + "\n\n" + page}
