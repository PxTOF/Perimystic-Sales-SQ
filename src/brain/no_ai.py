"""Does somebody in the call not want the assistant, the recording or the notes? It reads one line, with code and without an AI.

A clear no gives "leave". A line that may be one gives "ask": then the assistant asks one time if it has to leave. Everything else gives nothing,
because a client call must not end on a sentence about a film, a shop or an old recording. So each sentence is read alone, and AI, notes and
recordings that belong to a film or a shop do not count."""

from __future__ import annotations

import re

from . import hindi, rules


def _any(*parts: str) -> re.Pattern[str]:
    return re.compile("|".join(parts), re.I)


# What they may not want. The first list is clearly the assistant. The words of the second one can also be about something else.
_IT = r"(?:ai|bots?|robots?|chat ?bots?|(?:ai |virtual |digital )?assistants?|note[- ]?takers?|transcri(?:pts?|ptions?|bers?)|computer voices?)"
_MADE = r"(?![- ](?:look|style|films?|videos?|images?|pictures?|music|made|generated|scripts?|voices?|voice ?overs?|effects?|tools?|feel|actors?|faces?|arms?|vacuum\w*)\b)"
_BOT = rf"\b{_IT}\b{_MADE}"
_TAPE = r"\b(?:recordings?|recorders?|machines?|record(?:ed|ing)?|transcrib\w+|listen(?:ing|ed)? (?:in|along)|notes?(?! of\b)|note[- ]?tak\w+|writ\w+ (?:\w+ ){0,2}down|written down|written)\b(?! studio)"
_ANY = rf"(?:{_BOT}|{_TAPE})"
_ART = r"(?:an? |any |the |this |that |these |your |all )?"
_CALL = r"(?:call|meeting|conversation|room)"
_END = r"(?= ?(?:[,:]|$|(?:now|then|please|again|today|here|thanks|thank you|sorry|immediately|at once|and|but|so|because|or)\b))"
_NOT = r"(?:\bnot|n't|\bnever|\bcannot|\bdont|\bnobody|\bno one)"
_YOURS = r"(?:an? |the |this |that |your |my )?"
_PEOPLE = r"(?:an? |the |some )?(?:real |actual |living |normal )?(?:humans?(?: beings?)?|(?:real|actual|living|normal) (?:person|people)|person)"
_ASK_YOU = r"(?:(?:can|could|would|will) you (?:please |kindly |just |maybe )?|(?:you|i) (?:have to|must|should|need to) |(?:^|[,:] ?|\b(?:and|but|so|then|or|please|just|now|kindly|let's|let us|to|sorry|hey|ok|okay|no) ))"
_STOP = r"(?:stop(?! by\b)|turn off|switch off|pause|disable|shut (?:off|down)|remove|kick(?: out)?|get rid of|throw out|take (?:off|out|away)|exclude|lose|drop|end|quit)"

