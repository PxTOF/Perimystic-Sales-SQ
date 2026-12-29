"""Hindi in a call, as captions write it: in its own letters or in English letters, often mixed with English.

The assistant must hear a no, a stop and a price in Hindi too, so these lists only make it more careful. Nothing here is ever spoken. The words
in Hindi letters are changed into English letters first, so that one list is enough for both. A word that is not on the list stays as it is."""

from __future__ import annotations

import re
import unicodedata

LETTERS = r"\u0900-\u0963\u0966-\u097f"  # of the Hindi alphabet, with its vowel signs
_KNOWN = """नहीं nahi|नही nahi|ना na|न na|मत mat|हाँ haan|हां haan|हा haan|जी ji|बिल्कुल bilkul|ठीक theek|कृपया kripya|प्लीज please|क्या kya|कौन kaun|कौनसा kaunsa|कौनसी kaunsi
कहाँ kahan|कहां kahan|कैसे kaise|कैसा kaisa|कैसी kaisi|कब kab|क्यों kyun|क्यूँ kyun|कितना kitna|कितने kitne|कितनी kitni|बताओ batao|बताइए bataiye|बताइये bataiye|बता bata|दिखाओ dikhao|दिखाइए dikhaiye
आप aap|आपको aapko|आपका aapka|आपकी aapki|आपके aapke|तुम tum|मैं main|मुझे mujhe|हम hum|हमें humein|हमको humko|मेरी meri|मेरा mera|मेरे mere|हमारी hamari|हमारा hamara|हमारे hamare|ये ye|यह yeh|इस is|इसे ise|इसको isko|वो woh
है hai|हैं hain|हो ho|हूँ hoon|हूं hoon|था tha|थी thi|का ka|की ki|के ke|को ko|से se|में mein|पर par|और aur|साथ saath|लिए liye|भी bhi|कोई koi|सब sab|सबकुछ sabkuch|तक tak|अब ab|यहाँ yahan|यहां yahan
करो karo|करिए kariye|कीजिए kijiye|कीजिये kijiye|करना karna|करनी karni|करें karein|करे kare|कर kar|करते karte|करती karti|करता karta|दो do|दीजिए dijiye|दीजिये dijiye|दे de|देना dena|लो lo|लीजिए lijiye|लेना lena|लेते lete
रहे rahe|रही rahi|रहा raha|रहो raho|रहिए rahiye|रहने rehne|रुको ruko|रुकिए rukiye|रुक ruk|बस bas|चुप chup|बंद band|बन्द band|जाओ jao|जाइए jaiye|जाइये jaiye|जाए jaye|चले chale|निकल nikal|निकलो niklo|निकालो nikalo|निकाल nikal|निकलिए nikaliye
हटाओ hatao|हटा hata|हटाइए hataiye|बाहर bahar|छोड़ chhod|छोड़ो chhodo|मिटा mita|मिटाओ mitao|डिलीट delete|चाहिए chahiye|चाहिये chahiye|चाहता chahta|चाहती chahti|चाहते chahte|बात baat|आवाज awaaz|लिखो likho|लिखिए likhiye|लिखना likhna|लिख likh|लिखते likhte|रखो rakho|रखना rakhna|सुनो suno|सुन sun
दिक्कत dikkat|परेशानी pareshani|प्रॉब्लम problem|समस्या samasya|पसंद pasand|इंसान insaan|इन्सान insaan|आदमी aadmi|बोल bol|एआई ai|ए.आई ai|बॉट bot|बोट bot|रोबोट robot|मशीन machine|कंप्यूटर computer|असिस्टेंट assistant|रिकॉर्ड record|रिकॉर्डिंग recording|रिकार्ड record|रिकार्डिंग recording|नोट note|नोट्स notes|कॉल call|मीटिंग meeting
फिल्म film|फ़िल्म film|वीडियो video|विडियो video|रील reel|फोटो photo|वेबसाइट website|दुकान dukaan|स्क्रिप्ट script|बनाते banate|बना bana
पैसा paisa|पैसे paise|रुपया rupaya|रुपये rupaye|रुपए rupaye|दाम daam|कीमत keemat|खर्च kharch|खर्चा kharcha|सस्ता sasta|सस्ते saste|महंगा mehnga|महँगा mehnga|मुफ्त muft|फ्री free|छूट chhoot|डिस्काउंट discount|कम kam|ज्यादा zyada|हजार hazaar|लाख lakh|करोड़ crore|बजट budget|लगेगा lagega|लगेंगे lagenge|लोगे loge|लेंगे lenge|चार्ज charge
पक्का pakka|पक्की pakki|फाइनल final|तय tay|वादा vaada|गारंटी guarantee|मंजूर manzoor|डील deal|कन्फर्म confirm
आज aaj|कल kal|परसों parson|हफ्ते hafte|हफ्ता hafta|महीने mahine|महीना mahina|अगले agle|अगला agla|तारीख tareekh|बजे baje|दिन din|सोमवार somvar|मंगलवार mangalvar|बुधवार budhvar|गुरुवार guruvar|शुक्रवार shukravar|शनिवार shanivar|रविवार ravivar|दिवाली diwali|दीवाली diwali|होगा hoga|मिलेगा milega|मिलते milte|मिलेंगे milenge"""


