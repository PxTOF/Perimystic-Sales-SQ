"""What is left after a call: a short summary and a note about the client. An AI writes it only after your click, from the lines of the call.

Code checks each piece against the lines, and what nobody said is dropped. The app agrees to nothing here: when a point is about a price, a day
or a deal, the exact words stand there in place of the words of the AI. It is a draft that you read and copy. Nothing goes to anybody.

The questions that nobody could answer stand here too, so you can answer them. Nothing is saved without your button."""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any

import httpx

from . import approval, call, clock, db, exclusions, known, lanes, memory, no_ai, profile, replies, rules, teach, ways
from .approval import Refused
from .profile import Profile

PART, MOST_PARTS, MOST_POINTS = 6000, 10, 10  # letters of one question to the AI, the most questions, and the points in the whole summary
MOST_TEXT = 300
FIELDS = ("person", "role", "brand", "sells", "city", "requirement", "budget", "deadline", "approver")
EXACT = ("requirement", "budget", "deadline")  # the words of the client, one unbroken piece
LABELS = {"person": "Person", "role": "What this person does", "brand": "Company", "sells": "They sell", "city": "City", "requirement": "They want", "budget": "Budget",
          "deadline": "They need it", "approver": "Who says yes on their side", "email": "Email", "phone": "Phone", "links": "Links"}  # fmt: skip
ASKED = ("requirement", "budget", "deadline", "approver", "email")  # what you want to know after a first call
DRAFT = "An AI wrote this from the lines of the call. It is a draft. Nothing here is agreed. Only you decide a price, a day and a deal."
NO_AI = "No AI is connected that may read a call. Pick one on Connect your brain first."
OFF = "No AI is ready now, so there is no summary. Look at Connect your brain, or try again later. Your notes are still there."


# May an AI read this call? ------------------------------------------------------------------------------------------------


def goes_to() -> str:
    """Who gets the lines when you press the button, or an empty string when nobody can."""
    return " or to ".join(call.readers("call_summary"))


def why_not(conn: sqlite3.Connection, call_id: int) -> str:
    """Why no AI may read this call, or an empty string. Everybody in it must have heard that an AI may read, and nobody may have said no."""
    c = db.one(conn, "SELECT * FROM calls WHERE id=?", call_id)
    if not c or not c["ended_at"]:
        return "End the call first." if c else "This call is gone."
    if j := db.one(conn, "SELECT why FROM joins WHERE call_id=?", call_id):
        first = db.scalar(conn, "SELECT body FROM spoken WHERE call_id=? AND kind='intro' AND state='said'", call_id) or ""
        if j["why"] == "objection":
            return "Somebody did not want an AI in this call, so no AI reads it."
        if "online AI may read" not in first:
            return "The first words in this call did not say that an online AI may read parts, so no AI reads it."
    if not c["told_at"]:
        return "You did not press I told them in this call, so no AI reads it."
    try:
        if call._barred(conn, c["brand_id"]):
            return f"{call.ON_LIST} So no AI reads this call."
    except ValueError as broken:
        return str(broken)
    no = _no(db.rows(conn, "SELECT who, name, text FROM call_lines WHERE call_id=? ORDER BY id", call_id))  # also what they said before they knew
    if "leave" in no:
        return "Somebody did not want an AI or notes in this call, so no AI reads it."
    if "ask" in no and not j:  # the assistant asks them itself what they meant. Here nobody did
        return "Maybe somebody did not want an AI or notes in this call, so no AI reads it."
    return "" if _rows(conn, c) else "Nothing was said after everybody knew about the AI."


def _no(rows: Iterable[Mapping[str, Any]]) -> set[str]:
    """What no_ai hears in the lines of the other side. Captions cut a sentence into two lines, so an open end is read with the next line."""
    out, held, name = set(), "", None
    for r in rows:
        if r["who"] in call.THEIRS:
            out |= {no_ai.against(r["text"]), no_ai.against(f"{held} {r['text']}") if held and name == r["name"] else ""}
            held, name = "" if re.search(r"[.!?\u0964]\W*$", r["text"]) else r["text"], r["name"]
    return out