# With one of these, AI, notes and a recording in the same sentence belong to their work, and not to this call.
_THEIR_WORK = _any(
    r"\b(?:in|into|for|on|onto|of|from|with|at|to) (?:our|the|my|your|a|an|this|that|these|those|any|each|every|its|their) (?:\w+ ){0,2}?"
    r"(?:films?|videos?|reels?|clips?|scenes?|shots?|shops?|stores?|studios?|kitchens?|workshops?|factor(?:y|ies)|packs?|packaging|boxe?s?|posters?|websites?|page|ads?|picture|photos?|end|set|lamps?|cups?|products?)\b",
    r"\bin (?:films|videos|reels|ads|shops)\b|\b(?:last|old|earlier|previous|first|own) (?:\w+ )?recordings?\b|\bour recorder\b|\brecording studio\b|\b(?:before|after) (?:the|our|each|every) recording\b",
    r"\b(?:the|our|my|your|a) (?:film|video|reel|clip) (?:should|must|has|needs|can|could|with|without)\b|\b(?:film|video|reel|clip|lamp|text|logo|music) (?:that|which) (?:looks?|sounds?|feels?)\b",
)  # fmt: skip
_THIS_CALL = _any(rf"\b(?:this|the|our|my|your) {_CALL}\b", r"\bin (?:calls|meetings)\b", r"\b(?:record|recording|transcribe|write down) (?:me|us|this|what (?:i|we))\b", r"\bbeing recorded\b")
# "Please don't stop the recording" and "I have nothing against the AI" are a yes. They are taken out before the app looks for a no.
_YES_REALLY = _any(
    rf"{_NOT}(?: \w+){{0,3}}? (?:stop|end|pause|turn off|switch off|turn (?:it|this|that) off|remove|quit|drop|leave|go|kick)\b[^,.!?]{{0,30}}",
    r"(?:\b(?:nothing|not|no longer|never|none of us is)|n't|(?:n't|\bnot) have anything) (?:\w+ )?against\b[^,.!?]{0,40}",
    rf"{_NOT}(?: \w+)? (?:mind|worry|care|a problem|bothered|object)\b[^,.!?]{{0,50}}|\bno (?:problem|objections?|issue|worries|trouble)s?\b[^,.!?]{{0,40}}",
    r"\bnot (?:only|just) (?:an? )?\w+\b",
)  # fmt: skip
_DELETE = r"(?:delete|erase|wipe|destroy)"
_CLEAR_ALWAYS = _any(  # about this call, whatever else stands in the sentence
    r"\b(?:i|we)(?: do| did| have| will| can| could| would)?(?: not|n't| never)(?: \w+)? (?:consent(?:ed)?|give (?:you )?(?:my |our )?consent)\b|\bwithout (?:my|our) consent\b|^(?:sorry |no |then )*(?:i|we) (?:object|refuse|strongly object)(?: to (?:this|that|it))?$",
    rf"\b(?:i|we) (?:object|refuse|am against|are against|'m against|'re against|disagree)(?: to| with)? (?:being |be )?[^,.!?]{{0,15}}{_ANY}",
    rf"\bnever agreed to (?:this|that|it|{_ART}{_ANY})|{_NOT}(?: \w+)? agree(?:d)? to (?:be|being) {_TAPE}",
    r"\b(?:remove|excuse) yourself\b|\bi(?:'d| would) (?:like|prefer|love) (?:for )?you to (?:leave|go away|get out|log off|hang up)" + _END + rf"|\b{_IT}[, ]+(?:please )?(?:get out|leave|go away){_END}|\b(?:want|like|need) (?:the|this|that|your|any) (?:recording|transcript|notes) (?:to be )?(?:deleted|erased|gone|removed|stopped|off)\b",
    r"\bwant you (?:to (?:leave|go away|be gone|get out|stop listening)|gone|out)\b|\bwould you mind leaving\b|\byou(?: really)? (?:have to|must|should|need to|may|can|could|better)(?: please| now| just)? leave" + _END,
    rf"(?:can|could|would|will) you (?:please |kindly |just |maybe )?(?:leave|go away|drop off|get out|hang up|log (?:off|out)|disconnect|step out){_END}|\b(?:leave|exit) (?:me|us) alone\b|^(?:please |just |now )*leave (?:me|us){_END}",
    rf"^(?:(?:please|just|now|ok|okay|sorry|no|then|so|and|hey|kindly) )*(?:leave|go away|get out|hang up|log (?:off|out)|get lost|disconnect|get off){_END}|\bplease (?:leave|go away|get out|hang up|log (?:off|out)){_END}",
    rf"^(?:(?:please|just|now|ok|okay|sorry|no|then|so|and|hey|kindly) )*(?:leave|get off|get out of|drop off|exit) (?:this|the|our) {_CALL}\b|(?:please|(?:can|could|would|will) you(?: please)?) (?:leave|get off|get out of|exit) (?:this|the|our) {_CALL}\b",
    rf"\b(?:can|could|should|must|may|has to|have to|needs to|let|tell|ask|want) (?:the|this|that|your) (?:\w+ )?(?:{_IT}|thing)(?: \w+)?? (?:to )?(?:leave|go(?: away)?|get out|be (?:gone|off|removed)){_END}|\b{_IT} (?:has to|must|should|needs to|can|may) (?:leave|go(?: away)?|get out){_END}",
    rf"\b(?:turn|switch|shut) (?:yourself|it all) (?:off|down)\b|\b(?:turn|switch) (?:off |the |this |that |your ){{1,2}}(?:{_IT}|recording|transcription)\b|\b(?:turn|switch) (?:the |this |that |your )(?:{_IT}|recording|recorder)(?: \w+)? off\b",
    rf"\b(?:get|kick|throw|take|put) (?:(?:the|this|that|your) )?(?:{_IT}|thing|it|this|that|them) (?:out|off|away)(?: of)?(?: (?:here|(?:this|the|our|my) {_CALL}))\b|\b(?:get|kick|throw|take) (?:the|this|that|your) (?:\w+ )?{_IT} (?:out|off|away)\b",
    r"(?<!\bwe )(?<!\bi )(?<!\bthey )(?<!\byou )\b(?:do not|don't|dont|please not|never) (?:\w+ )?(?:record|transcribe|listen (?:in|along|to)|tape) (?:me|us|this|that|it|any of this|my \w+|our (?:call|meeting|conversation|voices?|words?))\b",
    r"\byou (?:may|must|can|are|should|shall)(?: not|n't)(?: allowed to| supposed to)? (?:record|transcribe|write (?:this|that|it|anything|us|me|my \w+)|take notes|save|store)\b|\byou cannot (?:record|transcribe) (?:me|us|this)\b",
    rf"\b{_DELETE} (?:everything|all|anything|what|whatever|it all)(?: \w+)? (?:i|we|you)(?:'ve| have)? (?:said|say|wrote|written|told|saved|noted|recorded)\b|\b{_DELETE} (?:\w+ )?(?:my|our) (?:words?|voices?|data)\b|\b{_DELETE} (?:the|this|that|your|all) (?:transcripts?|recordings?|notes)\b",
    rf"{_NOT}[^,.!?]{{0,25}}\b(?:save|store|keep|write|record|use|share|note)(?: down)? (?:my|our) (?:words?|voices?)\b|{_NOT}[^,.!?]{{0,25}}\b(?:save|store|keep|write|record|note)(?: down)? what (?:i|we) (?:say|said|tell)\b",
    r"\b(?:my|our) (?:words?|voices?)\b[^,.!?]{0,20}(?:\bnot|n't|\bnever)\b[^,.!?]{0,20}\b(?:stored?|saved?|kept|recorded|written|used|noted|transcribed)\b|(?:\bnot|n't|\bnever) want (?:my|our) (?:words?|voices?) (?:to be )?(?:stored|saved|kept|recorded|written|used|noted|transcribed)\b",
    r"\b(?:record|transcri\w+|recording|aufnahme|bot|ai|assistant|notes?)\b (?:\w+ )?(?:mat (?:karo|kariye|kijiye)|band (?:karo|kar do|kijiye)|hatao|hata do|hataiye|nahi chahiye)\b|\bkeine? (?:ki|ai|aufnahmen?|bots?|roboter)\b",
)  # fmt: skip
_CLEAR = _any(  # only when the AI, the notes or the recording do not belong to their film or their shop
    rf"\bno (?:\w+ )?{_BOT}(?= ?(?:[,:]|$|(?:please|here|now|today|thanks|thank you|allowed|for (?:me|us)|(?:in|on) (?:this|the|our|my))\b))|\bno (?:\w+ )?(?:recordings?|transcription|machines|note[- ]?taking|notes)(?= ?(?:[,:]|$|(?:please|here|now|allowed|for (?:me|us)|(?:in|on) (?:this|the|our|my))\b))",
    rf"\bno (?:thanks|thank you) to {_ART}{_BOT}|\bagainst {_ART}(?:{_BOT}|recording)",
    rf"{_NOT}(?: \w+){{0,3}}? (?:agree|consent|accept|allow|comfortable|okay|ok|fine|happy|cool)\b[^,.!?]{{0,25}}\b{_ANY}|\b(?:uncomfortable|disagree)\b[^,.!?]{{0,25}}{_ANY}",
    rf"{_NOT}(?: \w+){{0,3}}? (?:want|wants|like|wish|trust)\b[^,.!?]{{0,25}}(?:{_BOT}|\bto be {_TAPE}|\b(?:a |the |this |any )?(?:recording|recorded|transcribed)\b)|\b(?:hate|dislike)\b[^,.!?]{{0,20}}{_BOT}",
    rf"{_NOT}(?: \w+){{0,2}}? (?:talk|speak|deal|chat|discuss this)(?:ing)? (?:to|with) {_ART}(?:{_IT}|machines?|computers?)\b",
    rf"\b(?:rather|prefer|like to|want to|wish to|please|{_CALL}|this|it|us|we|i)\b(?: \w+){{0,6}}? without {_ART}{_BOT}|\b(?:rather|prefer)\b[^,.!?]{{0,25}}\b(?:no|without) {_ART}{_ANY}|^without {_ART}{_BOT}",
    rf"{_ASK_YOU}{_STOP} {_ART}(?:\w+ )?(?:{_BOT}|recording|transcrib\w+|taking notes|listening|writing (?:\w+ )?down)",
    r"(?<!\bwe )(?<!\bi )(?<!\bthey )(?<!\byou )\b(?:do not|don't|dont|please not|never) (?:\w+ )?(?:write (?:this|that|it|anything|any of (?:this|it)|me|us|my \w+|our \w+) down|write down (?:this|that|it|anything|my|our|what)|take (?:any )?notes|record(?:$| ?,| please| anything)|write (?:this|that|it) down)\b",
    rf"\b(?:rather|prefer to|prefer) (?:talk|speak|deal|do (?:this|it)) (?:only )?(?:to|with) {_PEOPLE}\b",
    rf"\b(?:record\w*|transcrib\w*|{_IT}|note[- ]?tak\w+) (?:is|are|was) (?:not|n't) (?:okay|ok|fine|allowed|acceptable|good|welcome|permitted)\b|\b(?:is|are)n't (?:okay|ok|fine|allowed) to record\b|\b(?:record\w*|{_IT}|note[- ]?takers?) (?:is|are) (?:forbidden|prohibited|banned)\b",
    rf"\b(?:forbid\w*|prohibit\w*|bans?|banned|not allow\w*|n't allow\w*|not permit\w*|n't permit\w*)\b[^,.!?]{{0,30}}(?:{_BOT}|\brecord\w*|\bnote[- ]?tak\w+)|\bno[- ](?:ai|bots?|recordings?)[- ](?:polic(?:y|ies)|rules?)\b",
)  # fmt: skip
_MAYBE = _any(  # maybe about the assistant, and maybe not. So it asks
    r"\b(?:the two|two|both|just (?:the )?\w+) of us\b(?=.*$)(?<=us)|\b(?:rather|prefer|better|like)\b[^,.!?]{0,20}\b(?:just|only) (?:us|the two of us|you and me|between us)\b",
    rf"\b(?:do|have|go on|continue|call|talk|speak|comfortable|better|prefer|rather)\b[^,.!?]{{0,25}}\bwithout (?:it|that thing|this thing|{_ART}{_TAPE})(?= ?(?:[,:]|$|please))",
    rf"\b(?:want|get me|give (?:me|us)|like|need|prefer) (?:to (?:talk|speak|deal) (?:to|with) )?{_PEOPLE}(?= ?(?:[,:]|$|(?:please|here|now|instead|and not|not)\b))|\b(?:can|could|may) (?:i|we) (?:please )?(?:talk|speak) (?:to|with) {_PEOPLE}\b",
    r"\bnot (?:to|with) (?:you|a machine|an? (?:ai|bot|robot))\b|\band not (?:an? )?(?:machine|you|ai|bot|robot)\b|\brather (?:talk|speak) (?:to|with) (?!you\b)\w+(?: \w+)?(?: directly| himself| herself| in person)?$",
    r"\b(?:this|that|it) makes (?:me|us) (?:\w+ )?(?:uncomfortable|nervous|uneasy)\b|\b(?:creepy|spooky)\b|\b(?:i|we)(?: am|'m| are|'re) (?:\w+ )?(?:uncomfortable|uneasy)\b",
    rf"{_NOT}(?: \w+)? (?:okay|ok|fine|comfortable|happy|cool|good) (?:with|for) (?:this|that|it|me|us|you)(?= ?(?:[,:]|$|(?:at all|here|now|listening|being)\b))|\bsay no to (?:this|that|it|you)\b",
    r"^(?:(?:please|so|and|sorry|but|now) )*(?:this|that|it|all this|all of this|what (?:i|we) say)(?: conversation| call)? (?:is|should (?:stay|be|remain)|must (?:stay|be|remain)|stays|has to (?:stay|be)|needs to (?:stay|be)) (?:strictly |totally |very |completely )?(?:private|confidential|between us|secret)(?= ?(?:[,:]|$|and\b))|\boff the record\b",
    rf"{_NOT} want (?:this|that|it|any of (?:this|it)|anything)(?: \w+)? (?:to be )?(?:written|recorded|saved|stored|noted|transcribed|on tape)\b|\bnobody (?:should|may|must) (?:write|record|save)\b|\bis (?:this|that|it) (?:even |really )?(?:legal|allowed)\b[^.!?]{{0,25}}\b(?:record\w*|listen\w*|ai|bot|notes|transcri\w*)\b",
    rf"^(?:(?:please|just|now|ok|okay|so|then) )*(?:go|delete (?:that|this|it)|mute (?:yourself|it|{_ART}{_IT})|exclude it|remove it|stop it|kick (?:it|that thing|this thing|them) out|get (?:that|this) thing out){_END}|\byou can (?:go|go now|stop now)(?= ?(?:[,:]|$|(?:now|please|then)\b))",
    rf"{_ASK_YOU}(?:mute|lose|exclude|remove|delete) {_ART}{_IT}\b{_MADE}|{_NOT}(?: \w+){{0,2}}? (?:want|like|need)\b[^,.!?]{{0,20}}\b(?:machines?|notes)\b",
    r"\byou (?:have to|must|should|need to|can|may) go(?: now| please| away)*$|^(?:(?:please|just|now|ok|okay|hey|no|so) )*(?:shut|turn|switch) (?:it|that|this|(?:that|this|the) thing) off\b|\b(?:speak|talk) (?:to|with) \w+(?: \w+)? (?:only|alone)$|\b(?:speak|talk) only (?:to|with) (?!people|you|shops|clients|customers)\w+$",
    r"\b(?:my|our) privacy\b|\bprivate (?:call|meeting|conversation|talk)\b|\bwithout (?:a |any )?third part(?:y|ies)\b|\bnot welcome here\b|^bye,? (?:ro)?bot\b|(?:\bnot|n't) (?:allow|permit|accept|agree with|agree to|approve of) (?:this|that|it)$|\bdo we (?:really )?need (?:the|this|that|an?) (?:\w+ )?(?:ai|bot|robot|assistant)\b(?! (?:for|to|in the film)\b)",
    r"\b(?:not|never) asked (?:about|if|for)\b[^,.!?]{0,30}\b(?:notes|record\w*|this|consent)\b|\b(?:prefer|rather|like it if|better if) (?:that )?you (?:didn't|did not|don't|do not|wouldn't|stop\w*) (?:write|record|listen|take notes|note)\w*\b",
    r"^(?:nein,? )?ich will (?:das|dich|sie) nicht\b|\bbitte nicht aufnehmen\b",
)  # fmt: skip