def _plain(word: str) -> str:
    """The dot below a letter is written by some captions and left out by others."""
    return unicodedata.normalize("NFD", word).replace("\u093c", "")


_WORD = {_plain(a): b for a, _, b in (x.strip().partition(" ") for x in _KNOWN.replace("\n", "|").split("|"))}
_HAS = re.compile(r"[\u0900-\u097f]")
_FROM = re.compile(rf"[{LETTERS}]+")


def roman(text: str) -> str:
    """The same line with the known Hindi words in English letters, normal numbers and a normal full stop. A line without Hindi letters stays as it is."""
    if not _HAS.search(text):
        return text
    text = re.sub(r"[\u0966-\u096f]", lambda m: str(ord(m[0]) - 0x966), re.sub(r"[\u0964\u0965]", ". ", _plain(text)))
    text = re.sub(r"ए\.? ?आई\b\.?", "ai", text)
    return unicodedata.normalize("NFC", _FROM.sub(lambda m: _WORD.get(m[0], m[0]), text))


def _any(*parts: str) -> re.Pattern[str]:
    return re.compile("|".join(parts), re.I)


# A no to the assistant, the recording or the notes ------------------------------------------------------------------------

_NO = r"(?:mat|na|nahi|nahin|nahii|nhi|nai)"
_DO = r"(?:karo|kar do|kardo|karna|karni|kariye|karie|kijiye|kijie|karein|karen|kare|kar dijiye|kar de|lo|lena|lijiye|likho|likhna|likhiye|rakho|rakhna|rakhiye|chalao|chalana|use karo|chahiye|chahie|chaiye|chahta|chahti|chahte|pasand)"
_BOT = r"(?:ai|bots?|robots?|assistants?|machine|note ?taker)"
_IT = rf"(?:{_BOT}|record(?:ing|ed)?|transcri\w+|notes?)"
_FINE = _any(  # these sound like a no, but they are a yes
    rf"\bkoi (?:dikkat|problem|pareshani|baat|issue|samasya|tension) {_NO}(?: hai| h)?\b|\b(?:dikkat|problem|pareshani) {_NO} (?:hai|h)\b|\bband {_NO} \w+",
)  # fmt: skip
_WORK = _any(r"\b(?:film|video|reel|clip|photo|poster|music|script|website|shop|dukaan|scene|studio|ad|product)s?\w* (?:mein|me|main|ke|ka|ki|ko|par|pe)\b", rf"\b{_BOT} (?:wal\w+ )?(?:film|video|reel|photo|image|music|voice)s?\b")
_LEAVE = _any(
    rf"\b{_IT}\b (?:\w+ ){{0,2}}?{_NO} {_DO}\b|\b{_NO} (?:record|transcribe|note) (?:karo|kariye|kijiye|karna|karein)\b|\b(?:ye|yeh|isko|ise|meri baat\w*|hamari baat\w*) (?:{_NO} (?:likho|likhna|likhiye)|(?:record|note|save) {_NO} \w+)\b",
    rf"\b{_IT}\b (?:ko |ka |yahan se )?(?:(?:band|off|bahar|delete) (?:kar\w*|kijiye|kijie|nikal\w*)|(?:hata|hatao|hataiye|hatado|nikal|nikalo|nikaliye)\b)",
    rf"\b{_BOT} (?:se|ke saath|ke sath) (?:baat )?{_NO}\b|\b(?:meri|hamari|mera|hamara) (?:baat|baatein|awaaz|awaz|data)\b (?:\w+ )?(?:{_NO} (?:save|record|rakho|rakhna|likho)|delete|mita\w*)",
    r"\b(?:sab|sabkuch|sab kuch|recording|notes) (?:delete|mita) (?:kar|do|dijiye|karo)\b|\b(?:aap|tum|please|ab|abhi) (?:chale |nikal |bahar )?(?:jao|jaiye|jaao)\b|^(?:chale|nikal|bahar) (?:jao|jaiye|jaao)\b|\bcall (?:se (?:nikal|bahar)|chhod|chod)\w*",
)  # fmt: skip
_MAYBE = _any(
    rf"\b{_IT}\b[^.!?]{{0,40}}\b(?:nahi|nahin|nhi|dikkat|problem hai|kyun|kyon|pareshani|galat)\b|\b(?:nahi|nahin|nhi)\b[^.!?]{{0,25}}\b{_BOT}\b|\b(?:insaan|insan|aadmi) se (?:hi )?baat\b|\bkisne (?:bulaya|add kiya)\b",
)  # fmt: skip
_PLAIN_NO = re.compile(rf"^(?:(?:ji|sorry|please|kripya|bhai|sir|madam|hum|humein|mujhe|main|ye|yeh|hai|bilkul|{_NO}|chahiye|pasand|chahte|chahta|chahti|theek|karo|kijiye)\W*)+$", re.I)


