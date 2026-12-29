"""The first open, in 3 steps: tell about your brand, connect Gmail and AI, start finding clients. The app asks one question on each
screen, and the agents take what they need from the answers. Each answer is saved at once, so you can close the window and go on later.
Later the same questions change an answer."""

from __future__ import annotations

import csv
import fcntl
import hashlib
import io
import os
import re
import sqlite3
import threading
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from typing import Any

from . import choice, clock, db, exclusions, lanes, paths, profile, rules, sender, writer

NOTE = "first_setup"  # empty, the name of the question you are at, or DONE
DONE = "done"
MOST_LETTERS = 2000
MOST_LINES = 50
MOST_EMAIL = 5000  # letters. The checks of a much longer text would hold up the whole app
LISTS = profile.LINES  # one on each line
AUDITED = ("brand_name", "owner_name", "sells", "offer", "proof", "problem", "why_us", "service_area", "languages", "all_rules")  # what the AI Auditor compares an email with


class _Alone:
    """One change of the settings or of the do-not-contact list at a time, also when an agent and the app work side by side."""

    def __init__(self) -> None:
        self._threads, self._deep, self._file = threading.RLock(), 0, None

    def __enter__(self) -> None:
        self._threads.acquire()
        try:
            if not self._deep:
                file = paths.home() / ".answers.lock"
                file.parent.mkdir(parents=True, exist_ok=True)
                self._file = file.open("a")
                fcntl.flock(self._file, fcntl.LOCK_EX)
            self._deep += 1
        except BaseException:
            self._threads.release()
            raise

    def __exit__(self, *_: Any) -> None:
        self._deep -= 1
        if not self._deep and self._file:
            self._file.close()
        self._threads.release()


_LOCK = _Alone()


@dataclass(frozen=True)
class Box:
    name: str
    label: str
    hint: str = ""
    rows: int = 0
    must: str = ""  # what the page says when it is empty
    chips: tuple[str, ...] = ()  # ready words for one click
    adds: bool = False  # a chip adds one more line and does not replace the text


@dataclass(frozen=True)
class Step:
    name: str
    short: str  # its name on the summary
    ask: str
    say: str
    after: str  # what the Brain did with the answer
    boxes: tuple[Box, ...] = ()
    skip: str = ""  # what it means when there is no answer. Empty: this question needs one