# And what no list above knows: the assistant or the recording, and in the same sentence a word that is not friendly. One question too many does no
# harm, but somebody who does not want this has to be heard. "Do you use AI?" and "Are you recording this?" have no such word.
_NAMED = _any(rf"(?<!\bmy )(?<!\bour )(?<!\ban ){_BOT}|\ban ai\b", r"\b(?:record(?:ed|ing|s)?|transcri\w+|taking notes|note[- ]?tak\w+|listening(?: in)?)\b(?! studio)")
_UNFRIENDLY = _any(
    rf"{_NOT}\b|\bno\b|\bnone\b|\bwithout\b|\bstop\w*\b|\bend(?:s|ed)?\b|\bleav(?:e|es|ing)\b|\bget out\b|\bgone\b|\bstep out\b|\bi'm out\b|\bi am out\b|\bhang(?:ing)? up\b|\boff\b|\bdelet\w+|\berase\w*|\bremov\w+|\bproblem with\b|\bagainst\b|\bobject\w*",
    r"\b(?:hate|dislike|refuse|weird|strange|creepy|uncomfortable|annoying|illegal|unhappy|rude|awful|horrible|scary|bothers?|disturb\w*|concerned|worried|who let|who (?:invited|allowed)|why (?:is|are|do you) (?:there|have|you|this|it))\b",
)  # fmt: skip

