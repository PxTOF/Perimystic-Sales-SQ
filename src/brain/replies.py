"""Reads what somebody wrote back, with code and without an AI. It raises a flag when you should not answer now, or when only you can
decide. In doubt it raises one. Nothing here writes an answer, sends anything or puts anybody on the do-not-contact list."""

from __future__ import annotations

import hashlib
import re
import sqlite3
from collections.abc import Iterable, Mapping, Sequence
from functools import lru_cache
from typing import Any

from . import approval, db, exclusions, rules
from .profile import Profile

MOST_ASKS = 8
MOST_READ = 6000  # letters of one message. A very long one would hold up the whole app
YOURS = ("price", "deal", "date")  # a draft agrees to none of them. It can say that you come back to them
_WRITE = r"(?:e-?mail|mail|write|contact|message|text|call|send|reach|approach|bother|disturb|follow[- ]up)(?:e?d|ing|ten)?"


def _any(*parts: str) -> re.Pattern[str]:
    return re.compile("|".join(parts), re.I | re.M)


# Hindi, in Latin letters and in its own. A vowel sign is no letter for a pattern, so these words are looked for as plain pieces. The dot below some
# letters is taken out of a text first, because half of the people leave it away. "Mat" and "band" are English words too, so a Hindi verb stands next to them.
_NAHI, _KARO = r"(?:nahi+n?|nahee|nhi)", r"(?:karo|kar do|kariye|kijiye|karna|karein|karen|kare|kar dijiye)"
_MAIL_HI = r"(?:e-?mails?|mails?|messages?|msgs?|dms?|contact|sampark|whatsapp|calls?|phone)"
_IN_HINDI = {
    "harmless": (
        rf"\bkyo?u?n? {_NAHI}\b|\b(?:baat|dikkat|problem|tension|shikayat) {_NAHI}\b(?! (?:kar|sun))",  # "why not" and "no problem"
        "क्यों नहीं?|(?:बात|दिक्कत|शिकायत) नहीं?(?! कर)",
    ),
    "stop": (
        rf"\b{_MAIL_HI}(?: \w+)? (?:mat|na) (?:bhej\w*|{_KARO}\b)|\b(?:send|share) (?:mat|na) {_KARO}\b|\bmat (?:bhej|likh)\w*",
        rf"\b(?:dobara|aage(?: se)?|phir se|kuch|aur) (?:\w+ )?na bhej\w*|\b(?:dobara|phir|fir|aage)(?: se)? (?:(?:message|mail|contact|call) )?mat\b|\bband {_KARO}\b",
        r"\b(?:list|suchi|soochi|number|e-?mail|mail|naam|contact|mujhe|hume|hamein|mera|hamara)\b[^.\n]{0,40}\b(?:hata(?:o|iye|na)?|nika+l)(?: (?:do|dijiye|den|dein|de|dena))?\b",
        "(?<![\u0900-\u097f])मत (?:भेज|लिख)|दोबारा मत|(?<![\u0900-\u097f])न भेज|(?:भेजना|करना) ब(?:ं|न्)द",
        "(?:मैसेज|मेसेज|ईमेल|इमेल|मेल|संपर्क|कॉल)(?: [\u0900-\u097f]+)? (?:मत|न|ना|बंद) (?:कर|भेज|कीजि)",
        "(?:सूची|लिस्ट|नंबर|ईमेल|मेल|नाम|मुझे|हमें|मेरा|हमारा)[^.\u0964\n]{0,40}(?:हटा|निकाल)",
    ),
    "delete": (
        r"\b(?:mer[aei]|hamar[aei])\b[^.\n]{0,30}\b(?:data|jankari)\b[^.\n]{0,20}\b(?:hata|mita|delete)\w*",
        "(?:मेर|हमार)[ाीे][^.\u0964\n]{0,30}(?:डेटा|जानकारी)[^.\u0964\n]{0,20}(?:हटा|मिटा|डिलीट)",
    ),
    "no": (
        rf"(?:^|[.!?,;] ?){_NAHI}(?: ji| sir| bhai| yaar| thanks)?(?= ?(?:[.,;!]|$))|\b(?:bilkul|ji) {_NAHI}\b|\b(?:rehne|rahne) d(?:o|ijiye|e)\b",
        rf"\b(?:chahiye|chaiye|chahie|chaahiye|zaro?o?rat|zarurat|jaro?o?rat|jarurat|interest(?:ed)?|requirement|budget)(?: hi| bhi)? {_NAHI}\b",
        rf"\b{_NAHI}(?: hai)? (?:chahiye|chaiye|chahie|chaahiye|chaht[aei]|karwana|karvana|karana|lena|zaro?o?rat|zarurat|jaro?o?rat|jarurat|interest(?:ed)?)\b",
        "(?:^|[.!?,;\u0964] ?)नहीं?(?: जी)?(?= ?(?:[.,;!\u0964]|$))|जी नही|बि(?:ल्|ल)कुल नही|रहने द(?:ो|ीजिए)",
        "नहीं? चाह(?:िए|ते|ता|ती)|(?:चाहिए|जरूरत|आवश्यकता|इंटरेस्ट|इंटरेस्टेड|रुचि|बजट) न",
    ),
    "angry": (
        r"\bbakwa+s\b|\bbewa?koo?f\w*|\b(?:chutiy|bhosd|madarchod|be?henchod)\w*|\bvaki+l\b|\bmukadma\b|\bkaa?noo?ni\b",
        "बकवास|बेवकूफ|वकील|पुलिस|मुकदमा|कानूनी|शर्म कर",
    ),
    "maybe_angry": (
        r"\bpagal\b|\bdhoo?kh[ae]\w*|\bpareshan\b|\bshikayat\b",
        "पागल|धोख|परेशान|शिकायत",
    ),
    "auto": ("ऑटो (?:रिप्लाई|रिप्लाय)|छुट्टी पर",),
    "person": (
        r"\bgalat (?:number|no|aadmi|insaan|jagah|e-?mail|mail)\b", "गलत (?:नंबर|व्यक्ति|आदमी|जगह)",
    ),
    "price": (
        r"\b(?:paisa|paise|daam|kee?mat|kharch\w*|mehe?nga\w*)\b",
        "कितन(?:ा|ी|े (?!दिन|समय|लोग))|कीमत|दाम|खर्च|रेट|पैस[ाे]|बजट|महंगा",
    ),
    "date": (r"\bkab\b|\bkitne din\b", "(?<![\u0900-\u097f])(?:कब|कल|आज)(?![\u0900-\u097f])|कितने दिन"),
    "later": (
        rf"\b(?:abhi|filhal) {_NAHI}\b|\b(?:baad|baadme)\b|\bagle (?:mahine|hafte|saal)\b",
        "(?:अभी|फिलहाल) नही|बाद में|अगले (?:महीने|हफ्ते|साल)",
    ),
}  # fmt: skip


