"""Your brand. The Set up page writes it, and every agent reads it. No brand is written into the code."""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass, field, fields
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import available_timezones

from . import paths

MOST_EACH = 50  # emails a day from one account
MOST_A_DAY = 100  # emails a day from all accounts
ADDRESS = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+")
# The same inside a long text. It takes a whole run of letters at once, so a nasty text cannot freeze the app.
IN_TEXT = re.compile(r"[A-Za-z0-9._%+\-]+(@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+)?")


def addresses(text: str) -> list[str]:
    """Every email address in the text."""
    return [m[0] for m in IN_TEXT.finditer(text) if m[1]]


# Shown in the empty form as an example. It is an invented studio. Nothing is written while these words are still in place.
EXAMPLE = {
    "brand_name": "Example Studio",
    "owner_name": "Alex Example",
    "sells": "Short product videos.",
    "offer": "We plan, film and edit short product videos for small shops.",
    "target_client": "Small online shops that sell handmade things and have no video person.",
    "skip_clients": "Big chains, and shops that sell alcohol or tobacco.",
    "voice": "Warm, short and plain. No big words.",
    "proof": ["We made 12 short films for our own test shop."],
    "rules": ["Never say that we used the product.", "Ask for one short call, nothing else."],
    "call_to_action": "Can we do a 15 minute call this week?",
    "website": "https://example.com",
    "problem": "They have good products, but no time and no person to make videos.",
    "why_us": "We plan, film and edit in one small team, so nothing gets lost.",
    "price_range": "Small projects start at the lower end, big ones cost more. I name the sum myself after a call.",
    "price_never": ["day rate", "bulk deal"],
    "words_use": ["handmade", "small team"],
    "banned_words": ["viral", "game changer"],
    "competitors": ["Example Films", "Sample Video House"],
    "objections": ["We have no time = You send us the product, and we do the rest.", "We tried video before = We start with one small film, so you can see if it fits."],
    "faqs": ["Do you write the script? = Yes, and you read it before we film.", "Can we ask for changes? = Yes, one round of changes is part of the work."],
    "service_area": "All of Europe. We film in our own studio.",
    "languages": "English and Spanish.",
    "social_links": ["https://social.example.com/examplestudio"],
    "sign_off": "Best,\nAlex",
    "contact_rules": ["Never write to schools or hospitals.", "Never write to somebody who works for a client of ours."],
    "approval_rules": ["Samples and test films", "Delivery dates"],
}
NEEDED = {
    "brand_name": "your brand name", "owner_name": "your name", "offer": "what you offer",
    "target_client": "who you want to reach", "voice": "how you sound", "call_to_action": "the question at the end",
}  # fmt: skip


# What only you decide. It is part of the program, so no answer and no option can switch it off.
ALWAYS_YOURS = ("Every price and discount", "Every meeting time", "Every deal and promise")
# The choices for calls. The first one of each is no better than the others, it only stands first.
MEETS = {"discovery": "Discovery call", "sales": "Sales call", "followup": "Follow-up call"}
MODES = {"phone": "by phone", "video": "by video", "person": "in person"}
SPEECH = {"en-US": "English", "en-IN": "Indian English", "hi-IN": "Hindi, or Hindi mixed with English"}  # what the others speak in a call
LENGTHS = (15, 20, 30, 45, 60, 90)  # minutes
BUFFERS = (0, 5, 10, 15, 30, 60)  # free minutes between two calls
NOTES = {"simple": "Simple", "discovery": "Discovery", "sales": "Sales", "blank": "Empty page"}
AGENDA = ("What do you want to be different in three months?", "What did you try before?", "Who decides, and by when?")


@dataclass
class Meet:
    """How you like your calls. The Brain uses it for the brief, the notes and drafts. It never books or agrees a call."""

    types: list[str] = field(default_factory=lambda: list(MEETS))  # keys of MEETS, in that order, one or more
    minutes: dict[str, int] = field(default_factory=lambda: {"discovery": 15, "sales": 30, "followup": 15})
    mode: str = "video"
    booking_link: str = ""
    weekdays: list[int] = field(default_factory=lambda: [0, 1, 2, 3, 4])  # Monday is 0
    windows: list[list[str]] = field(default_factory=lambda: [["10:00", "18:00"]])  # one or two, like ["10:00", "13:00"]
    timezone: str = ""  # like Europe/Madrid. Empty means the time zone of this Mac
    buffer: int = 10
    joins: str = ""  # who else is in the call from your side
    agenda: list[str] = field(default_factory=lambda: list(AGENDA))
    template: str = "simple"  # a key of NOTES
    followup: bool = True  # make a thank-you draft after a call
    speech: str = "en-US"  # a key of SPEECH: the captions that the assistant asks Google Meet for

    @property
    def first(self) -> str:
        """The kind of the first call with somebody new."""
        return self.types[0]