_LEAD = r"^\W*(?:(?:um+|uh+|oh|ah|well|sorry|actually|hi|hello|hey|hm+|so|and|but|honestly|please|yes|yeah|look|i mean)\W+)*"
# Right after its first words a plain no is an answer to "If you do not want this, say so". Only when nothing else comes with it.
_PLAIN_NO = re.compile(
    rf"{_LEAD}(?:(?:no|nope|nah|no way|absolutely not|definitely not|certainly not|please don't|please do not|don't|do not|better not|rather not|not really|(?:i|we)(?:'d| would)? rather not|i(?:'d| would) prefer not(?: to)?|(?:i|we) (?:do not|don't)(?: want (?:this|that|it|you)(?: here)?| like (?:this|that|it))?"
    r"|not (?:for|with) (?:me|us)|not okay|not ok|not fine|thanks|thank you|please|sorry|really|leave|at all|this|here|now|assistant|sir|madam|but|and|not today|i'm sorry|i am sorry)\W*)+$", re.I)  # fmt: skip
_HAS_NO = re.compile(r"\b(?:no|nope|nah|not|don't|never|rather)\b|n't\b", re.I)
_SOON_NO = _any(
    rf"{_NOT}(?: \w+)? (?:okay|ok|fine|comfortable|happy|cool|good) (?:with|for) (?:this|that|it|me|us|you|the)\b(?! (?:film|video|day|time))|{_NOT} (?:\w+ )?(?:want|like) (?:this|that|it|you)(?: at all| here| now| please)?$|\b(?:do not|don't) want (?:this|that|you)(?: here)?\b(?! (?:film|video|one|lamp|to)\b)",
    rf"{_LEAD}(?:that's |that is |it's |it is |this is )?not (?:okay|ok|fine|good|cool)(?: (?:with|for) (?:me|us))?(?: at all)?\W*$",
)
_SOON_MAYBE = re.compile(rf"{_LEAD}(?:no|nope|nah)\W+(?:i|we) (?:\w+ )?(?:do not|don't|am not|'m not|are not|'re not|would not|wouldn't) (?:\w+ )?(?:think so|feel|like|want|sure|agree)\b", re.I)