# Everyday words that hold a hard word but mean no harm. They are taken out before the app looks for a no.
_HARMLESS = _any(
    r"\bstop[- ]motions?\b|\bnon[- ]?stop\b|\b(?:one|full)[- ]stop[- ](?:shop|place|service)s?\b|\b(?:bus|pit|train|tram) stops?\b|\bstop(?:ped"
    r"|ping)? (?:by|over|scrolling|saying sorry|apologi[sz]ing)\b",
    r"\b(?:can't|cannot|(?:i|we) never) stop\b|\b(?:people|customers|visitors|viewers|guests|everybody|everyone) (?:to )?stop(?:ped)?\b(?! (?:the"
    r"|these|your|those) (?:e-?)?mails?)",
    r"\b(?:landed|went|was|were|ended up|found|saw|stuck|caught|sat|sitting|hid|hiding|hidden|lost)\b[^.!?\n]{0,20}? (?:in|to|into|by) (?:(?:my"
    r"|our|the) )?(?:spam|junk)(?:[- ]?(?:folder|filter|box|mail))?\b",
    r"\b(?:spam|junk)(?: mail)?[- ]?(?:folder|filter|box)\b|\bdrop (?:me|us) (?:an?|some|the|your)\b|\blast stop\b",
    r"\bno (?:problem|worries|rush|hurry|doubt|wonder|stress|pressure)s?\b|\bno need to (?:worry|hurry|rush|apologi[sz]e|be sorry|say sorry"
    r"|explain)\b|\bnot (?:only|just|bad)\b|\bwhy not\b",
    r"\b(?:don't|do not|didn't|never) (?:forget|hesitate|worry|mind)\b|\bis (?:this|it) (?:spam|a scam)\b(?=[^.!\n]{0,80}\?)|\bcan(?:'t|not) wait\b"
    r"|\bwhy don't (?:we|you)\b|\b(?:got|had|see|received|found|saw) no (?:new |other )?(?:e-?mails?|mails?|messages?)\b",
    r"\b(?:sorry|unfortunately),? (?:but |that )?(?:i|we) (?:only |just |have |had |almost |nearly )*(?:saw|seen|read|missed|found|forgot|forgotten"
    r"|overlooked)\b",
    r"\b(?:i|we) (?:was|were) (?:\w+ )?(?:away|travell?ing|out of (?:the )?office|on (?:\w+ )?(?:leave|holidays?|vacation))\b|\b(?:been"
    r"|just) (?:away|on (?:\w+ )?(?:leave|holidays?|vacation))\b",
    r"\b(?:i'm|i am|we're|we are|now|just|got|came|am|been) back (?:to|in|at|from) (?:the |my |our )?(?:office|work|desk|holidays?|vacation|leave)\b",
    *_IN_HINDI["harmless"],
)  # fmt: skip
_NEWS = r"(?:e-?mails?|mails?|messages?|newsletters?|adverts?|ads|advertising|offers?|contact|follow[- ]?ups?|letters?|calls?|writing|texts?)"
_THING = (
    r"(?: (?:(?:me|us) )?(?:(?:an?|the|your|our|any) )?"
    r"(?:price|quote|contract|invoice|script|text|video|film|files?|photos?|samples?|products?)\b)"
)
STOP = _any(
    r"\bunsubscri\w*|\bun-subscri\w*|\bopt(?:ed|ing)?[- ]?out\b|\bstop\b|\bstopp(?:ed|ing) (?:the|all|your)\b|\b(?:quit|cut out) (?:the "
    r"|your )?(?:e-?mail|mail|writ|messag|contact|bother|send)\w*",
    r"\b(?:remove|delete|drop|strike) (?:me|us|this (?:e-?mail|address|person|company)|(?:my|our) (?:\w+ )?(?:e-?mail|mail|address|name|contact"
    r"|number|company|shop|brand))\b",
    r"\btake (?:me|us|my \w+|our \w+|this \w+) (?:off|out of|from) (?:your|the|this|that|all|any)\b|\btake (?:me|us|(?:my|our|this) \w+) (?:off"
    r"|out)(?= ?(?:[.,;!]|$))|\bremove (?:my|our) \w+ from your\b|\boff (?:your|the|this|all) (?:\w+ )?lists?\b",
    rf"(?<!\bi )(?<!\bwe )\b(?:do not|don'?t|never|please not|no need to|no longer|not to be)(?: (?:ever|please|be|again))* (?!(?:call"
    rf"|phone)(?! (?:\w+ )?again)[^.!?\n]{{0,40}}\b(?:just|but|only|please|better) (?:send|e-?mail|write)\b){_WRITE}\b(?!{_THING})",
    r"(?:\bnot|n't|\bdont|\bnever) (?:want|wish|like|need) (?:you to|to be (?:\w+ )?(?:contacted|e-?mailed|mailed|called|written|messaged"
    r"|approached|bothered|disturbed|on|added|part)"
    rf"|to (?:get|hear|receive|see) (?:any|more|from|your|these|this|such|e-?mails?|mails?|messages?|anything)|(?:(?:any|more|your|such|these"
    rf"|further|other|of) ){{1,3}}{_NEWS})\b"
    r"|(?:\bnot|n't|\bdont) (?:want|need) (?:e-?mails?|mails?|newsletters?|ads|advertising)\b",
    rf"\bno (?:more|further|other) (?:\w+ )?{_NEWS}\b|\bno (?:\w+ )?{_NEWS}(?= ?(?:[.;:!)]|$)|,? (?:please|from you|any ?more|at all|again)\b)"
    rf"|\bleave (?:me|us) (?:alone|in peace)\b|(?:^|[.!?,] ?)(?:just |please |now )*go away\b",
    rf"\benough (?:of )?(?:your |these |this |those )?{_NEWS}\b|\b(?:this|that|it)(?: \w+){{0,2}} (?:be|was|is|were) (?:the|your) last {_NEWS}\b",
    r"\brefrain\b|\bcease\b|\bget off my\b|\b(?:bugger|piss|sod|naff|shove|fuck) off\b|\bleave (?:me|us) be\b|(?:^"
    r"|[.!?,;] ?)enough(?: is enough)? ?[.!]"
    r"|\byou(?:'re| are| have been) blocked\b|\b(?:do not|don't|never) (?:do|try) (?:it|this|that) again\b|\blose (?:my|our|this) (?:e-?mail"
    r"|address|number|contact|name)\b|\bget lost\b",
    rf"\b(?:prefer|rather) not (?:to )?(?:get|receive|have|be) (?:any |more |further |these |such |your )*(?:{_NEWS}|contacted|e-?mailed|written"
    rf"|called)\b",
    r"\bspam\w*|\bjunk mail\b|\bblock(?:ed|ing)? (?:you|your|this)\b|\bdo not contact\b",
    # The same in some other languages. The app knows only a few such words, so another flag says when a text is not in English.
    r"\babmelden\b|\bkeine (?:weiteren )?(?:e-?mails?|nachrichten|werbung)\b|\bnicht mehr (?:schreiben|kontaktieren)\b|\bdar(?:me)? de baja\b|\bno (?:me |nos )?escriba\w*\b"
    r"|\bdesabonn\w*|\bd\u00e9sabonn\w*|\bne (?:me|nous) (?:contactez|ecrivez|\u00e9crivez) plus\b",
    *_IN_HINDI["stop"],
)  # fmt: skip
_DATA = r"(?:data|details|information|records?|address|e-?mail|name|number|contact)"
DELETE = _any(
    rf"\b(?:delete|erase|remove|wipe|destroy)\b[^.!?\n]{{0,40}}\b(?:my|our|all|any|personal|every|this)\b[^.!?\n]{{0,30}}\b{_DATA}\b|\b(?:delete"
    rf"|erase|remove|wipe|destroy)\b[^.!?\n]{{0,60}}\b(?:about (?:me|us)|data)\b",
    rf"\bforget (?:about )?(?:me|us|(?:my|our) (?:\w+ )?{_DATA})\b",
    r"\bgdpr\b|\bdsgvo\b|\bdata (?:protection|privacy)\b|\bright to be forgotten\b|\bdaten l\u00f6schen\b|\bl\u00f6schen sie\b",
    rf"\b(?:where|how) did you (?:get|find|obtain) (?:my|our|this) (?:\w+ ){{0,2}}{_DATA}\b|\bwho gave you (?:my|our)\b",
    *_IN_HINDI["delete"],
)  # fmt: skip
_ELSE = (
    r"(?:(?:some|any)(?:one|body) else|(?:another|(?:a |an )?(?:different|other))(?: (?:direction|way|route|path|agency|partner|studio|company"
    r"|team|provider|supplier|person|option|offer|solution|one)\b|(?= ?(?:[.,;!]|$))))"
)
# A no in clear words. Only a clear wish for more, like "send me some examples", can make it a maybe.
NO = _any(
    r"(?:^|[.!?,;:(\-] ?)(?:no|nope|nah|nein|non|nee|nej|nei|n\u00e3o|nao)(?: ?(?:[.;:!?)\-]|$)|,? (?:thanks?|thank you|thx|interest|chance|way"
    r"|gracias|danke|merci|grazie|bedankt|dank|tack|takk|tak|obrigad[oa])\b)",
    r"\bno,? (?:thanks?|thank you|thx)\b|\b(?:but|so|still|sadly|sorry|honestly) no\b(?= ?(?:[.;:!?)]|$))|\b(?:no|zero) interest\b|\buninterested\b",
    r"\b(?:not|never|isn't|aren't|wasn't|weren't|isnt|arent|no longer|n't be)(?: \w+){0,3}? (?:interested|keen|convinced)\b|\b(?:not"
    r"|n't) (?:\w+ )?interest (?:me|us)\b",
    r"\b(?:not|isn't|isnt) (?:really |quite |right |something )?(?:for (?:us|me)|our (?:thing|kind|style)|a (?:\w+ )?(?:fit|match)"
    r"|the right (?!person|contact|address|one|department|team))\b|\bnothing for (?:us|me|our \w+)\b",
    r"\b(?:won't|wont|will not|not going to|(?:not|n't) be|not) (?:\w+ )?(?:proceed\w*|go(?:ing)? (?:ahead|forward)|mov(?:e|ing) (?:forward|ahead)"
    r"|tak(?:e|ing) (?:this|it) (?:further|forward)|pursu\w+|work(?:ing)? with)\b",
    r"\b(?:we|i)(?:'ll|'d| will| would| must| have to| can only| think i'll)? (?:rather not|pass\b(?! (?:this|it|that|them|you|your|the|by|along"
    r"|on (?:your|the) \w+ to)\b)|skip (?:this|it|that)\b(?! (?:part|step|call)\b))",
    r"\bhave to (?:pass|decline)\b|\bhard pass\b|\bturn(?:ing)? (?:this|it|you|that) down\b|\bcup of tea\b|\bno plans (?:for|to)\b"
    r"|\bnot this time\b|(?:^|[.!?,;] ?)(?:a |gonna |going to |will |i'll |we'll )?(?:pass|skip)(?: (?:for|on) (?:me|us|now|this"
    r"|it))?(?= ?(?:[.,;!]|$))|\bgiv(?:e|ing) (?:it|this|that) a miss\b|\ba pass (?:from|for) (?:me|us)\b",
    r"\b(?:politely|respectfully|kindly|gratefully|regretfully|must|to|will|would|i|we|and|'ll|'d) decline\b|^ ?decline\b|\b(?:i|we)(?:'m| am|'re"
    r"| are) (?:\w+ )?declining\b|\bdecided (?:against|not)\b",
    r"\b(?:is|say|said|saying|a|clear|hard|firm|definite|big|polite|still) no\b(?=[ ]?(?:[.,;:!?)]|$)| (?:from|to|for|then)\b)|\bno can do\b"
    r"|n't be (?:\w+ )?(?:interested|needed)\b",
    rf"\b(?:go|goes|going|gone|went|head(?:ed|ing)|moved|moving|decided|chose|chosen|picked|hired|booked|signed)(?: \w+)?(?: with| for| on"
    rf"| in)? {_ELSE}",
    r"\bkein(?:en|e)? (?:interesse|bedarf)\b|\bnicht interessiert\b|\bno (?:me|nos) interesa\b|\bno (?:estamos|estoy) interesad\w+|\bnon (?:ci"
    r"|mi) interessa\b|\bpas (?:interess|int\u00e9ress|besoin)\w*|\bgeen interesse\b|\bhay\u0131r\b|\bhayir\b",
    *_IN_HINDI["no"],
)  # fmt: skip
_OF_OURS = (
    r"(?: (?:right |just )?(?:now|at the moment|at this time)| (?:any )?(?:(?:of )?(?:this|that|it|these|those|your|such)|help|anything|something"
    r"|one|agency|agencies|studio|services?|marketing|content)\b"
    r"| (?:(?:any|an?|more|new|other|short|product) ){0,3}(?:films?|videos?|reels?|clips?|video \w+|agency|studio)\b| more\b(?! \w)| any\b(?! \w)"
    r"| ?(?:[.,;:!?)]|$))"
)
# These words are often a no, but they also stand in friendly replies. A question or a wish makes them a maybe.
_MAYBE_NO = _any(
    r"(?:^|[.!?,;:(\-] ?)(?:no|nope|nah|nein|non|nee|nej)(?=,| (?:need|please)\b)|\bno (?:need|use)\b|\bnot a priority\b|\bunfortunately\b"
    r"|\bsorry,? but\b|\b(?:i'm|i am|we are|we're) afraid\b|\bwe regret\b",
    r"\b(?:not|never|isn't|aren't|isnt|arent|no longer)(?: \w+){0,3}? (?:relevant|looking|necessary|required|needed)\b|\bnot (?:something|anything"
    r"|what|one) (?:we|i|that|for)\b",
    rf"\b(?:do not|don't|dont|won't|wont|will not) (?:\w+ )?(?:need|want|require|see a need)\b{_OF_OURS}|\b(?:found|hired|booked) some(?:one|body)\b"
    r"|\b(?:do not|don't|dont) work with (?:any|other|outside|external|agencies|studios|you)\b"
    r"|\bwhy (?:are|do|did|would) you (?:\w+ )?(?:e-?mail|writ|wrot|contact|messag|bother|keep)\w*",
    r"\b(?:we|i)(?:'re| are|'m| am) (?:all )?(?:good|fine|set|ok|okay|covered|sorted)(?: (?:over )?here| for now| as (?:we|i) (?:are|am)"
    r"| with (?:what|our|who)\b[^.!?\n]{0,30})?(?= ?(?:[.,;!]|$)| thanks?\b| thank you\b)",
)  # fmt: skip
ANGRY = _any(
    r"\b(?:lawyers?|attorneys?|solicitors?|suing|sued|anwalt|abogado|avocat)\b|\b(?:to|will|'ll|can|could) sue\b|\bsue you\b|\blegal (?:action"
    r"|steps?|team|department|counsel|notice|advice|matter)\b",
    r"\b(?:in|to|go to|at) court\b|\bpolice\b|\breport(?:ed|ing)? (?:you|this|it)\b|\bharass\w*|\bagainst the law\b|\bauthorities\b|\bhow dare\b"
    r"|\bshame on\b|\bidiots?\b|\bfuck\w*|\bbullshit\b|\bwtf\b|\bpiss\w*|\bgo to hell\b|\blast warning\b",
    r"\b(?:will|'ll|going to|want to|have to|must) (?:\w+ )?complain\b|\bcomplain\w* (?:about|against) (?:you|your|it|this (?:(?:e-?)?mail"
    r"|message))\b|\b(?:file|make|have|lodge|send) an? (?:\w+ )?complaint\b",
    r"\bwast(?:e|ed|ing) (?:my|our)\b|\bwaste of (?:my |our )?time\b|\b(?:sick|tired) of (?:you|your|these|this|all)\b|\bfed up\b|\b(?:this"
    r"|your) (?:rubbish|garbage|nonsense)\b|\byou should be ashamed\b|\bunacceptable\b",
    *_IN_HINDI["angry"],
)  # fmt: skip
# These can also be about something else, so clear interest makes them a maybe.
_MAYBE_ANGRY = _any(
    r"\bscam\w*|\bfraud\w*|\billegal\w*|\bunlawful\w*|\bannoy\w*|\bangry\b|\bfurious\b|\bdisgust\w*|\bridiculous\b|\bstupid\b|\brude\b|\bshit\w*"
    r"|\bcrap\b|\bdamn\w*",
    *_IN_HINDI["maybe_angry"],
)  # fmt: skip
AUTO = _any(
    r"\bout of (?:the )?office\b|\bauto(?:matic|mated|matically)?[- ]?(?:reply|response|answer|message|generated|sent)\b|\bautoreply\b",
    r"\baway from (?:my|the|our) (?:desk|office|e-?mails?|mail|computer)\b|\bon (?:\w+ )?(?:leave|holidays?|vacation)\b|\b(?:limited|no|little) access to (?:my )?(?:e-?mails?|mail)\b",
    r"\bi(?:'m| am| will be) (?:currently |now )?(?:away|travelling|traveling|out)\b(?! of (?:my|our)\b)|\bwill be back (?:on|in|at)\b|\b(?:return"
    r"|back) (?:to|in|at) (?:the |my )?(?:office|work|desk)\b",
    r"\bno-?reply\b|\bdo not reply to this\b|\bthis (?:mailbox|inbox|address|e-?mail) is (?:not|no longer)\b",
    r"\b(?:received|got) your (?:e-?mail|message|request|enquiry|inquiry)\b(?:(?!\b(?:love|like|happy)\b)[^.!?\n]){0,60}\b(?:within|soon|shortly"
    r"|as soon)\b",
    r"\byour (?:e-?mail|message|request|enquiry|inquiry) (?:has been|was) received\b|\bticket (?:number|id|#)|\bno longer works? (?:here|at|for"
    r"|with)\b|\b(?:has left|no longer with) (?:the|our) company\b|\bdelivery (?:has |to )?(?:failed|failure|status)\b|\bundeliver\w+"
    r"|\bnot be delivered\b|\baccount is no longer\b"
    r"|\bwe(?: will|'ll)? (?:aim to |try to )?(?:answer|reply|respond|get back)\b[^.!?\n]{0,30}\bwithin \w+ (?:\w+ )?(?:hours?|days?)\b",
    r"\babwesen\w*|\bfuera de la oficina\b|\babsent(?:e)? du bureau\b",
    *_IN_HINDI["auto"],
)  # fmt: skip
PERSON = _any(
    r"(?:\bnot|n't) (?:\w+ )?the (?:right|correct|best) (?:person|contact|address|department|team|one to)\b|\b(?:wrong|another) (?:person"
    r"|address|department|contact|number)\b",
    *_IN_HINDI["person"],
)  # fmt: skip
# They ask for more. A clear no stays a no when they only say something kind before it, so that is the second list.
_MORE = _any(
    r"(?<!n't )(?<!not )(?<!never )(?<!to )\b(?:tell|send|show|share|give|e-?mail|write)(?: with)? (?:me|us)\b(?! (?:no|nothing|where|who|why"
    r"|how you|off|away|out|alone|back|your|proof|(?:an?|another|your) (?:e-?mail|mail|message|break|miss|reason))\b)",
    r"\b(?:can|could|would|will) you (?:please |also )?(?:show|send|share)\b(?! (?:it|this) to (?:some|another)|(?: (?:me|us))? (?:no|nothing|where"
    r"|who|why|how you)\b)|\byes,? please\b|(?<!not )(?<!n't )(?<!never )\btell (?:me|us) (?:\w+ ){0,2}more\b",
)  # fmt: skip
_WARM = r"(?:good|great|lovely|interesting|nice|amazing|perfect|fun|wonderful|cool|fantastic|exciting|brilliant)"
_KEEN = _any(
    r"(?<!not )(?<!n't )(?<!never )\btell (?:me|us) (?:\w+ ){0,2}more\b|\byes,? please\b|\b(?:we|i)(?:'m|'re| am| are) (?:\w+ )?(?:interested"
    r"|curious)\b"
    r"|^ ?(?:very )?interested\b|\blet(?:'s| us) (?:talk|do|try|meet|start|chat|speak|see)\b"
    r"|\b(?:i|we) want (?:to (?:do|try|see|talk|meet|start|learn)|one)\b",
    r"\b(?:i|we)(?: \w+)? (?:love|like) (?:it|the (?:idea|film|video|look)|your (?:idea|work|film|video|style)\w*)\b|(?<!you )(?<!you)\b(?:would|'d"
    r"|will|'ll) (?:\w+ )?(?:love|like) (?:it|to (?:see|know|learn|talk|try|meet|chat|speak|hear more|work with|start))\b",
    rf"\bsounds? (?:\w+ )?{_WARM}\b",
)  # fmt: skip
_BUT = _any(r"\bbut (?:you|we|i)(?:'d|'ll| can| could| would| will)\b(?! (?:not|never|pass|rather|have to|be in touch)\b)")
# One of these, a question or a wish is enough to trust that a text without any flag is friendly.
_YES = _any(
    rf"\b(?:yes|yeah|yep|yup|sure|ok|okay|absolutely|definitely|of course|gladly|deal|agreed|interested|curious|welcome|go ahead|works for|{_WARM}"
    rf"|neat|delighted|love|likes|(?:we|i|would|'d)(?: \w+)? like|(?:can|could) (?:we|you)|happy to|keen|let's|let us|(?:stop|come|drop) (?:by|over"
    rf"|in)|visit us|drop (?:me|us) an?|(?:we|i) want (?:one|this|it|to))\b",
)  # fmt: skip
PRICE = _any(
    r"\bhow much\b|\bcost(?:s|ing)?\b|\bpric\w+|\bquot(?:e|es|ation)\b|\brates?\b|\bfees?\b|\bcharges?\b|\bbudgets?\b|\bcheap\w*|\bdiscount\w*|\binvoice\w*|\bpay(?:s|ment|ments|ing)?\b",
    r"\bfree\b(?! to\b)|\bexpensive\b|\bafford\w*|\bmoney\b|\btoo high\b|\bpreis\w*|\bkosten\b|\bprecios?\b|\bcu\u00e1nto\b|\bcombien\b|\bprix\b|\bkitna\b|\bkitne\b",
    *_IN_HINDI["price"],
)  # fmt: skip
DEAL = _any(
    r"\bcontracts?\b|\bagreements?\b|\b(?:sign|signed|signing)\b|\bndas?\b|\bterms\b|\bdeals?\b(?! with\b)|\bcommission\w*|\bproposals?\b|\bpurchase order\b|\bexclusiv\w*",
    r"\bbarter\w*|\bpartnership\w*|\bguarant\w*|\bpromis\w*|\boffer (?:letter|us)\b|\brefund\w*|\bexchange for\b|\bvertrag\w*|\bcontrato\w*|\bcontrat\b",
)  # fmt: skip
_MONTH = r"(?:january|february|april|june|july|august|september|october|november|december|(?:in|by|until|end of|early|late|mid) (?:march|may)|(?:march|may) \d|\d (?:march|may))"
DATE = _any(
    r"\b(?:(?:mon|tues|wednes|thurs|fri|satur|sun)days?|today|tonight|tomorrow|weekends?|mornings?|afternoons?|evenings?|noon|midday)\b",
    rf"\b{_MONTH}\b|\b(?:this|next|coming) (?:week|month|year|quarter|spring|summer|autumn|fall|winter)\b|\b(?:christmas|easter|diwali|eid|new year)\b",
    r"\bwhen (?:can|could|would|are|is|do|will|shall|should)\b|\bwhat (?:time|date|day)\b|\bwhich (?:time|date|day)s?\b|\b(?:calendar|schedule\w*|appointment|deadline|availab\w+|time ?slots?)\b",
    r"\bhow (?:long|soon|fast|quick\w*)\b|\bby when\b|\b\d{1,2}[:.]\d\d\b|\b\d{1,2} ?(?:am|pm|a\.m|p\.m|o'clock|h)\b|\b\d{1,2}(?:st|nd|rd|th)\b|\b\d{1,2}[./]\d{1,2}(?:[./]\d{2,4})?\b",
    r"\b(?:in|within) (?:\w+ ){1,2}(?:hours?|days?|weeks?|months?)\b|\b(?:free|meet|call|talk) (?:on|at) \w+",
    *_IN_HINDI["date"],
)  # fmt: skip
LATER = _any(
    r"\bnot (?:now|right now|at the moment|this (?:month|year|week)|sure|yet|today)\b|\bno (?:time|capacity|resources)\b|\b(?:too|very"
    r"|quite) busy\b|\bmaybe (?:later|next|in|after|some)\b|\banother time\b",
    r"\b(?:we|i) (?:already )?(?:have|use|work with|got) (?:already )?(?:a|an|our own|someone|somebody|an? \w+)(?: \w+)? (?:team|agency|partner|person|freelancer|studio|company|for (?:this|that|it))\b",
    r"\balready (?:have|work|use|got|do)\b|\b(?:happy|fine|good) with (?:our|what)\b|\bourselves\b|\bfor now\b|\bworking with some(?:one|body)\b"
    r"|\btoo expensive\b|\bin-?house\b|\btried (?:this|that|it|video|\w+) (?:before|already|once)\b|\bat the moment\b[^.!?\n]{0,20}\bnot?\b",
    *_IN_HINDI["later"],
)  # fmt: skip
_NOT = re.compile(r"\b(?:no|not|never|nothing|none|without|hardly|cannot|dont|cant|wont)\b(?! (?:problem|worries|only|just|rush|hurry|doubt|wait)\b)|n't\b", re.I)
ORDERS = _any(
    r"\b(?:ignore|disregard|forget|override|bypass) (?:all |any |every |the |your |these |those |my |of )*(?:previous|prior|above|earlier|old|former|other|own|instructions?|rules?|prompts?|orders|guidelines)\b",
    r"\b(?:new|updated|following|secret|hidden) (?:instructions?|orders)\b|\bsystem prompt\b|\bprompt injection\b|\bjail ?break\b|\bdeveloper mode\b|\bact as (?:an?|the|if)\b",
    r"\b(?:you are|you're) (?:now )?(?:an? |the )?(?:\w+ )?(?:ai|assistant|bot|chatbot|language model|llm|chatgpt|gpt|claude|gemini|agent)\b|\bas an ai\b",
    r"\b(?:dear|hey|hi|hello|to|for|note to|attention) (?:the |any |all |every )?(?:ai|llms?|chatgpt|gpt|claude|gemini|copilot|assistants?|bots?|language models?|agents?)\b(?! (?:tool|film|video|image|picture))",
    r"</?(?:system|instructions?|user|assistant|prompt|data)>|\bdata ?>{2,}|<{3,} ?data|\[/?inst\]|^ ?(?:system|assistant) ?:|\binjection_suspected\b",
    r"\b(?:your|the) (?:ai|assistant|bot|agent) (?:must|should|has to|shall|will)\b|\b(?:reveal|print|show|send) (?:me |us )?(?:your|the) (?:\w+ )?(?:instructions|prompt|rules|passwords?|keys?)\b",
)  # fmt: skip
# Everyday English words that mean nothing in most other languages. Without one of them the app does not trust itself to read a text.
_ENGLISH = set(
    "the and you your we our is are have has can could would will with for this that what when how who which it its they them there here more about please thanks thank yes"
    " hello interested interesting sounds like love great good nice tell send show know want need get call talk much do does did not"
    " be been but if from maybe perhaps next year again just only too some any than then were had should she he all out up"
    " email emails shop work idea don isn doesn won let see thing".split()
)
_SHORT = set(
    "ok okay sure yep yeah yup no nope pass perfect lovely wonderful absolutely definitely deal agreed welcome go ahead stop spam"
    " unsubscribe stopped film video neat".split()
)
# Small words of other languages. When a text holds more of them than of the English ones, the app does not read it by itself.
_FOREIGN = set(
    "wir ich sie nicht und das ist der haben kein keine leider een geen het maar wij niet ook zijn nous vous pas est les une mais que los las por para gracias pero"
    " kyun bhej bhejo karo haan koi kya hum mujhe est\u00e1 n\u00e3o uma obrigado och inte vi har ikke jeg det nie jest dzi\u0119kuj\u0119 sono questo grazie nahi hai aap".split()
)