def _rows(conn: sqlite3.Connection, c: Mapping[str, Any]) -> list[sqlite3.Row]:
    """The lines from the moment when they knew about the AI. Your own quick notes are only for you."""
    return db.rows(conn, "SELECT * FROM call_lines WHERE call_id=? AND who<>'note' AND at>=? ORDER BY id", c["id"], c["told_at"])


def _open_rows(rows: Iterable[sqlite3.Row], me: Profile) -> list[sqlite3.Row]:
    """Without a line that names somebody of your do-not-contact list, holds a number of your price range or tries to give orders to an AI."""
    return [r for r in rows if not call._stays_here(r["text"], me) and not replies.ORDERS.search(rules.fold(r["text"]))]


def _speaker(r: Mapping[str, Any]) -> str:
    return "Our AI assistant" if r["name"] == call.ASSISTANT else "We" if r["who"] == "me" else "They"


def _parts(rows: list[sqlite3.Row]) -> tuple[list[str], bool]:
    """(the lines in parts that are short enough, is something left out). In a very long call the start and the end say the most."""
    parts, held = [], ""
    for r in rows:
        line = f"{_speaker(r)}: {lanes.masked(' '.join(r['text'].split()))}"
        if held and len(held) + len(line) > PART:
            parts.append(held)
            held = ""
        held = f"{held}\n{line}" if held else line
    parts += [held] if held else []
    keep = MOST_PARTS // 2
    return (parts, False) if len(parts) <= MOST_PARTS else (parts[:keep] + parts[-keep:], True)


# What was really said -------------------------------------------------------------------------------------------------------

_NONE = re.compile(r"^(?:null|none|nil|n/?a|unknown|not (?:said|given|known|mentioned|clear)(?: yet)?|no (?:budget|deadline)|[-?. ]*)$", re.I)
_DIGITS = {0x966 + n: str(n) for n in range(10)}  # the numbers of Hindi


def _flat(text: str) -> list[str]:
    """The words, so that a big letter, a comma or a sign makes no difference. "5k" is not found in "15k"."""
    text = re.sub(r"(?<=\d),(?=\d{2,3}(?!\d))", "", rules.fold(text).casefold().translate(_DIGITS))
    return re.findall(r"[\w\u0900-\u097f]+", re.sub(r"(\d) k\b", r"\1k", text.replace("'", "")))


class Said:
    """What was said, turn by turn. Captions cut one sentence into pieces, so the lines of one speaker belong together."""

    def __init__(self, rows: Iterable[Mapping[str, Any]], known: str = "") -> None:
        """`known` are more names that may stand in a point, like yours and the one of the brand."""
        self.turns: list[dict[str, Any]] = []
        for r in rows:
            who, text = (_speaker(r), r["name"]), lanes.masked(r["text"])
            if self.turns and self.turns[-1]["who"] == who:
                self.turns[-1]["text"] += f" {text}"
            else:
                self.turns.append({"who": who, "text": text})
        for t in self.turns:
            t["flat"] = f" {' '.join(_flat(t['text']))} "
        self.theirs = [t for t in self.turns if t["who"][0] == "They"]
        self.names = sorted({t["who"][1] for t in self.theirs if t["who"][1] and t["who"][1] != "Someone"})
        self.words = set(" ".join(t["flat"] for t in self.theirs).split()) | set(_flat(" ".join(self.names)))
        self.all = self.words | set(" ".join(t["flat"] for t in self.turns).split()) | set(_flat(known))

    def turn(self, quote: str, theirs: bool = False) -> dict[str, Any] | None:
        """The turn that holds these words in one piece, the last one first."""
        want = " ".join(_flat(quote))
        return next((t for t in reversed(self.theirs if theirs else self.turns) if want and f" {want} " in t["flat"]), None)


def _word(value: Any) -> str:
    text = call._clean(value if isinstance(value, str) else str(value) if type(value) in (int, float) else "")[:MOST_TEXT].strip("\"' ")
    return "" if _NONE.match(text) else text