STEPS = (
    Step("company", "Company", "What is your company called?",
         "We start with the name. Everything here will work for this company, and for no other.",
         "Good. This is now the Brain of {brand}.",
         (Box("brand_name", "Company name", must="Write the name of your company first."),
          Box("website", "Website", "if you have one. Only your own links may stand in an email"))),
    Step("owner", "Owner", "Who writes for {brand}?",
         "People like to get an email from a person. This name stands in the From line and at the end of each email.",
         "Nice to meet you, {owner}.",
         (Box("owner_name", "Your name", must="Write your name first."),)),
    Step("sells", "What you sell", "{owner}, what does {brand} sell?",
         "Say it like you would tell a friend. One or two short sentences are enough.",
         "Got it. That is what {brand} sells.",
         (Box("sells", "We sell", rows=3, must="Write in a few words what you sell."),)),
    Step("client", "Who you want", "Who do you want as a client?",
         "Think of the best client you can have. What kind of company is it? How big? What does it need?",
         "Good. This is who we look for.",
         (Box("target_client", "Our best client", rows=3, must="Write who you want as a client."),)),
    Step("skip", "Who to skip", "And who should we skip?",
         "Here we mean kinds of companies that do not fit you. Names of people and brands come later.",
         "Noted. You see it again on the page of each new brand.",
         (Box("skip_clients", "Not for us", rows=3, adds=True,
              chips=("Big chains", "Companies with their own team for this", "Alcohol, tobacco and betting")),),
         "Then no kind of company is left out. You still say yes or no to each brand."),
    Step("offer", "Offer", "What do you offer in a first email?",
         "One small and clear thing works best, in one or two short sentences. Leave prices and gifts out. The word free counts as a price "
         "too, like in a free audit or a free call.",
         "That is your offer. Each first email is built around it.",
         (Box("offer", "Our offer", rows=3, must="Write what you offer."),
          Box("call_to_action", "The question at the end", "each email ends with one easy question",
              must="Write the question at the end, or pick one below it.",
              chips=("Can we do a short call this week?", "Shall I send you two ideas?", "Who is the right person for this?")))),
    Step("voice", "Voice", "How should {brand} sound?",
         "Pick one, or use your own words. Only an AI can write in a voice, so this works only with an AI. You can connect one in step 2.",
         "I like it. With an AI, your emails try to sound like this.",
         (Box("voice", "Our voice", rows=2, must="Pick a voice, or write your own.",
              chips=("Warm and plain, like a good neighbour.", "Short and direct. No small talk.", "Calm and sure. No hype.",
                     "Light and playful, but kind.")),)),
    Step("proof", "Proof", "What can you prove?",
         "Write true things about your work, one on each line. The app may say only these things about your work.",
         "Saved. The app uses these lines for claims about your work. An AI can still be wrong, so read each email.",
         (Box("proof", "True things about our work", "one on each line", rows=4),),
         "Then the app has nothing to say about your past work. That is honest and fine for a start."),
    Step("rules", "Rules", "Are there rules for every email?",
         "Things the app must always do or never do, one on each line. Some rules are always on, like no price, no long dash "
         "and no email without your yes. Your own rules work only with an AI. Without one, check them yourself.",
         "Your rules are saved. They work only with an AI, and you still read each email yourself.",
         (Box("rules", "Our rules", "one on each line", rows=4, adds=True,
              chips=("Never say that we used the product.", "Do not speak about other companies.", "Ask for one thing only.")),),
         "Then only the fixed rules count. They are always on."),
    Step("never", "Do not contact", "Is there anybody we must never write to?",
         "Now we need names: your clients, friends, people who said no. One on each line. You can write a name, a website, an email "
         "or an Instagram name with @.",
         "They are on the list. The app stops each email to a name, website or address that stands there.",
         skip="Then the list stays as it is. Add a name in Settings the moment somebody says no."),
    Step("email", "Email account", "Which Gmail account should send?",
         "Your emails leave from your own Gmail, slowly, and only after your yes. For this, Google makes a second password for you. "
         "Google calls it an app password. The Keychain keeps it, the safe place for passwords on this Mac. It stands in no file.",
         "The email account is saved.",
         skip="Then nothing can be sent from here yet. Everything else works without it."),
    Step("ai", "Connect your brain", "Who should do the thinking?",
         "An AI is a program that reads and writes text for you. With one, your emails use your voice and your own rules. Pick one way below. "
         "You can change it at any time. No email leaves without your yes.",
         "Step 2 is done.",
         skip="Then the app makes simple texts from your own words, without your voice and your own rules. It reads only the main facts of a "
              "website, and it checks only the fixed rules."),
)  # fmt: skip
NAMES = tuple(s.name for s in STEPS)
BY_NAME = {s.name: s for s in STEPS}
CONNECT = ("email", "ai")  # the second step of the first open. All other questions are the first step
BRAND = tuple(n for n in NAMES if n not in CONNECT)


# Where you are ---------------------------------------------------------------------------------------------------------


def place(conn: sqlite3.Connection) -> str:
    """The question you are at, or DONE."""
    at = db.note(conn, NOTE)
    return at if at in (*NAMES, DONE) else NAMES[0]


def begun(conn: sqlite3.Connection) -> bool:
    return bool(db.note(conn, NOTE))


def finished(conn: sqlite3.Connection, me: profile.Profile, broken: str = "") -> bool:
    """Settings that are complete but never went through the questions are from an older version. They count as done. A file that
    cannot be read is repaired by hand, so the questions do not stand in the way of its message."""
    at = db.note(conn, NOTE)
    return at == DONE or bool(broken) or (not at and not me.missing())


def may_open(conn: sqlite3.Connection, name: str, done: bool) -> bool:
    return done or NAMES.index(name) <= NAMES.index(place(conn))


def move_on(conn: sqlite3.Connection, name: str) -> str:
    """Remembers the furthest question, and says which one is next. After the last one comes DONE."""
    n = NAMES.index(name) + 1
    following = NAMES[n] if n < len(NAMES) else DONE
    at = place(conn)
    if at != DONE and (following == DONE or n > NAMES.index(at)):
        db.note(conn, NOTE, following)
    return following


def page_of(name: str) -> str:
    """The address of one question. The ones about your brand live inside Ask your Brain."""
    return f"/ask/start/{name}" if name in BRAND else f"/welcome/{name}"