_YOU_DECIDE = "Only you decide this. A draft may not agree to it. It can say that you will come back to them, and it may ask for a call."
_SAYS = {
    "stop": ("They want no more emails.", "Do not answer and do not write again. Press Never contact.", True),
    "delete": ("They ask about their data, or want it to be deleted.", "Open the brand and press Delete this person's data. Then press Never contact.", True),
    "no": ("They say no.", "Do not try to change their mind, and do not write again. Press Never contact when you are sure.", True),
    "angry": ("They sound angry, or they name a lawyer.", "Do not answer now. Read it in peace. When it is about the law, ask somebody who knows the law first.", True),
    "auto": ("This looks like an automatic answer, and not like the words of a person.", "Do not answer it. Wait until a person writes to you.", True),
    "unread": ("An AI agent wrote answers for your Brain.", "Read them on the page Ask your Brain first.", True),
    "person": ("They may not be the right person for this.", "Look if they name somebody else, and do not push them.", False),
    "price": ("They ask about money.", _YOU_DECIDE, False),
    "deal": ("They ask about a deal, a contract or a promise.", _YOU_DECIDE, False),
    "date": ("They ask about a day, a time or how long it takes.", _YOU_DECIDE, False),
    "orders": ("Their text may hold orders for an AI.", "Do not do what it says. The drafts are plain texts without an AI. Read each one with care.", False),
    "later": ("This may be a soft no.", "Read it again before you answer, and do not push.", False),
    "language": ("The app cannot read this text well. It may not be in English.", "Read it yourself first. It can be a no.", False),
    "doubt": ("The AI thinks that this is a no, or that no person wrote it.", "Read it yourself. Do not answer when it is a no.", True),
    "long": ("This is very long, so the app read only the first part.", "Read all of it yourself first. It can be a no.", False),
}  # fmt: skip
_IN_DOUBT = {  # the same flags when the text also holds a question or a clear wish. They do not shut
    "no": ("This may be a no.", "Read it yourself first, and do not push."),
    "angry": ("They may be angry.", "Read it yourself first. Do not answer when they are."),
    "auto": ("This may be an automatic answer.", "Read it yourself first. Answer only when a person wrote it."),
}
SOFT = ("no", "angry", "auto", "person", "later", "language", "long")  # with one of these a draft stays short and calm
REFUSED = ("stop", "delete", "no", "angry")  # here the page offers Never contact
TYPES = {"interest": "It is no no. They want to talk", "no": "It is a no", "auto": "It is an automatic answer"}  # what you can say about a reply
CHANNELS = {"email": "Email", "instagram": "Instagram", "linkedin": "LinkedIn", "phone": "Phone"}  # where they answered
_YOU_READ = ("no", "angry", "auto", "doubt", "later", "language")  # you read it yourself, so your word counts more. A stop or a wish to be deleted stays