_DOES = re.compile(r"(?:is|was|has|had|wants?|needs?|said|says|asked|asks|likes?|makes?|sells?|knows?|thinks?|will|decides?|pays?|works?)\b", re.I)
_NOBODY = frozenset("this these those it nobody somebody everybody everything something nothing one everyone someone each our my your their".split())


def strange(text: str, words: set[str], names: bool = True) -> bool:
    """Does it hold an address, a link or a name that is not in `words`? The first word of a sentence always has a big letter, so
    it counts only when it does something, like in "Nike wants a film"."""
    first, pieces = True, rules.fold(text).split()
    for piece, then in zip(pieces, [*pieces[1:], ""], strict=True):
        word = re.sub(r"'s?$", "", piece.strip("\"'.,;:!?()"))
        name = names and word[:1].isupper() and word not in ("I", "AI", "We", "They") and (not first or bool(_DOES.match(then)) and word.casefold() not in replies._ENGLISH | _NOBODY)
        if (name or re.search(r"\w[.@/]\w", word)) and not set(_flat(word)) <= words:
            return True
        first = bool(re.search(r"[.!?:=][\"')]*$", piece))
    return False


_THEY = re.compile(r"\b(?:they|he|she|the (?:client|company|brand|other side))\b", re.I)


def points(found: Any, said: Said, listed: list[dict[str, str]]) -> list[str]:
    """The points whose quote was really said. A point about a price, a day or a deal, or with a name or an address
    that nobody said, becomes these exact words."""
    out: list[str] = []
    for x in found if isinstance(found, list) else []:
        text, quote = (_word(x.get(k)) for k in ("text", "quote")) if isinstance(x, dict) else ("", "")
        t = said.turn(quote)
        if not text or not t or len(_flat(quote)) < min(2, len(t["flat"].split())) or rules.numbers(text) - rules.numbers(t["text"]):
            continue
        if call.points(text) or call.points(_THEY.sub("we", text)) or strange(text, said.all) or replies.ORDERS.search(rules.fold(text)):
            text = f'{t["who"][0]} said: "{quote}"'
        if text not in out and not exclusions.named_in(text, listed):
            out.append(text)
    return out


def client(found: Any, said: Said, listed: list[dict[str, str]]) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """(what they told you, what the AI wrote down but nobody said). `exact` says if it is one unbroken piece of their own words."""
    out, unclear = {}, []
    for name in FIELDS:
        text = _word(found.get(name)) if isinstance(found, dict) else ""
        if not text:
            continue
        exact = bool(said.turn(text, theirs=True))
        words = _flat(text)
        good = exact if name in ("budget", "deadline") else exact or bool(words) and all(w in said.words for w in words)
        if name == "requirement" and not good:  # other words for what they want are kept, and the note says so. A sum or a promise in them is not
            good = not call.points(text) and not strange(text, said.words) and not (rules.numbers(text) - rules.numbers(" ".join(said.words))) and len(set(words) & said.words) * 2 >= len(words)
        if good and not exclusions.named_in(text, listed):
            out[name] = {"text": text, "exact": exact}
        else:
            unclear.append(name)
    return out, unclear


# An email, a phone number and a link never go to the AI. Code finds them on this Mac, and only where they were said ------------------

_MAIL = re.compile(r"(?<![\w.+-])[\w.+-]*\w@(?:[a-z0-9-]+\.)+[a-z]{2,}(?!\w)", re.I)
_TOP = r"(?:com|in|co|net|org|shop|store|io|studio|design|art|eu|uk|de|fr|es|pt|nl|us|biz|info|me)"
_LINK = re.compile(rf"(?<![\w.@+-])(?:https?://)?(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)*\.{_TOP}(?![\w-])(?:/[\w./?=&%-]*)?|(?<![\w.])@[a-z0-9_.]{{3,30}}\b", re.I)
_NO_NAME = (  # words before "at claymoon.example.com" that are no mailbox
    r"(?!(?:look|looking|see|check|visit|find|us|me|them|him|her|you|it|this|that|one|both|all|some\w+|any\w+|every\w+|is|are|we|were|was|here|there|now|still|also|only|always|best|open|live|online|work|works|based|sell|available"
    r"|order|website|site|page|store|shop|buy|out|up|on|mail|email|e-mail|address|write|reach)\b)"
)