@dataclass
class Account:
    address: str
    daily_limit: int = 10


@dataclass
class Profile:
    brand_name: str = ""
    owner_name: str = ""
    sign_off: str = ""  # the last lines of an email. Empty means: your name
    sells: str = ""  # what the company sells in general. Files from before this question do not have it, so it is never a must here
    offer: str = ""  # what one first email offers
    target_client: str = ""
    skip_clients: str = ""  # kinds of companies that do not fit. Named people and brands stand in exclusions.csv
    voice: str = ""
    proof: list[str] = field(default_factory=list)  # the only claims about your work that may be used
    rules: list[str] = field(default_factory=list)
    call_to_action: str = ""
    website: str = ""
    price_words: list[str] = field(default_factory=list)  # the only price sentences that may ever stand in an email, word for word
    banned_words: list[str] = field(default_factory=list)
    words_min: int = 50
    words_max: int = 130
    followup_days: list[int] = field(default_factory=lambda: [4, 11])
    accounts: list[Account] = field(default_factory=list)
    opens: int = 10  # hours of this Mac's own time zone
    closes: int = 18
    weekdays: list[int] = field(default_factory=lambda: [0, 1, 2, 3, 4])  # Monday is 0
    daily_total: int = 30
    # The questions on Ask your Brain. Files from before have none of these, so none of them is a must.
    problem: str = ""  # what hurts the customer
    why_us: str = ""
    price_range: str = ""  # only for you, in the brief before a call. It never goes to an AI or into an email
    price_never: list[str] = field(default_factory=list)  # words about money that never stand in an email
    words_use: list[str] = field(default_factory=list)
    competitors: list[str] = field(default_factory=list)  # never named in an email
    objections: list[str] = field(default_factory=list)  # what they say = what you say
    faqs: list[str] = field(default_factory=list)  # question = answer
    service_area: str = ""
    languages: str = ""
    social_links: list[str] = field(default_factory=list)
    contact_rules: list[str] = field(default_factory=list)  # kinds of people you never write to. Names stand in exclusions.csv
    approval_rules: list[str] = field(default_factory=list)  # what only you decide, on top of ALWAYS_YOURS
    nothing_for: list[str] = field(default_factory=list)  # names of questions on Ask your Brain where you said that there is nothing to add
    meet: Meet = field(default_factory=Meet)
    # The size that fits you, as yearly revenue. 0 means that this end is open. While both are 0, the size of a brand is not checked.
    size_min: int = 0
    size_max: int = 0
    size_currency: str = ""
    size_small: str = "tell"  # a key of SIZE_WAYS: what happens when a brand is too small
    size_big: str = "tell"
    size_unknown: str = "tell"
    look_first: bool = False  # you look at Instagram by hand before the Writer starts
    messages_per_day: int = 10  # that you copy and send yourself, on each of the two
    # Your own words in the place of the words of the app, with slots like {name}. Empty means that the app writes.
    own_subject: str = ""
    own_email: str = ""
    own_followup: str = ""
    own_last: str = ""
    own_message: str = ""

    @property
    def all_rules(self) -> list[str]:
        """Your own rules and what follows from your other answers. The Writer and the Auditor get the same list."""
        return [
            *self.rules,
            *(f"Only {self.owner_name or 'the owner'} decides this, so never promise or agree it: {x}" for x in self.approval_rules),
            *(f"Who we never contact: {x}" for x in self.contact_rules),
            *(f"Never talk about this: {x}" for x in self.price_never),
        ]

    @property
    def own_links(self) -> list[str]:
        """The only links that may stand in an email."""
        return [x for x in (self.website, *self.social_links, self.meet.booking_link) if x]

    @property
    def sold(self) -> str:
        """What the company sells. Older settings know only the offer."""
        return self.sells.strip() or self.offer

    @property
    def closing(self) -> str:
        return self.sign_off.strip() or self.owner_name.strip()

    @property
    def sender_name(self) -> str:
        """The name people see in the From line."""
        return f"{self.owner_name} from {self.brand_name}" if self.brand_name else self.owner_name

    def missing(self) -> list[str]:
        """What still has to be filled in before anything may be written or sent, in plain words."""
        out = []
        for name, words in NEEDED.items():
            value = str(getattr(self, name)).strip()
            if not value or value == EXAMPLE.get(name) and name in ("brand_name", "owner_name", "offer"):
                out.append(words)
        return out