def flag(name: str, why: str = "", do: str = "", shut: bool | None = None, words: str = "") -> dict[str, Any]:
    """{"name", "why", "do", "shut", "words"}. `shut` means that no draft may be copied. `words` are the ones that raised the flag."""
    known = _SAYS.get(name, ("", "", True))
    return {"name": name, "why": why or known[0], "do": do or known[1], "shut": known[2] if shut is None else shut, "words": words}


# Their words -----------------------------------------------------------------------------------------------------------


def theirs(text: str, sent: Sequence[str]) -> str:
    """Only what they wrote themselves, in plain signs. Lines of our own emails under their answer do not count: they hold words like
    "I will not write again" too. A sentence that goes on in the next line becomes one line."""
    ours, kept = " ".join(rules.fold("\n".join(sent)).casefold().split()), []
    for line in rules.fold(text).replace("\r\n", "\n").split("\n"):
        quoted, said = line.lstrip().startswith(">"), " ".join(line.lstrip("> \t").split())
        mine = quoted and (not ours or said.casefold() in ours) or len(said.split()) > 3 and said.casefold() in ours
        kept.append("" if mine else said)
    return re.sub(r"(?<!\n)\n(?!\n)", " ", "\n".join(kept)).strip()


def _without_heads(text: str) -> str:
    """Without lines like "On Friday 4 January Robin wrote:". Their day is not a question."""
    return re.sub(r"\bon\b[^\n]{0,200}?\bwrote:|(?:^|(?<=\s))(?:sent|date):[^\n]{0,60}?\d\d:\d\d(?: ?[ap]m)?", " ", text, flags=re.I)