def _signs(text: str) -> str:
    """ "mira at the rate claymoon dot example dot com" as people write it. A plain "at" counts only in a line that speaks about an address, and
    only right behind words like "my email is" or "write to"."""
    text = re.sub(r"\s*\bat the rate(?: of)?\b\s*", "@", rules.fold(text).casefold())
    text = re.sub(r"\s+(?:dot|\u0921\u0949\u091f)\s+", ".", text)
    text = re.sub(r"\s+underscore\s+", "_", re.sub(r"\s+(?:dash|hyphen)\s+", "-", text))
    if re.search(r"\b(?:e-?mail|mail|address|write to)\b", text):
        text = re.sub(rf"\b(is|it's|to|mail|address)([ :,]+){_NO_NAME}([\w.+-]*\w) at ((?:[a-z0-9-]+\.)+[a-z]{{2,}})", r"\1\2\3@\4", text)
    return text


def contacts(rows: Iterable[Mapping[str, Any]]) -> dict[str, list[dict[str, str]]]:
    """{"email", "phone", "links"}: each thing that the other side said, with their line, because captions mishear letters."""
    out: dict[str, list[dict[str, str]]] = {"email": [], "phone": [], "links": []}
    for r in rows:
        if r["who"] not in call.THEIRS:
            continue
        text = _signs(r["text"])
        found = {"email": _MAIL.findall(text), "phone": [m[0] for m in lanes._PHONE.finditer(rules.fold(r["text"]).translate(_DIGITS))], "links": _LINK.findall(_MAIL.sub(" ", text))}
        for name, some in found.items():
            for x in some:
                if len(out[name]) < 3 and x not in [y["text"] for y in out[name]]:
                    out[name].append({"text": x.strip(". "), "line": r["text"]})
    return out


# The summary ----------------------------------------------------------------------------------------------------------------