def big_steps(conn: sqlite3.Connection, done: bool) -> list[dict[str, Any]]:
    """The 3 steps of the first open. state is done, now or later. Exactly one of them is now."""
    at = 3 if done else 1 if place(conn) in BRAND else 2
    words = (
        ("Tell us about your brand", f"{len(BRAND)} short questions, one at a time."),
        ("Connect Gmail and AI", "Gmail sends your emails, and an AI writes better ones. You can skip both and do it later."),
        ("Start finding clients", "The app searches the internet for companies that fit. You only say yes or no."),
    )
    return [{"n": n, "name": name, "say": say, "state": "done" if n < at else "now" if n == at else "later"} for n, (name, say) in enumerate(words, 1)]


def said(text: str, me: profile.Profile) -> str:
    """Your own names in the words of the app. The page still escapes all of it."""
    return text.replace("{brand}", me.brand_name or "your company").replace("{owner}", me.owner_name or "you")


# Saving an answer ------------------------------------------------------------------------------------------------------


def change(**new: Any) -> profile.Profile:
    """Changes some settings and leaves the others as they are."""
    with _LOCK:
        return profile.save(profile.make(asdict(profile.load()) | new))


def changed(conn: sqlite3.Connection, before: profile.Profile) -> None:
    """Remembers when these answers changed, so an older audit is not shown as if it knew the new ones."""
    now = profile.load()
    if any(getattr(before, k) != getattr(now, k) for k in AUDITED):
        db.note(conn, "answers_at", clock.iso())


COMPANY = {  # the boxes of the first form in Settings
    "brand_name": "Company name", "owner_name": "Your name", "sells": "What do you sell?", "offer": "What do you offer in a first email?",
    "target_client": "Who do you want as a client?", "skip_clients": "Who should we skip?", "voice": "How do you sound?", "proof": "Proof",
    "rules": "Your rules", "call_to_action": "The question at the end", "website": "Your website", "sign_off": "Sign-off",
    "words_min": "Fewest words in a first email", "words_max": "Most words", "banned_words": "Words you never use",
    "price_words": "Price sentences you allow",
}  # fmt: skip
# A page can stay open while an AI agent saves an answer. Then the old words on the page must not go over the new ones.
MOVED = "This answer was changed while the page was open, so nothing was saved. Read it now. What you typed yourself still stands here."


def _sign(value: Any) -> str:
    """A short mark of what stands in one box. A browser sends other line ends, so they do not count."""
    text = "\n".join(map(str, value)) if isinstance(value, list) else str(value)
    return hashlib.sha256("\n".join(x.rstrip() for x in text.strip().splitlines()).encode("utf-8", "replace")).hexdigest()[:16]


def shown(now: Mapping[str, Any]) -> str:
    """The marks of all boxes of a page. They come back with its form."""
    return " ".join(f"{name}={_sign(value)}" for name, value in now.items())