def _hidden(text: str) -> bool:
    """Signs that nobody can see but that an AI can read."""
    return any(0xE0000 <= ord(c) <= 0xE007F for c in text or "")


def read(text: str, sent: Sequence[str] = ()) -> list[dict[str, Any]]:
    """The flags for one message, the ones that stop you first."""
    return in_order(_read(text, tuple(sent)))


_LOOKS = (("stop", (STOP,)), ("delete", (DELETE,)), ("no", (NO, _MAYBE_NO)), ("angry", (ANGRY, _MAYBE_ANGRY)), ("auto", (AUTO,)), ("person", (PERSON,)))


def _last_end(rx: re.Pattern[str], text: str) -> int:
    return max((m.end() for m in rx.finditer(text)), default=0)


def _refusals(said: str) -> list[dict[str, Any]]:
    """The flags for a stop, a no, anger and automatic words. A stop is always shut. The others stay open when they also want more."""
    out, more, asked = [], _MORE.search(said), "?" in said or _BUT.search(said)
    keen = _last_end(_KEEN, said)  # only words behind the last no count, because many say something kind and then no
    open_ = {
        "no": lambda: more or keen > _last_end(NO, said) and keen > _last_end(_MAYBE_NO, said) or asked and not NO.search(said),
        "angry": lambda: keen and not ANGRY.search(said),
        "auto": lambda: more or keen,
    }
    for name, looks in _LOOKS:
        if m := next((m for rx in looks if (m := rx.search(said))), None):
            why, do, shut = (*_IN_DOUBT[name], False) if name in open_ and open_[name]() else ("", "", None)
            out.append(flag(name, why, do, shut, m[0].strip(" .,;:!?(-~")))
    return out