def _sentences(text: str) -> list[str]:
    said = re.sub(r"\ba\. ?i\b\.?", "ai", roman(text), flags=re.I)
    return [s for x in re.split(r"[.!?;:\n]+", said) if (s := " ".join(re.sub(r"[,\"'-]+", " ", x).lower().split()))]


def against(text: str, soon: bool = False) -> str:
    """leave, ask or an empty string, like no_ai.against. `soon` is the moment right after it said who it is."""
    maybe = False
    for said in _sentences(text):
        rest = " ".join(_FINE.sub(" ~ ", said).split())
        if _WORK.search(rest) and not re.search(r"\b(?:is|this) call\b", rest):
            continue
        if _LEAVE.search(rest) or soon and "~" not in rest and "?" not in text and re.search(rf"\b{_NO}\b", rest) and _PLAIN_NO.match(rest):
            return "leave"
        maybe = maybe or bool(_MAYBE.search(rest))
    return "ask" if maybe else ""


_NAHI = re.compile(r"^(?:(?:ji|bilkul|please|no|nahi|nahin|nhi)(?: |$))*(?:nahi|nahin|nhi)(?: |$)")
_GO = r"(?:jao|jaiye|jaao)"
_AWAY = rf"(?:{_GO}|leave|exit|go(?! on\b| ahead\b)|get (?:out|lost)|hang up|bahar|nikal\w*|hata\w*|band (?:kar\w*|kijiye|kijie))"


def says_leave(text: str) -> str:
    """Their answer to "Do you want me to leave the call?": leave, stay or an empty string. "Nahi, please leave" is no "stay"."""
    whole = " ".join(_sentences(text))
    rest = _NAHI.sub("", whole)
    if re.search(rf"\b{_AWAY if rest != whole else _GO}\b|^chah?iye\b", rest) and not re.search(rf"\b(?:{_NO}|ruk) {_AWAY}\b|(?:\bnot|\bnever|\bno need to|n[' ]?t\b) (?:\w+ )?{_AWAY}\b", rest):
        return "leave"
    if rest != whole or re.search(rf"\brehne do\b|\bruko\b|\brukiye\b|\bruk jao\b|\braho\b|\brahiye\b|\b{_NO} (?:jao|jaiye)\b", whole):
        return "stay"
    return "leave" if re.fullmatch(r"(?:(?:ji|haan|haanji|han|bilkul|theek|hai|please|kripya)(?: |$))+", whole) and whole != "hai" else ""