def _sentences(text: str) -> list[str]:
    said = re.sub(r"\ba\. ?i\b\.?", "ai", rules.fold(text), flags=re.I)
    said = re.sub(r"([^\W\d_])\1{3,}", r"\1\1\1", said)
    return [s for x in re.split(r"[.!?;:\n]+", said) if (s := " ".join(x.strip(" ,-\"'").split()).lower())]


def against(text: str, soon: bool = False) -> str:
    """leave, ask or an empty string. `soon` is the moment right after it said who it is."""
    if (own := hindi.against(text, soon)) == "leave":
        return "leave"
    text = hindi.roman(text)
    some, maybe = _sentences(text), own == "ask"
    for said in some:
        rest = " ".join(_YES_REALLY.sub(" ~ ", said).split())
        here = not _THEIR_WORK.search(rest) or bool(_THIS_CALL.search(rest))
        if _CLEAR_ALWAYS.search(rest) and not (_THEIR_WORK.search(rest) and re.search(r"\bwrite\b|\bdelete\b", rest)) or here and _CLEAR.search(rest):
            return "leave"
        maybe = maybe or here and bool(_MAYBE.search(rest) or _NAMED.search(rest) and _UNFRIENDLY.search(rest))
    if soon and "?" not in text:
        whole = " ".join(some)
        if len(whole.split()) <= 12 and _HAS_NO.search(whole) and (_PLAIN_NO.search(whole) or any(_SOON_NO.search(" ".join(_YES_REALLY.sub(" ~ ", s).split())) for s in some)):
            return "leave"
        maybe = maybe or bool(_SOON_MAYBE.search(whole))
    return "ask" if maybe else ""