def sum_up(conn: sqlite3.Connection, call_id: int, *, http: httpx.BaseTransport | None = None) -> str:
    """Asks the AI and keeps what stands the checks. Only your own button does this. Raises ValueError with plain words."""
    if why := why_not(conn, call_id) or ("" if goes_to() else NO_AI):
        raise Refused(why)
    c, me, listed = db.one(conn, "SELECT * FROM calls WHERE id=?", call_id), profile.load(), exclusions.read()
    assert c
    rows = _rows(conn, c)
    open_rows = _open_rows(rows, me)
    parts, cut = _parts(open_rows)
    if not parts:
        raise Refused("Each line of this call names something private, so no AI reads it.")
    brand = db.scalar(conn, "SELECT name FROM brands WHERE id=?", c["brand_id"]) or ""
    said, most = Said(open_rows, f"{me.owner_name} {me.brand_name} {brand}"), max(2, MOST_POINTS // len(parts))
    body: dict[str, Any] = {"points": [], "next": [], "client": {}, "unclear": [], "cut": cut, "kept": len(rows) - len(open_rows), "heard": any(r["who"] == "heard" for r in rows)}
    model, smelled = "", 0
    for part in parts:
        try:
            got = lanes.ask("call_summary", "call_summary.v1", {"owner_name": me.owner_name or "the owner", "brand_name": me.brand_name or "a small company", "sells": me.sold or "not known",
                                                                 "most": most, "lines": part}, http=http)  # fmt: skip
        except lanes.LanesOff:
            raise ValueError(OFF) from None
        model = got.model
        if lanes.orders(got):
            smelled += 1
            continue
        for name in ("points", "next"):
            body[name] += [x for x in points(got.get(name), said, listed)[:most] if x not in body["points"] + body["next"]]
        found, unclear = client(got.get("client"), said, listed)
        body["client"] |= found  # when they changed an answer, the last one counts
        body["unclear"] = [x for x in dict.fromkeys([*body["unclear"], *unclear]) if x not in body["client"]]
    if smelled == len(parts):
        raise ValueError("The lines of this call may hold orders for an AI, so there is no summary. Read the notes yourself.")
    body |= {"orders": bool(smelled), "names": said.names} | contacts(rows)
    text = _text(c, brand, body)
    with approval._together(conn):
        now = [r["id"] for r in _rows(conn, c)]
        if not db.one(conn, "SELECT 1 FROM calls WHERE id=?", call_id) or now != [r["id"] for r in rows] or why_not(conn, call_id):
            raise Refused("This call was changed or deleted in the meantime, so the summary was thrown away.")
        conn.execute("INSERT OR REPLACE INTO call_sums VALUES (?,?,?,?,?)", (call_id, json.dumps(body, ensure_ascii=False), text, model, clock.iso()))
    call._note_again(conn, call_id, *call._note_of(conn, call_id))  # the note that the app saved by itself gets it too, but not one that you changed
    return "The summary of the call is there. Read it before you use it."


def _text(c: Mapping[str, Any], brand: str, body: Mapping[str, Any]) -> str:
    """The draft as you read and copy it."""
    dots = lambda head, some: ["", head, *(f"- {x}" for x in some)] if some else []
    told, known = [], body["client"]
    if "person" not in known and body["names"]:
        told.append(f"{LABELS['person']}: {', '.join(body['names'])}")
    for name in FIELDS:
        if x := known.get(name):
            own = f'"{x["text"]}"' if name in EXACT and x["exact"] else x["text"]
            told.append(f"{LABELS[name]}{'' if x['exact'] or name != 'requirement' else ' (not their exact words)'}: {own}{'. You decide this' if name in ('budget', 'deadline') else ''}")
    told += [f"{LABELS[name]}, as it was heard: {', '.join(x['text'] for x in body[name])}" for name in ("email", "phone", "links") if body[name]]
    missing = [name for name in ASKED if name not in known and not body.get(name) and name not in body["unclear"]]
    words = {"requirement": "what they want", "budget": "their budget", "deadline": "when they need it", "approver": "who says yes on their side", "email": "their email"}
    out = [f"Summary of the call{f' with {brand}' if brand else ''}, {c['started_at'][:10]}", DRAFT]
    out += dots("What it was about:", body["points"]) + dots("What they told you:", told)
    out += ["", f"Not said yet: {', '.join(words[x] for x in missing)}."] if missing else []
    out += ["", f"Not clear, so look at the lines: {', '.join(LABELS[x].lower() for x in body['unclear'])}."] if body["unclear"] else []
    out += dots("What may come next:", body["next"])
    left = ["The call was long, so the AI did not read its middle."] if body["cut"] else []
    left += [f"{body['kept']} line{'' if body['kept'] == 1 else 's'} stayed on this Mac, because of a private name, a number of your price range or orders for an AI."] if body["kept"] else []
    left += ["One part may hold orders for an AI, so it was left out."] if body["orders"] else []
    left += ["The microphone does not know who speaks. Some of these words may be your own."] if body["heard"] else []
    return "\n".join([*out, *([""] if left else []), *left])


def view(conn: sqlite3.Connection, c: Mapping[str, Any]) -> dict[str, Any]:
    """What the page shows about the summary of one finished call."""
    s, why = db.one(conn, "SELECT * FROM call_sums WHERE call_id=?", c["id"]), why_not(conn, c["id"])
    return {"text": s["text"] if s else "", "by": lanes.label(s["made_by"]) if s else "", "why": why, "to": "" if why else goes_to(), "no_ai": NO_AI, "id": c["id"],
            "brand": c["brand"], "brand_id": c["brand_id"], "email": json.loads(s["body"])["email"] if s else []}  # fmt: skip


def contact(conn: sqlite3.Connection, call_id: int, brand_id: int) -> dict[str, str]:
    """The person of this call for the form of the brand, with the line they said. Nothing is saved before you press the button there."""
    s = db.one(conn, "SELECT s.body FROM call_sums s JOIN calls c ON c.id=s.call_id WHERE c.id=? AND c.brand_id=?", call_id, brand_id)
    if not s:
        return {}
    body = json.loads(s["body"])
    field = lambda name: body["client"].get(name, {}).get("text", "")
    mail = body["email"][0] if body["email"] else {"text": "", "line": ""}
    return {"contact_name": field("person") or (body["names"][0] if len(body["names"]) == 1 else ""), "contact_role": field("role"), "contact_email": mail["text"], "line": mail["line"]}


# What your Brain can learn from it ----------------------------------------------------------------------------------------

LATER = "taught_calls"  # the note with the newest call for which you pressed Not now
MOST_OPEN, DAYS = 8, 14  # questions of one call, and how long Home speaks about a call


def _own_words(conn: sqlite3.Connection, call_id: int) -> dict[str, str]:
    """{their question: what you answered in your own words}. Words that you typed while the assistant was in the call belong to the last question
    before them. You see both and can change both before you save."""
    out = {r["text"]: r["body"] for r in db.rows(
        conn, "SELECT l.text, s.body FROM call_says s JOIN call_lines l ON l.id=s.line_id WHERE s.call_id=? AND s.status='said' AND s.made_by='you' AND l.yours='[]' ORDER BY s.id", call_id)}  # fmt: skip
    for s in db.rows(conn, "SELECT body, at FROM spoken WHERE call_id=? AND kind='typed' AND state='said' ORDER BY id", call_id):
        r = db.one(conn, "SELECT text, yours FROM call_lines WHERE call_id=? AND who IN ('them','heard') AND at<=? ORDER BY id DESC LIMIT 1", call_id, s["at"])
        if r and r["yours"] == "[]" and r["text"] not in out:
            out[r["text"]] = s["body"]
    return out


def to_teach(conn: sqlite3.Connection, call_id: int, me: Profile) -> list[dict[str, str]]:
    """What they asked in this call and your Brain has no saved answer to: {ask, own, to}. `own` are your own words, when you answered it
    yourself. A question about a price, a day or a deal is never here."""
    brand_id = db.scalar(conn, "SELECT brand_id FROM calls WHERE id=?", call_id)
    try:
        if call._barred(conn, brand_id):
            return []
        listed = exclusions.read()
    except ValueError:  # the page says on top that the list cannot be read
        return []
    own, more, out = _own_words(conn, call_id), ways.load(conn), []
    for text in dict.fromkeys([*call._open_questions(conn, call_id), *own]):
        ask = known.the_question(text)[: memory.MOST_ASKED]
        if len(re.findall(r"[^\s?!.,]+", ask)) < 3:  # "Why?" and "You what?" belong to the line before
            continue
        if call.wants_answer(ask, []) != "ask" or call.points(ask) or exclusions.named_in(ask, listed) or replies.ORDERS.search(rules.fold(ask)):
            continue
        if memory.known(ask, me) or known.answers(ask, me, True, more):
            continue
        words = own.get(text, "")
        words = "" if words and (call.points(words) or teach.priced(f"{ask} = {words}", me)) else words
        out.append({"ask": ask, "own": words, "to": call._ask_page(ask)})
    return sorted(out, key=lambda x: not x["own"])[:MOST_OPEN]


def _lately(conn: sqlite3.Connection) -> list[int]:
    """The finished calls of the last days for which you did not press Not now, the newest first."""
    old, now = int(db.note(conn, LATER) or 0), clock.epoch()
    found = db.rows(conn, "SELECT id, ended_at FROM calls WHERE ended_at IS NOT NULL AND id>? ORDER BY id DESC LIMIT 5", old)
    return [r["id"] for r in found if now - datetime.fromisoformat(r["ended_at"]).timestamp() < DAYS * 86400]


def open_for_you(conn: sqlite3.Connection, me: Profile) -> tuple[int, int]:
    """(how many questions of your last calls still need an answer from you, the newest call with one)."""
    some = [(call_id, len(rows)) for call_id in _lately(conn) if (rows := to_teach(conn, call_id, me))]
    return sum(n for _, n in some), some[0][0] if some else 0


def not_now(conn: sqlite3.Connection, call_id: int) -> str:
    newest = db.scalar(conn, "SELECT max(id) FROM calls WHERE ended_at IS NOT NULL") or 0
    db.note(conn, LATER, str(max(min(call_id, newest), int(db.note(conn, LATER) or 0))))
    return "Fine. Home does not speak about these questions any more. They still stand on the page of the call."