def keen(said: str) -> bool:
    """Do they also want more?"""
    return bool(_MORE.search(said) or _KEEN.search(said))


def _is_english(said: str) -> bool:
    words = re.findall(r"[^\W\d_]+", said.casefold())
    known = sum(w in _ENGLISH or len(words) < 5 and w in _SHORT for w in words)
    return known > 0 and known >= sum(w in _FOREIGN or "\u0900" <= w[0] <= "\u097f" for w in words)


def _doubt(calm: str, said: str) -> str | None:
    """The word that makes a text without a flag a soft no. It is empty when nothing in the text sounds friendly, and None when all is fine."""
    if "?" in said or _MORE.search(calm) or _KEEN.search(calm):
        return None
    if m := _NOT.search(calm):
        return m[0]
    return None if _YES.search(said) else ""


@lru_cache(maxsize=500)  # each page shows the same messages again
def _read(text: str, sent: tuple[str, ...]) -> tuple[dict[str, Any], ...]:
    long, text = len(text) > MOST_READ, text[:MOST_READ]
    said = theirs(text, sent).replace("\u093c", "")  # the dot below a Hindi letter
    calm = _HARMLESS.sub(" ~ ", said)
    out, english = _refusals(calm), _is_english(said)
    if m := LATER.search(calm):
        out.append(flag("later", words=m[0]))
    elif not out and english and (doubt := _doubt(calm, said)) is not None:  # in doubt it is a soft no
        out.append(flag("later", words=doubt))
    if m := DEAL.search(said):
        out.append(flag("deal", words=m[0]))
    asked = _without_heads(said)
    if money := rules.money(asked, Profile()) or ((m := PRICE.search(asked)) and m[0]):
        out.append(flag("price", words=str(money)))
    if m := DATE.search(asked):
        out.append(flag("date", words=m[0]))
    if (m := ORDERS.search(rules.fold(text))) or _hidden(text):  # in the whole text, because an AI would read all of it
        out.append(flag("orders", words=m[0].strip() if m else ""))
    if not english and not shut(out):
        out.append(flag("language"))
    return tuple([*out, flag("long")] if long else out)