LINES = ("proof", "rules", "price_words", "banned_words", "price_never", "words_use", "competitors", "objections", "faqs", "social_links",
         "contact_rules", "approval_rules", "nothing_for")  # one on each line  # fmt: skip


def _clean_lines(value: Any) -> list[str]:
    lines = value.replace("\r\n", "\n").split("\n") if isinstance(value, str) else list(value or [])
    return [one for one in (re.sub(r"\s+", " ", str(x)).strip() for x in lines) if one]


def _number(value: Any, low: int, high: int, words: str) -> int:
    if not re.fullmatch(r"\d{1,4}", str(value).strip()) or not low <= int(value) <= high:
        raise ValueError(f"{words}: write a whole number from {low} to {high}.")
    return int(value)


def link(value: Any) -> str:
    """One of your own links, or nothing. It may stand in an email, so it must be a plain web address."""
    value = str(value or "").strip()
    if not value:
        return ""
    value = value if re.match(r"[a-z][a-z0-9+.\-]*:", value, re.I) else f"https://{value}"
    try:
        parts = urlsplit(value)
        good = parts.scheme.lower() in ("http", "https") and "." in (parts.hostname or "").strip(".") and parts.username is None and parts.port is None
    except ValueError:
        good = False
    if not good or len(value) > 300 or re.search(r"[\s<>\"'\\{}]", value):
        raise ValueError(f'This is not a web link: "{value[:80]}". Write it like https://shop.example.com/page.')
    return value