# What only the owner decides, and what is a question ------------------------------------------------------------------------

_DAYS = r"(?:som|mangal|budh|guru|veer|shukr?a?|shani|ravi|it)w?(?:v|w)aa?r"
_YOURS = {
    "price": _any(
        r"\b(?:paisa|paise|rupaya|rupaye|rupay|rupaiya|rupees?|daam|keemat|kimat|qeemat|kharch\w*|sasta|sasti|saste|mehn?ga|mehengi?|mahanga|muft|chhoot|chhut)\b",
        r"\bkitn[aei]\b (?:\w+ )?(?:lagega|lagenge|lagta|loge|lenge|lete|charge|padega|hoga|ka hai|ki hai|ke hain|dena|doge|denge)\b|\bkitne (?:ka|mein|me)\b|\bkam (?:kar\w*|mein|me|karke|ho sakta)\b|\bfree (?:mein|me)\b|\b\d+ ?(?:hazaa?r|lakh|crore)\b",
    ),
    "deal": _any(r"\b(?:pakk[aie]|manzoor|manjoor|vaada|waada|wada)\b|\b(?:final|confirm|deal|done|tay) (?:kar\w*|hai|ho gaya|samjh\w+|raha)\b"),
    "date": _any(rf"\b(?:kal|parson|parso|tareekh|tarikh|baje)\b|\b{_DAYS}\b|\b(?:agle|agla|is|isi|har) (?:hafte|hafta|mahine|mahina|din)\b|\bkab (?:tak|milega|doge|denge|hoga|kar\w*|mil\w*|de|start|shuru)\b|\b(?:aaj|diwali|\d+ din) (?:hi|tak|mein|me|se)\b"),
}  # fmt: skip
_ASKS = _any(r"\b(?:kya|kaun|kaun ?s[aie]|kahan|kaise|kais[ai]|kab|kyun|kyon|kitn[aei]|batao|bataiye|bataye|bata do|dikhao|dikhaiye|dikha do)\b")
_WHO = _any(
    r"\b(?:aap|tum|tu|yeh?|kya)\b(?![^.!?]{0,25}\b(?:paas|use|se)\b)[^.!?]{0,25}\b(?:robot|bot|ai|machine|computer|insaan|insan|asli aadmi)\b(?= (?:ho|hai|hain|kya|se)\b|\W*$)|\b(?:aap|tum) kaun\b|\bkaun (?:bol|baat kar)\w* rah\w+|\b(?:robot|bot|ai|machine) (?:hai|ho|hain) kya\b",
)  # fmt: skip
_NOTED = _any(r"\bkya\b[^.!?]{0,40}\b(?:record\w*|likh|note|notes|transcri\w+|sun)\b[^.!?]{0,15}\b(?:rah\w+|hoti|hota|hogi|hoga|karte|karta)\b|\b(?:record\w*|likh) (?:ho |kar )?rah\w+ (?:hai|ho|hain) kya\b")
SMALL_WORDS = frozenset(
    "nahi nahin aap aapko aapka aapki aapke tum hum main mujhe humein mera meri mere hamara hamari hai hain hoon tha thi ka ki ke ko mein kya kaun kahan kaise kab kyun kitna kitne kitni"
    " aur lekin magar yeh woh karo karna karte karta karti kar rahe rahi raha chahiye baat bhi koi sab abhi phir bahut accha acha theek haan batao bataiye liye saath wala wali wale".split()
)  # fmt: skip


def points(text: str) -> dict[str, str]:
    """price, deal and date with their words, when the line speaks about one in Hindi."""
    said = roman(text)
    return {name: m[0] for name, rx in _YOURS.items() if (m := rx.search(said))}


def asks(text: str) -> bool:
    return bool(_ASKS.search(roman(text)))


def asks_who(text: str) -> bool:
    return bool(_WHO.search(" ".join(roman(text).lower().split())))


def asks_notes(text: str) -> bool:
    return bool(_NOTED.search(" ".join(roman(text).lower().split())))