def yours(typed: Mapping[str, Any], page: str, now: Mapping[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """What you changed yourself on a page, and which of these answers somebody else changed too since the page was opened. `page` is what
    shown() gave to the page. Without it, everything counts as yours."""
    was = dict(x.split("=", 1) for x in page.split() if "=" in x)
    mine = {k: v for k, v in typed.items() if k not in was or _sign(v) != was[k]}
    return mine, [k for k in mine if k in was and k in now and _sign(now[k]) not in (was[k], _sign(mine[k]))]


def company(me: profile.Profile) -> dict[str, str]:
    """What stands in the first form of Settings now."""
    return {k: "\n".join(v) if isinstance(v := getattr(me, k), list) else str(v) for k in COMPANY}


def words_now(step: Step, me: profile.Profile) -> dict[str, str]:
    """What stands in the boxes of one of the first questions now."""
    return {b.name: "\n".join(v) if isinstance(v := getattr(me, b.name), list) else v for b in step.boxes}


def site(value: str) -> str:
    """Your website, or nothing. It is the only link that may stand in an email, so other words are refused."""
    value = value.strip()
    if value and (not exclusions.domain(value) or "//" in value and not re.match(r"https?://", value, re.I)):
        raise ValueError("Write your website like https://shop.example.com, or leave it empty.")
    return value


def fits(name: str, value: str) -> None:
    """Refuses what would be cut off when it is saved, so no rule or word gets lost without a message."""
    lines = [x for x in value.splitlines() if x.strip()]
    if name in LISTS:
        if len(lines) > MOST_LINES or any(len(x) > MOST_LETTERS for x in lines):
            raise ValueError(f"This is too long. Use at most {MOST_LINES} short lines.")
    elif len(value) > MOST_LETTERS:
        raise ValueError(f"This is too long. Use at most {MOST_LETTERS} letters.")


def save_words(step: Step, typed: dict[str, str]) -> None:
    """A question about the company. An empty answer is refused only where the agents cannot work without it."""
    new: dict[str, Any] = {}
    for box in step.boxes:
        value = typed.get(box.name, "").strip()
        if box.must and not value:
            raise ValueError(box.must)
        fits(box.name, value)
        if box.name in ("brand_name", "owner_name", "offer") and value == profile.EXAMPLE[box.name]:
            raise ValueError("This is only our example. Write your own words.")
        new[box.name] = site(value) if box.name == "website" else value
    change(**new)


def _who(line: str, key: str) -> dict[str, str]:
    """One line of the do-not-contact question becomes one row of the list."""
    line = re.sub(r"\s+", " ", line).strip()
    if len(line) > exclusions.MOST:
        raise ValueError(f'This is too long for one name: "{line[:80]}".')
    if re.search(r"[,;]", line):
        raise ValueError(f'Write one name on each line, without a comma: "{line[:80]}".')
    if line.startswith("@") or re.search(r"instagram\.com/", line, re.I):
        name, host = exclusions.handle(line), exclusions.domain(line[1:]) if line.startswith("@") else ""
        if not (name or host) or host and exclusions._shared(host):
            raise ValueError(f'This is not an Instagram name: "{line[:80]}".')
        return ({"instagram": name} if name else {}) | ({"domain": host} if host else {})  # @shop.example.com can be a name or a company
    if "@" in line:
        if not (address := exclusions._address(line)):
            raise ValueError(f'This is not written like an email address: "{line[:80]}".')
        return {"email": address}
    if host := exclusions.domain(line):
        if exclusions._shared(host):
            raise ValueError(f'Many people use this website: "{line[:80]}". Write the name of the brand.')
        if "/" in line or line.lower().startswith("www."):
            return {"domain": host}
        return {"domain": host, key: line}  # a brand can be called like its website, and A.K.Sample is a person
    if not exclusions.spoken(line):
        raise ValueError(f'This is not a name: "{line[:80]}".')
    return {key: line}


_same = exclusions.same_key


def add_never(conn: sqlite3.Connection, **given: str) -> int:
    """One row from the page Settings. Returns how many waiting texts were stopped."""
    with _LOCK:
        exclusions.add(**given)
    return exclusions.sync(conn)


def save_never(conn: sqlite3.Connection, brands: str, people: str) -> int:
    """All lines are checked before the first one is saved. Somebody who is on the list already is not added again."""
    wanted = [_who(x, "brand") for x in brands.splitlines() if x.strip()] + [_who(x, "person") for x in people.splitlines() if x.strip()]
    if len(wanted) > 500:
        raise ValueError("This is more than 500 names. Put them into exclusions.csv in your data folder.")
    with _LOCK:
        there, n = {_same(r) for r in exclusions.read()}, 0
        for row in wanted:
            if _same(row) not in there:
                exclusions.add(**row, reason="You said so in the setup")
                there.add(_same(row))
                n += 1
    exclusions.sync(conn)
    return n


def drop_never(given: dict[str, str]) -> None:
    """Takes one row off the list. The new file takes the place of the old one in one step, so the Sender never reads half a list."""
    want = [given.get(k, "") for k in exclusions.HEADER]
    file = paths.exclusions()
    with _LOCK, exclusions.open_to_change() as old:
        fcntl.flock(old, fcntl.LOCK_EX)
        listed = [[r[k] for k in exclusions.HEADER] for r in exclusions.read()]
        if want not in listed:
            raise ValueError("This row is not on the list any more.")
        listed.remove(want)
        out = io.StringIO()
        csv.writer(out, lineterminator="\n").writerows([exclusions.HEADER, *listed])
        part = file.with_name(f".exclusions.{os.getpid()}.part")
        part.write_text(out.getvalue(), encoding="utf-8")
        part.chmod(0o600)
        os.replace(part, file)


def _has_password(address: str) -> bool:
    return bool(sender._password(address))


def save_email(address: str, password: str) -> str:
    """The app password goes straight into the Keychain. When it is refused, the settings go back to how they were."""
    address, password = address.strip().lower(), password.strip()
    if not address:
        raise ValueError("Write your Gmail address, or press Skip for now.")
    if not profile.ADDRESS.fullmatch(address):
        raise ValueError("This is not written like an email address.")
    with _LOCK:
        before = profile.load()
        accounts = [asdict(a) for a in before.accounts]
        if address not in {a["address"] for a in accounts}:
            if accounts and not _has_password(accounts[0]["address"]):  # the address on this page was only corrected
                accounts[0] = {"address": address, "daily_limit": accounts[0]["daily_limit"]}
            else:
                accounts.append({"address": address, "daily_limit": 10})
            change(accounts=accounts)
        if password:
            try:
                sender.save_password(address, password)
            except ValueError:
                profile.save(before)
                raise
    return "Saved. You can test it at the end." if _has_password(address) else "The address is saved. It cannot send before it has an app password."


# Can an email get a yes? ------------------------------------------------------------------------------------------------

_SHOP = {"name": "Clay & Moon", "contact_name": "Mira Sample"}  # invented
_SHOP_FACT = {"kind": "product", "text": "The clay lamp is made by hand in small batches."}


def trouble(me: profile.Profile) -> str:
    """Why a simple first email from these answers can never get a yes, or an empty string. It asks no AI and saves nothing."""
    if not all(x.strip() for x in (me.brand_name, me.owner_name, me.offer, me.target_client, me.call_to_action)):
        return ""  # an open question has its own message
    subject, body = writer.simple(_SHOP, [_SHOP_FACT], me)
    for r in rules.check(subject, body, "first", me, writer._own(_SHOP, [_SHOP_FACT])):
        if r["hard"] and not r["ok"]:
            return str(r["why"])
    try:
        invented = exclusions.named_in(" ".join([*_SHOP.values(), _SHOP_FACT["text"]]))
        named = [x for x in exclusions.named_in(f"{subject}\n{body}") if x not in invented]
    except ValueError:  # the notice on top of the page says what is wrong with the list
        return ""
    return f"Your own words name somebody from your do-not-contact list: {named[0]}." if named else ""


# The summary -----------------------------------------------------------------------------------------------------------


def answers(me: profile.Profile, never: int, mail: dict[str, Any], services: list[dict[str, Any]]) -> list[dict[str, str]]:
    """What you told the Brain, with a way back to each question. No key and no password is ever in here."""
    special = {
        "never": f"{never} on the list" if never else "",
        "email": ", ".join(a["address"] for a in mail["accounts"]),
        "ai": _picked(services),
    }
    out = []
    for s in STEPS:
        found = [getattr(me, b.name) for b in s.boxes]
        text = "\n".join("\n".join(x) if isinstance(x, list) else x for x in found if x)
        out.append({"name": s.name, "short": s.short, "text": special.get(s.name, text)})
    return out


def _picked(services: list[dict[str, Any]]) -> str:
    """Who does the thinking, and the services with a key when they are used. Empty when you did not pick and saved no key."""
    pick, saved = choice.load(), ", ".join(s["label"] for s in services if s["saved"])
    if not pick.way:
        return "The app cannot read what you picked. Pick again."
    if pick.way == "keys":
        return f"Free AI keys: {saved}" if saved else "Free AI keys, but there is no key yet" if pick.at else ""
    return choice.WAYS[pick.way] + (f", and your free AI keys: {saved}" if pick.keys_too and saved else "")


def _ai(task: str, services: list[dict[str, Any]]) -> str:
    """"works", "saved" or "" for one task, with what you picked. Not every service may see your answers, and not every one does every job."""
    plan = lanes.plan()
    job, data = plan["tasks"][task]
    asked = lanes.order(job)
    can = [s for s in services if s["name"] in asked and (data == "public" or plan["providers"][s["name"]]["client"])]
    tests = [k["test"] for s in can for k in s["keys"] if k["writes"]]
    if lanes.CLAUDE in asked and (row := lanes.claude_row())["writes"]:
        tests.append(row["test"])
    return "works" if any(t and t["ok"] for t in tests) else "saved" if tests else ""


def _helps(task: str) -> str:
    """The services that may do this work, so nobody gets a key that does not help here."""
    plan = lanes.plan()
    job, data = plan["tasks"][task]
    names = [plan["providers"][n]["label"] for n in plan["routes"][job] if data == "public" or plan["providers"][n]["client"]]
    return f"{', '.join(names[:-1])} or {names[-1]}"


def _how(task: str) -> str:
    """What you can do so that an AI does this work. It fits what you picked."""
    way = choice.load().way
    if way == "claude":
        return "Claude cannot do it now. The page Connect your brain says why."
    if way == "muse":
        return "The buttons here cannot use Muse, so ask Muse itself for this work."
    return f"A free AI key from {_helps(task)} is enough for that." if way else "Pick again who does the thinking, on the page Connect your brain."


def team(me: profile.Profile, never_problem: str, mail: dict[str, Any], services: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Who can work now, from what is really saved and tested. look is ok, warn or bad."""
    open_, asks_claude = me.missing(), lanes.CLAUDE in lanes.order("smart") and lanes.claude_row()["writes"]
    untested = " Claude is not tested yet." if asks_claude else " Your AI key is saved but not tested yet."
    stop = never_problem or (f"Still open: {', '.join(open_)}." if open_ else "")

    def one(name: str, does: str, task: str, with_ai: str, without: str) -> dict[str, Any]:
        if stop:
            return {"name": name, "does": does, "look": "bad", "tag": "Not ready", "say": stop, "test": []}
        ai = _ai(task, services)
        if not ai:
            return {"name": name, "does": does, "look": "ok", "tag": "Ready, without AI", "say": without, "test": []}
        return {"name": name, "does": does, "look": "ok" if ai == "works" else "warn", "tag": "Ready, with AI" if ai == "works" else "Ready, AI not tested",
                "say": with_ai + ("" if ai == "works" else untested), "test": []}  # fmt: skip

    writes = one("Writer", "Writes the emails.", "write_email", "It writes each email from saved facts and your answers.",
                 f"It makes simple texts from your own words, without your voice and your own rules. With an AI it uses them too. {_how('write_email')}")  # fmt: skip
    if not stop and (wrong := trouble(me)):
        if _ai("write_email", services):
            writes |= {"look": "warn", "say": f"{writes['say']} When no AI is ready, it makes a simple text, and that one cannot get a yes now. {wrong}"}
        else:
            writes |= {"look": "bad", "tag": "Needs a change", "say": f"Its emails cannot get a yes with these answers. {wrong}"}
    own = " It does not check your own rules, so check them yourself." if me.rules else ""
    out = [
        one("Scout", "Reads the websites of brands you add.", "read_site", "It finds facts on a website and keeps the source of each one.",
            f"It reads the main facts of a website. With an AI it finds more. {_how('read_site')}"),
        writes,
        one("Auditor", "Checks each email.", "audit_email", "It checks the fixed rules, asks an AI about your own rules, and looks for claims without proof.",
            f"It checks the fixed rules.{own} With an AI it also looks at your own rules and at claims without proof. {_how('audit_email')}"),
    ]
    accounts = mail["accounts"]
    test = [a["address"] for a in accounts if a["saved"] and not (a["test"] and a["test"]["ok"])]
    if mail["stopped"]:
        look, tag, say = "bad", "Stopped", mail["stopped"]
    elif stop:
        look, tag, say = "bad", "Not ready", stop
    elif not accounts:
        look, tag, say = "warn", "No email account yet", "Nothing can be sent from here yet. The others work without it."
    elif mail["problem"]:
        look, tag, say = "warn", "Not ready", mail["problem"]
    else:
        look, tag, say = "ok", "Ready", f"It sends only emails with your yes, {mail['days']}, {mail['window']}, at most {mail['cap']} a day."
    return [*out, {"name": "Sender", "does": "Sends slowly, after your yes.", "look": look, "tag": tag, "say": say, "test": test}]


def saver(step: Step, conn: sqlite3.Connection, typed: dict[str, str]) -> Callable[[], str]:
    """The right way to save this question. It gives back the words for the next page."""

    def never() -> str:
        n = save_never(conn, typed["never_brands"], typed["never_people"])
        if not n and not exclusions.read() and "contact" not in (me := profile.load()).nothing_for:
            change(nothing_for=[*me.nothing_for, "contact"])  # you saw the question and you know nobody. The page Ask Brain asks the same one
            return "Noted. There is nobody on your do-not-contact list."
        return step.after if n else ""

    def words() -> str:
        save_words(step, typed)
        return step.after if any(typed.get(b.name, "").strip() for b in step.boxes) else ""

    return {"never": never, "email": lambda: save_email(typed["address"], typed["password"]), "ai": lambda: step.after}.get(step.name, words)