# Their answer to "Do you want me to leave the call?"
_STAY = _any(r"\bstay\b|\bkeep\b|\bgo on\b|\bcontinue\b|\bcarry on\b|\bgo ahead\b|\bremain\b", rf"{_NOT} (?:\w+ )?(?:leave|go|have to|need to|necessary)\b", r"^(?:\w+ )?(?:no|nope|nah)\b|\bno need\b|\bit's (?:fine|ok|okay|good)\b|\bnot you\b")  # fmt: skip
_GO = _any(
    r"^(?:(?:um+|uh+|oh|well|ah|sorry|hm+) )*(?:yes|yeah|yep|yup|please(?: do)?|i do|we do|correct|exactly|sure|of course|definitely|absolutely|right|ja|haan|i think so|if you can|if possible|okay|ok|that would be (?:\w+ )?(?:good|nice|great|better|best|kind)|it would be better|i would like that|i'd like that|i want that)\b",
    r"\bleave\b|\bgo now\b",
)  # fmt: skip


def says_leave(text: str) -> str:
    """Their answer to its question: leave, stay, or an empty string when this is about something else."""
    whole = " ".join(_sentences(text))
    if against(text) == "leave":
        return "leave"
    if own := hindi.says_leave(text):
        return own
    if _STAY.search(whole):
        return "stay"
    return "leave" if len(whole.split()) <= 12 and "?" not in text and _GO.search(whole) or against(text) else ""