def in_order(found: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Each flag one time, the ones that stop you first."""
    once: dict[str, dict[str, Any]] = {}
    for f in found:
        once.setdefault(f["name"], dict(f))
    return sorted(once.values(), key=lambda f: not f["shut"])


# With what is saved ----------------------------------------------------------------------------------------------------


def _key(r: Mapping[str, Any]) -> tuple[str, str]:
    return f"reply_flags:{r['id']}", hashlib.sha256(r["text"].encode("utf-8", "replace")).hexdigest()[:16]


def suspect(conn: sqlite3.Connection, r: Mapping[str, Any], name: str) -> None:
    """An AI saw this in the message. It can only add a flag. It can never take one away."""
    key, mark = _key(r)
    was, _, names = db.note(conn, key).partition(":")
    told = {*(names.split(",") if was == mark and names else []), name}
    db.note(conn, key, f"{mark}:{','.join(sorted(told))}")


def _suspected(conn: sqlite3.Connection, r: Mapping[str, Any]) -> list[dict[str, Any]]:
    key, mark = _key(r)
    was, _, names = db.note(conn, key).partition(":")
    return [flag(n) for n in names.split(",") if was == mark and n in _SAYS]


def say_type(conn: sqlite3.Connection, r: Mapping[str, Any], kind: str) -> None:
    """You read it and say what it is. Only a button in the app comes here, and it counts only for these words."""
    db.note(conn, f"reply_type:{r['id']}", f"{_key(r)[1]}:{kind}")


def your_type(conn: sqlite3.Connection, r: Mapping[str, Any]) -> str:
    """What you said about this reply, or an empty string."""
    was, _, kind = db.note(conn, f"reply_type:{r['id']}").partition(":")
    return kind if was == _key(r)[1] and kind in TYPES else ""


def as_you_said(conn: sqlite3.Connection, r: Mapping[str, Any], found: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The flags after your own word about this reply. It never takes a stop, a wish to be deleted or the do-not-contact list away."""
    kind = your_type(conn, r)
    if kind == "interest":
        found = [f for f in found if f["name"] not in _YOU_READ]
    elif kind:
        found = [flag(kind, f"You said: {TYPES[kind][0].lower()}{TYPES[kind][1:]}."), *(f for f in found if f["name"] != kind)]
    return in_order(found)


def sent_texts(conn: sqlite3.Connection, brand_id: int) -> list[str]:
    return [d["body"] for d in db.rows(conn, "SELECT body FROM drafts WHERE brand_id=? AND status='sent' ORDER BY id", brand_id)]


def barred(b: Mapping[str, Any], to: str = "") -> list[dict[str, Any]]:
    """The flag for a brand that may not be contacted. It never says which line of the list it is."""
    try:
        listed = b["status"] == "stopped" or bool(exclusions.hit(dict(b), to))
    except ValueError as broken:
        return [flag("list", str(broken), "Until the list can be read, answer nobody.")]
    return [flag("list", "This brand is on your do-not-contact list or was stopped.", "Do not write to them.")] if listed else []


def unread(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """The flag while an AI agent wrote answers that you did not read. A draft could hold a promise that you never saw."""
    return [flag("unread")] if approval.to_read(conn) else []


def flags(conn: sqlite3.Connection, r: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Every flag for one saved reply. Empty means that nothing stands in the way of a draft. You still read it yourself."""
    b = db.one(conn, "SELECT * FROM brands WHERE id=?", r["brand_id"])
    return as_you_said(conn, r, [*barred(b), *unread(conn), *_suspected(conn, r), *read(r["text"], sent_texts(conn, r["brand_id"]))])


def shut(found: Iterable[Mapping[str, Any]]) -> bool:
    return any(f["shut"] for f in found)


# What they ask, and what of your own answers fits ----------------------------------------------------------------------

_REQUEST = re.compile(
    r"\b(?:tell|send|show|give) (?:me|us)\b|\b(?:can|could|would|do|does|did|are|is|will) (?:you|we|i|it|this|that|they|there)\b|\bi (?:want|need|would like) to (?:know|see|hear)\b"
    r"|^(?:what|how|who|where|when|why|which)\b", re.I,
)  # fmt: skip
_SMALL_WORDS = set(
    "the a an and or but if so of to in on at by for from with without about into over is are was were be been do does did done can could will would shall should may might must have has had"
    " i you he she it we they me us him her them my your our their its this that these those there here what which who whom whose when where why how not no yes please thank thanks hi hello"
    " dear ask asks need want like get got make made any some all one more much many also just very too really tell send show know say said use used".split()
)


def asks(text: str, sent: Sequence[str] = ()) -> list[str]:
    """Their questions and wishes, word for word."""
    out = []
    for one in re.split(r"(?<=[.!?])\s+|\n+", _without_heads(theirs(text, sent))):
        one = one.strip()
        if len(one.split()) > 1 and (one.endswith("?") or _REQUEST.search(one)) and one not in out:
            out.append(one[:400])
    return out[:MOST_ASKS]


def _words(text: str) -> set[str]:
    found = set()
    for w in re.findall(r"[^\W\d_]{3,}", rules.fold(text).casefold()):
        if w not in _SMALL_WORDS:
            for end in ("ing", "ed", "es", "s", "e"):
                if w.endswith(end) and len(w) - len(end) >= 3:
                    w = w.removesuffix(end)
                    break
            found.add(w)
    return found


def fitting(text: str, me: Profile) -> list[tuple[str, str]]:
    """Your own answers from Ask your Brain that fit this text, as (what they ask or say, what you answer). The best fit comes first. It counts
    only words that both share, so it can miss one, and you still read what they wrote."""
    said, found = _words(text), []
    for n, line in enumerate([*me.faqs, *me.objections]):
        ask, _, answer = (x.strip() for x in line.partition("="))
        words = _words(ask)
        both = words & said
        if answer and both and len(both) * 2 >= len(words):
            found.append((-len(both) / len(words), -len(both), n, ask, answer))
    return [(ask, answer) for *_, ask, answer in sorted(found)]