def _meet(data: Any) -> Meet:
    data = asdict(data) if isinstance(data, Meet) else dict(data or {})
    if odd := set(data) - {f.name for f in fields(Meet)}:
        raise ValueError(f"Unknown call setting: {sorted(odd)[0]}.")
    m = Meet()
    if "types" in data:
        m.types = [k for k in MEETS if k in data["types"]]
        if not m.types:
            raise ValueError("Pick one or more kinds of calls.")
    for kind, n in dict(data.get("minutes") or {}).items():
        if kind not in MEETS or str(n) not in map(str, LENGTHS):
            raise ValueError("Pick the length of a call from the list.")
        m.minutes[kind] = int(n)
    for name, known, words in (("mode", MODES, "how you meet"), ("template", NOTES, "a page for your notes"), ("speech", SPEECH, "the language of your calls")):
        value = str(data.get(name) or getattr(m, name))
        if value not in known:
            raise ValueError(f"Pick {words} from the list.")
        setattr(m, name, value)
    m.booking_link = link(data.get("booking_link"))
    if "weekdays" in data:
        m.weekdays = sorted({_number(d, 0, 6, "Day") for d in data["weekdays"]})
        if not m.weekdays:
            raise ValueError("Pick one or more days for calls.")
    if "windows" in data:
        m.windows = sorted([str(a).strip(), str(b).strip()] for a, b in data["windows"] if str(a).strip() or str(b).strip())
        if not 1 <= len(m.windows) <= 2:
            raise ValueError("Write one or two times of the day for calls.")
        if any(not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", t) for w in m.windows for t in w):
            raise ValueError("Write each time like 10:00.")
        if any(a >= b for a, b in m.windows) or len(m.windows) == 2 and m.windows[0][1] > m.windows[1][0]:
            raise ValueError("Each time must start before it ends, and the two times must not cross.")
    m.timezone = str(data.get("timezone") or "").strip()
    if m.timezone and m.timezone not in available_timezones():
        raise ValueError("Pick a time zone from the list.")
    if str(data.get("buffer", m.buffer)) not in map(str, BUFFERS):
        raise ValueError("Pick the free time between calls from the list.")
    m.buffer = int(data.get("buffer", m.buffer))
    m.joins = " ".join(str(data.get("joins") or "").split())[:300]
    if "agenda" in data:
        m.agenda = _clean_lines(data["agenda"])[:20]
    m.followup = bool(data.get("followup", m.followup))
    return m


SIZE_WAYS = {"tell": "Only tell me", "wait": "The Writer waits for my look"}
MOST_MONEY = 10**15


def _size(p: Profile, data: dict[str, Any]) -> None:
    """The size that fits. Files from before have none of these, and then nothing is checked."""
    for name in ("size_min", "size_max"):
        value = str(data.get(name) or 0).strip()
        if not re.fullmatch(r"\d{1,16}", value) or int(value) > MOST_MONEY:
            raise ValueError("Write the yearly revenue as a whole number, like 2,000,000, or leave it empty.")
        setattr(p, name, int(value))
    p.size_currency = " ".join(str(data.get("size_currency") or "").split())
    if len(p.size_currency) > 20 or re.search(r"[\d<>\"]", p.size_currency):
        raise ValueError("Write the currency as one short word.")
    if p.size_max and p.size_min > p.size_max:
        raise ValueError("The smallest yearly revenue must not be higher than the biggest one.")
    if (p.size_min or p.size_max) and not p.size_currency:
        raise ValueError("Write the currency of your two numbers too.")
    for name in ("size_small", "size_big", "size_unknown"):
        value = str(data.get(name) or "tell")
        if value not in SIZE_WAYS:
            raise ValueError("Pick from the list what happens with the size.")
        setattr(p, name, value)
    p.look_first = data.get("look_first") is True


def make(data: dict[str, Any]) -> Profile:
    """A checked profile from a form or a file. A ValueError holds plain words for the page. Unknown fields are refused."""
    if odd := set(data) - {f.name for f in fields(Profile)}:
        raise ValueError(f"Unknown setting: {sorted(odd)[0]}.")
    p = Profile()
    for name in ("brand_name", "owner_name", "website"):
        value = str(data.get(name) or "").strip()
        if re.search(r"[\r\n<>\"]", value) or len(value) > 120:  # the names stand in an email header
            raise ValueError("A name or website must be one short line, without quote marks or angle brackets.")
        setattr(p, name, value)
    for name in ("sign_off", "sells", "offer", "target_client", "skip_clients", "voice", "call_to_action", "problem", "why_us", "price_range",
                 "service_area", "languages", "own_subject", "own_email", "own_followup", "own_last", "own_message"):  # fmt: skip
        setattr(p, name, str(data.get(name) or "").replace("\r\n", "\n").strip()[:2000])
    for name in LINES:
        setattr(p, name, _clean_lines(data.get(name))[:50])
    p.social_links = [link(x) for x in p.social_links]
    p.meet = _meet(data.get("meet"))
    _size(p, data)
    p.words_min = _number(data.get("words_min", p.words_min), 10, 400, "Fewest words")
    p.words_max = _number(data.get("words_max", p.words_max), 20, 500, "Most words")
    if p.words_min >= p.words_max:
        raise ValueError("The fewest words must be lower than the most words.")
    p.opens = _number(data.get("opens", p.opens), 6, 21, "First hour")
    p.closes = _number(data.get("closes", p.closes), 7, 22, "Last hour")
    if p.opens >= p.closes:
        raise ValueError("The first hour must be before the last hour.")
    p.messages_per_day = _number(data.get("messages_per_day", p.messages_per_day), 1, 50, "Messages a day")
    p.daily_total = _number(data.get("daily_total", p.daily_total), 1, MOST_A_DAY, "Emails a day in all")
    days = data.get("weekdays", p.weekdays)
    p.weekdays = sorted({_number(d, 0, 6, "Day") for d in days})
    if not p.weekdays:
        raise ValueError("Pick one or more days for sending.")
    follow = data.get("followup_days", p.followup_days)
    p.followup_days = sorted({_number(d, 2, 60, "Follow-up day") for d in follow})[:3]
    for one in data.get("accounts") or []:
        one = asdict(one) if isinstance(one, Account) else dict(one)
        address = str(one.get("address") or "").strip().lower()
        if not ADDRESS.fullmatch(address):
            raise ValueError("One Gmail address is not written like an email address.")
        if address in {a.address for a in p.accounts}:
            raise ValueError(f"{address} is on the list two times.")
        p.accounts.append(Account(address, _number(one.get("daily_limit", 10), 0, MOST_EACH, f"Limit of {address}")))
    return p


def load() -> Profile:
    """An empty profile when nothing is saved yet. A broken file raises a ValueError, so nobody writes with half a brand."""
    try:
        found = json.loads(paths.settings().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return Profile()
    except (OSError, ValueError):
        raise ValueError("settings.json cannot be read. Repair it, or move it away and do Set up again.") from None
    if not isinstance(found, dict):
        raise ValueError("settings.json is not right. Move it away and do Set up again.")
    return make(found)


def save(p: Profile) -> Profile:
    p = make(asdict(p))
    file = paths.settings()
    file.parent.mkdir(parents=True, exist_ok=True)
    part = file.with_name(f".settings.{os.getpid()}.part")
    part.write_text(json.dumps(asdict(p), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    part.chmod(0o600)
    os.replace(part, file)
    return p
