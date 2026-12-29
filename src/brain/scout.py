"""Scout keeps your list of brands. It reads the public website of a brand and saves short facts, each with the page it came
from. An address or a name goes in the empty boxes of the contact only when the brand's own website shows it. It never opens Instagram, never
guesses an address and never writes over what you typed."""

from __future__ import annotations

import contextlib
import csv
import json
import logging
import re
import sqlite3
import unicodedata
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from html import unescape
from html.parser import HTMLParser
from typing import Any
from urllib.parse import unquote, urljoin, urlsplit

from . import (
    approval,
    asks,
    auditor,
    call,
    catalogue,
    clock,
    db,
    exclusions,
    guard,
    lanes,
    mailcheck,
    messages,
    near,
    people,
    profile,
    search,
    signals,
    size,
    web,
)
from .exclusions import domain, handle, spoken
from .profile import ADDRESS

log = logging.getLogger("brain.scout")

COLUMNS = ("brand", "website", "instagram", "category", "city", "contact_name", "contact_role", "contact_email", "notes")
MOST_ROWS = 500
MOST_PAGES = 12  # besides the home page
MOST_AI_TEXT = 12_000
MOST_AI_PAGES = 4  # the best ones for facts. Code reads the others
LONGEST_FACT = 300
MOST_EMAILS = 50  # of one page
YOU = "you"  # you typed the address
RETRY = (3600, 6 * 3600, 86_400, 86_400)  # seconds until a website that was down is read again
ORGANIZATIONS = {
    "organization", "localbusiness", "store", "brand", "corporation", "onlinestore", "onlinebusiness", "restaurant", "cafeor" + "coffeeshop",
    "bakery", "clothingstore", "jewelrystore", "homegoodsstore", "furniturestore", "hotel", "foodestablishment",
}  # fmt: skip
WANTED = tuple((kind, re.compile(rf"\b(?:{words})\b")) for kind, words in (  # one page of each kind, in this order
    ("about", r"about|story|who we are|our mission"),
    ("bestsellers", r"best ?sell(?:ers?|ing)|most loved|customer favou?rites?"),
    ("products", r"products?|collections?|shop|catalog(?:ue)?"),
    ("contact", r"contact"),
    ("reviews", r"reviews?|testimonials?|customer stories|what customers say"),
    ("team", r"team|founders?|our people|the makers?"),
    ("jobs", r"careers?|jobs?|vacanc(?:y|ies)|join (?:us|our team)|work with us|we are hiring"),
    ("creators", r"creators?|ambassadors?|influencers?|ugc|collaborations?"),
    ("news", r"news|journal|blog|new in|new arrivals|events?"),
    ("press", r"press|as seen in|awards?"),
    ("stores", r"stockists?|stores|find us|visit us"),
    ("legal", r"privacy|imprint|impressum|legal notice"),
))  # fmt: skip
FOR_FACTS = ("home", "about", "products", "bestsellers", "reviews", "news", "team", "press")  # what an AI reads, the best ones first
UNWANTED = re.compile(r"\b(?:cart|checkout|account|login|signin|register|wishlist|policy|policies|terms|gift card)\b")
A_FILE = re.compile(r"\.(?:pdf|jpe?g|png|gif|svg|webp|zip|mp4|xml|json|css|js|docx?|xlsx?)$", re.I)
# ADDRESS inside a long text. It takes a whole run of letters at once, also without an @ behind it, so a nasty page cannot freeze the app.
_IN_TEXT = re.compile(r"[A-Za-z0-9._%+\-]+(@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+)?")
_HUGE_SIGN = re.compile(r"&#(?:\d{9,}|[xX][0-9a-fA-F]{9,});?")  # no letter has such a number, and Python stops at a very long one
NO_PERSON = re.compile(r"(?:no-?reply|do-?not-?reply|mailer-daemon|postmaster|abuse|privacy|webmaster|hostmaster|dpo)\b", re.I)
NO_ACCOUNT = frozenset("share direct about developer legal web explore accounts reel reels p tv stories oauth embed.js".split())  # pages of Instagram itself
EMPTY_TITLE = set("home homepage welcome to the official online site website store shop page index untitled".split())
NUMBER_WORDS = set(
    "two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty "
    "thirty forty fifty sixty seventy eighty ninety hundred thousand million billion dozen half double "
    "hundreds thousands millions billions dozens".split()
)
# A quote never begins or ends inside a word or a number. Or "12 days" on a page would prove "2 days", and "1.5" would prove "5".
_FROM = r"(?<![a-z\d])(?:(?<!\d[.,:/-])|(?!\d))"
_TO = r"(?![a-z\d])(?:(?<!\d)|(?![.,:/-]\d))"
# What an AI said about the fit before, up to its last "You decide." The end is missing when the words were too long.
_OLD_ADVICE = re.compile(
    r"\s*(?:\w+ ){0,2}\w+ (?:thinks that this (?:is a kind you skip|may be a client you want)|is not sure if this brand fits)\b(?:.*\bYou decide\.|.*)", re.S
)


# Your list -------------------------------------------------------------------------------------------------------------


def _line(value: Any, words: str, most: int = 120) -> str:
    value = " ".join(str(value or "").split())
    if len(value) > most or re.search(r"[<>]", value) or any(unicodedata.category(c) == "Cc" for c in value):
        raise ValueError(f"{words} must be one short line, without angle brackets.")
    return value


def _same(name: str) -> str:
    """Two spellings of one name become the same. A name of signs only is compared as it is."""
    return spoken(name).replace(" ", "") or name.casefold()


def _website(value: str) -> tuple[str, str]:
    """The address with https in front, and its domain."""
    value = value.strip()
    if not value:
        return "", ""
    site = domain(value)
    if not site or len(value) > 300 or re.search(r"[<>\"\\]", value) or "://" in value and not re.match(r"https?://", value, re.I):
        raise ValueError("The website is not right. Write it like https://shop.example.com, or leave it empty.")
    if any(web.under(site, shared) for shared in web.NEVER):
        raise ValueError("This is not the brand's own website. Write their own address, or leave it empty.")
    return (value if "://" in value else f"https://{value.lstrip('/')}"), site


def add_brand(
    conn: sqlite3.Connection, *, name: str, website: str = "", instagram: str = "", category: str = "", city: str = "",
    contact_name: str = "", contact_role: str = "", contact_email: str = "", notes: str = "",
) -> int:  # fmt: skip
    """Puts one brand on the list. A ValueError says in plain words why not."""
    name = _line(name, "The brand name")
    if not name:
        raise ValueError("Write the name of the brand.")
    website, site = _website(website or "")
    insta = handle(instagram or "")
    if (instagram or "").strip() and not insta:
        raise ValueError("The Instagram name is not right. Write it like @fakebrand, or leave it empty.")
    mail = (contact_email or "").strip()
    if mail and not ADDRESS.fullmatch(mail):
        raise ValueError("The email is not written like an email address.")
    row = {
        "name": name, "website": website, "domain": site, "instagram": insta, "category": _line(category, "The kind of brand"),
        "city": _line(city, "The city"), "contact_name": _line(contact_name, "The name of the person"),
        "contact_role": _line(contact_role, "The role"), "contact_email": mail,
        "notes": str(notes or "").replace("\r\n", "\n").strip()[:2000], "contact_source": YOU if mail else "",
    }  # fmt: skip
    if who := exclusions.hit(row, mail):
        raise ValueError(f"This is on your do-not-contact list ({who}).")
    others = db.rows(conn, "SELECT id, name, domain, instagram, contact_email FROM brands")
    for old in others:
        if site and old["domain"] == site or _same(old["name"]) == _same(name):
            raise ValueError(f"This brand is already on your list as {old['name']}.")
        if insta and old["instagram"] == insta:
            raise ValueError(f"This Instagram name is already on your list for {old['name']}.")
    if mail and (who := mail_of(conn, mail)):
        raise ValueError(f"This email is already on your list for {who}.")
    try:
        added = conn.execute(
            f"INSERT INTO brands({','.join(row)},created_at) VALUES ({','.join('?' * len(row))},?)", (*row.values(), clock.iso())
        ).lastrowid
    except sqlite3.IntegrityError:  # another window was quicker
        raise ValueError("This brand is already on your list.") from None
    assert added is not None
    if twin := next((o for o in others if near.maybe_same(o["name"], name)), None):
        asks.ask(conn, added, "twin", str(twin["id"]))
    return added


def mail_of(conn: sqlite3.Connection, mail: str, brand_id: int = 0) -> str:
    """The other brand on your list with this mailbox, or nothing. One person never gets a first email for two brands."""
    box = exclusions.mailbox(mail)
    return next((b["name"] for b in db.rows(conn, "SELECT name, contact_email FROM brands WHERE contact_email<>'' AND id<>?", brand_id) if exclusions.mailbox(b["contact_email"]) == box), "")


def moved_to(conn: sqlite3.Connection, brand_id: int, url: str) -> None:
    """You said that the new website is still theirs. Scout reads it from the start."""
    website, site = _website(search.own_site(url) or url)
    if other := db.scalar(conn, "SELECT name FROM brands WHERE domain=? AND id<>?", site, brand_id):
        raise ValueError(f"This website is on your list already, for {other}. Nothing was saved.")
    if who := exclusions.hit({"website": website}):
        raise ValueError(f"This is on your do-not-contact list ({who}). Nothing was saved.")
    conn.execute("UPDATE brands SET website=?, domain=?, scouted_at=NULL, scout_say='', next_try='' WHERE id=?", (website, site, brand_id))


def _records(text: str, mark: str) -> Iterator[tuple[int, list[str] | None]]:
    """Every row with its line number. A row with a quote mark that never closes comes as None, and the next line starts fresh."""
    lines = text.split("\n")
    at = 0
    while at < len(lines):
        cells, used = None, 1
        for more in range(1, 21):  # a note may run over some lines
            if at + more > len(lines):
                break
            try:
                found = list(csv.reader([one + "\n" for one in lines[at : at + more]], strict=True, delimiter=mark))
            except csv.Error as exc:
                if "unexpected end" in str(exc):
                    continue
                break
            cells, used = (found[0] if found else []), more
            break
        yield at + 1, cells
        at += used


def import_csv(conn: sqlite3.Connection, text: str) -> dict[str, Any]:
    """Adds many brands. A bad row is named with its line and never stops the others."""
    text = (text or "").lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    if not text.strip():
        raise ValueError("The file is empty.")
    first = next(line for line in text.split("\n") if line.strip())
    mark = max(",;\t", key=first.count)  # some programs write ; or a tab
    rows = [(n, cells) for n, cells in _records(text, mark) if cells is None or any(c.strip() for c in cells)]
    head = [re.sub(r"[\s\-]+", "_", c.strip().lower()) for c in rows[0][1] or []]
    while head and not head[-1]:
        head.pop()
    if "brand" not in head:
        raise ValueError(f"The first line must hold the names of the columns. One of them must be brand. You can use: {', '.join(COLUMNS)}.")
    if odd := [c for c in head if c not in COLUMNS]:
        raise ValueError(f"Scout does not know the column \"{odd[0][:40]}\". You can use: {', '.join(COLUMNS)}.")
    if len(set(head)) < len(head):
        raise ValueError("One column stands there two times.")
    if len(rows) - 1 > MOST_ROWS:
        raise ValueError(f"This file has {len(rows) - 1} brands. Add at most {MOST_ROWS} at once.")
    exclusions.read()  # a broken list stops the whole import with one message
    added, skipped = 0, []
    for line, cells in rows[1:]:
        name = ""
        try:
            if cells is None:
                raise ValueError("The quote marks in this line are not right.")
            row = dict(zip(head, (c.strip() for c in cells), strict=False))
            name = row.pop("brand", "")
            if any(c.strip() for c in cells[len(head) :]):
                raise ValueError("This line has too many columns. Put quote marks around words with a comma.")
            add_brand(conn, name=name, **row)
            added += 1
        except ValueError as exc:
            skipped.append({"line": line, "name": name[:80], "why": str(exc)})
    return {"added": added, "skipped": skipped}


def decide(conn: sqlite3.Connection, brand_id: int, status: str) -> None:
    """Your decision: good, no or stopped. Stopped also stops every text that waits, and puts the company on your do-not-contact list."""
    if status not in ("good", "no", "stopped"):
        raise ValueError("Pick good fit, not a fit or never contact.")
    b = _brand(conn, brand_id)
    if status == "good" and (who := exclusions.hit_person(conn, dict(b))):
        raise ValueError(f"This is on your do-not-contact list ({who}). It cannot be a good fit.")
    with approval._together(conn):
        conn.execute("UPDATE brands SET status=? WHERE id=?", (status, brand_id))
        if status == "good" and b["status"] == "no":  # you changed your mind, so Scout may ask again if the shop closed or moved
            conn.execute("DELETE FROM asks WHERE brand_id=? AND (kind IN ('dead','moved') AND answer='no' OR kind='twin' AND answer='yes')", (brand_id,))
        if status == "stopped":
            _stop_texts(conn, brand_id)
    if status == "stopped":
        from . import never  # late, because it needs the Writer, and the Writer needs this file

        try:
            never.shut_out(conn, brand_id, "you", was=(b["status"], b["scout_say"]))
        except ValueError as exc:
            raise ValueError(f"{b['name']} is stopped, but it could not go on your do-not-contact list. {exc}") from None


def _stop_texts(conn: sqlite3.Connection, brand_id: int) -> None:
    messages.stop(conn, brand_id, "You stopped this brand.")
    for d in db.rows(conn, "SELECT id FROM drafts WHERE brand_id=? AND status IN ('ready','approved','parked')", brand_id):
        if not approval._in_flight(conn, d["id"]):  # the Sender still has to write down what happened to that one
            conn.execute("UPDATE drafts SET status='blocked', approved_mark=NULL, why='You stopped this brand.' WHERE id=?", (d["id"],))


def _names(text: str, name: str) -> bool:
    """Also a name of two letters counts here, and "Mira Sample's pots"."""
    return exclusions.says(text, name) or bool(spoken(name)) and f" {spoken(name)} " in f" {spoken(text)} "


def names_of(conn: sqlite3.Connection, b: Mapping[str, Any]) -> list[str]:
    """The name of the person, and the LinkedIn name. That one names no person when it is the page of the brand itself."""
    person, found = b["contact_name"], messages.to(conn, b, "linkedin")
    return [n for n in dict.fromkeys((person, "" if _same(found) == _same(b["name"]) else found)) if n]


def _forget_places(conn: sqlite3.Connection, brand_id: int, about: Callable[[str], bool]) -> None:
    """The size and the followers have boxes for your own words, and the person can stand there too. The number of followers stays."""
    if (found := db.one(conn, "SELECT evidence, source FROM sizes WHERE brand_id=?", brand_id)) and any(map(about, found)):
        conn.execute("DELETE FROM sizes WHERE brand_id=?", (brand_id,))
        conn.execute("DELETE FROM size_looks WHERE brand_id=?", (brand_id,))
    if about(db.scalar(conn, "SELECT source FROM followers WHERE brand_id=?", brand_id) or ""):
        conn.execute("UPDATE followers SET source='you' WHERE brand_id=?", (brand_id,))


def forget_person(conn: sqlite3.Connection, brand_id: int) -> None:
    """Deletes what is kept about the person of this brand. Emails that left, or may have left, stay with their row in the send
    log, so nobody gets a first email two times. The do-not-contact list stays too. PRIVACY.md says the same to the user."""
    conn.execute("PRAGMA secure_delete=ON")  # deleted words are also wiped from the file
    with approval._together(conn):
        b = _brand(conn, brand_id)
        tables = {r[0] for r in db.rows(conn, "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('mail','held')")}
        if "mail" in tables and db.one(
            conn, "SELECT 1 FROM mail m JOIN drafts d ON d.id=m.draft_id WHERE d.brand_id=? AND m.state IN ('trying','accepted')", brand_id
        ):
            raise ValueError("An email to this person is on its way now. Try again in a few minutes. Nothing was deleted.")
        # Newest first, because a follow-up points to its first email.
        for d in db.rows(conn, "SELECT id FROM drafts WHERE brand_id=? AND status<>'sent' ORDER BY id DESC", brand_id):
            if approval._in_flight(conn, d["id"]):  # it may have left, so it belongs to the send log
                continue
            for table in tables:  # what is left here was refused or held back, so it never went out
                conn.execute(f"DELETE FROM {table} WHERE draft_id=?", (d["id"],))
            conn.execute("DELETE FROM drafts WHERE id=?", (d["id"],))
        if db.one(conn, "SELECT 1 FROM replies WHERE brand_id=?", brand_id):
            db.note(conn, f"wrote_back:{brand_id}", "yes")  # no word of theirs, only that nothing may start again by itself
        for r in db.rows(conn, "SELECT id FROM replies WHERE brand_id=?", brand_id):
            conn.execute("DELETE FROM note WHERE key IN (?,?)", (f"reply_flags:{r['id']}", f"orders:draft_reply:{r['id']}"))
        conn.execute("DELETE FROM replies WHERE brand_id=?", (brand_id,))
        names, mail = names_of(conn, b), b["contact_email"].casefold()
        about = lambda text: bool(mail and mail in text.casefold()) or any(_names(text, n) for n in names)
        for r in db.rows(conn, "SELECT id, text FROM loose_replies"):  # you did not say yet who wrote it, but it names them
            if about(r["text"]):
                if auditor.refusal(conn, r["text"]):
                    db.note(conn, f"wrote_back:{brand_id}", "yes")  # they want no more emails, and that counts without their words too
                conn.execute("DELETE FROM loose_replies WHERE id=?", (r["id"],))
        conn.execute("DELETE FROM doubts WHERE brand_id=?", (brand_id,))  # a sentence of the website can name them
        conn.execute("DELETE FROM note WHERE key=?", (f"shut:{brand_id}",))  # it holds a copy of the line on the list. The list itself stays
        messages.forget(conn, brand_id)
        call.forget(conn, brand_id, about)
        _forget_places(conn, brand_id, about)
        for f in db.rows(conn, "SELECT id, kind, text, quote FROM facts WHERE brand_id=?", brand_id):  # also those that you removed
            if f["kind"] in ("email", "person") or about(f["text"]) or about(f["quote"]):
                conn.execute("DELETE FROM facts WHERE id=?", (f["id"],))
        conn.execute("UPDATE brands SET contact_name='', contact_role='', contact_email='', contact_source='', contact_found_at='', scout_say='' WHERE id=?", (brand_id,))
        db.note(conn, f"no_person:{brand_id}", "yes")  # so Scout does not bring the name or the address back from the website
    if not conn.in_transaction:
        with contextlib.suppress(sqlite3.OperationalError):  # busy: SQLite empties its side file a little later by itself
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()


def standing(conn: sqlite3.Connection, brand_row: Any, me: profile.Profile | None = None) -> list[str]:
    """What is still missing before the Writer may write to this brand. `me` saves reading the settings again for each brand of a list."""
    out = []
    if brand_row["status"] == "stopped":
        out.append("This brand is stopped.")
    elif brand_row["status"] != "good":
        out.append("Mark it as a good fit.")
    if not brand_row["contact_email"]:
        out.append("Add the email of a person.")
    elif bad := mailcheck.known_bad(conn, brand_row["contact_email"]):
        out.append(bad)
    if not db.one(conn, "SELECT 1 FROM facts WHERE brand_id=? AND active=1 AND kind NOT IN ('email','person')", brand_row["id"]):
        out.append("Add one fact about the brand.")
    if brand_row["status"] != "stopped":
        with contextlib.suppress(ValueError):  # a list or settings that cannot be read are said on top of each page, and nothing is written then
            out += [near.WAITS] if near.question(conn, brand_row) else []
        out += [w] if (w := asks.waits(conn, brand_row["id"])) else []
        with contextlib.suppress(ValueError):
            out += size.waits(conn, brand_row["id"], me or profile.load())
    return out


def _brand(conn: sqlite3.Connection, brand_id: int) -> sqlite3.Row:
    if not (row := db.one(conn, "SELECT * FROM brands WHERE id=?", brand_id)):
        raise ValueError("There is no such brand.")
    return row


# Facts -----------------------------------------------------------------------------------------------------------------


def _tidy(text: Any) -> str:
    """One clean line without tags and hidden signs."""
    text = re.sub(r"<[^<>]{0,500}>", " ", unescape(_HUGE_SIGN.sub(" ", str(text or ""))))
    return " ".join("".join(c if unicodedata.category(c) not in ("Cc", "Cf", "Co", "Cs") else " " if c.isspace() else "" for c in text).split())


def _short(text: str, most: int = LONGEST_FACT) -> str:
    """Cut between two words, so no word or number is cut in half."""
    return text if len(text) <= most else text[: most - 2].rsplit(" ", 1)[0].rstrip(" ,;:") + "..."


def add_fact(conn: sqlite3.Connection, brand_id: int, text: str, source: str = "you", kind: str = "note") -> int:
    """A fact that you write down. If you removed the same one before, it comes back."""
    _brand(conn, brand_id)
    text = _tidy(text)
    if len(text) < 3:
        raise ValueError("Write the fact in one short sentence.")
    if len(text) > 500:
        raise ValueError("This is too long for one fact. Cut it in two.")
    return _keep_fact(conn, brand_id, text, source, kind)


def _keep_fact(conn: sqlite3.Connection, brand_id: int, text: str, source: str, kind: str, quote: str = "", how: str = "", day: str = "") -> int:
    conn.execute(
        "INSERT INTO facts(brand_id,kind,text,source,quote,how,day,created_at) VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(brand_id,text) DO UPDATE SET"
        " kind=excluded.kind, source=excluded.source, quote=excluded.quote, how=excluded.how, day=excluded.day, created_at=excluded.created_at, gone_at='',"
        " active=1 WHERE active=0",
        (brand_id, kind, text, source, quote, how, day, clock.iso()),
    )
    return int(db.scalar(conn, "SELECT id FROM facts WHERE brand_id=? AND text=?", brand_id, text))


def remove_fact(conn: sqlite3.Connection, fact_id: int) -> None:
    """The row stays, so that Scout does not bring a wrong fact back the next time."""
    if not conn.execute("UPDATE facts SET active=0, gone_at='' WHERE id=?", (fact_id,)).rowcount:
        raise ValueError("This fact is gone.")


# One page --------------------------------------------------------------------------------------------------------------


@dataclass
class Sheet:
    """What one page says."""

    url: str
    title: str = ""
    meta: dict[str, str] = field(default_factory=dict)
    links: list[tuple[str, str]] = field(default_factory=list)  # address, words
    data: list[dict[str, Any]] = field(default_factory=list)  # JSON-LD objects
    text: str = ""
    quotes: list[str] = field(default_factory=list)  # blocks that the page marks as the words of a customer
    flow: list[tuple[str, str, str]] = field(default_factory=list)  # headings and links in their order: tag, address, words
    kind: str = "home"  # what this page is about, a key of WANTED
    products: list[Any] = field(default_factory=list)  # of the public list of a shop


class _Parser(HTMLParser):
    UNSEEN = {"script", "style", "noscript", "template", "svg", "iframe", "object", "select", "textarea"}
    ALONE = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
    INLINE = {"a", "abbr", "b", "bdi", "cite", "code", "em", "font", "i", "mark", "small", "span", "strong", "sub", "sup", "u"}
    OPEN_ENDED = {"p", "li", "dt", "dd", "td", "th", "tr", "option"}  # often never closed. The next one of its kind ends it
    SAID = re.compile(r"(?:^|[\s_-])testimonials?(?:$|[\s_-])|review[\w-]*(?:body|text|content|quote)|rev__body", re.I)

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title: list[str] = []
        self.meta: dict[str, str] = {}
        self.links: list[tuple[str, list[str]]] = []
        self.scripts: list[list[str]] = []
        self.words: list[str] = []
        self.base = ""
        self._skip, self._deep = "", 0  # the unseen tag we are in, and how many of its kind are open
        self._title = self._json = self._link = False
        self.quotes: list[list[str]] = []
        self._said, self._said_deep = "", 0  # the tag around the words of a customer
        self.flow: list[tuple[str, str, list[str]]] = []
        self._heading: list[str] | None = None  # the words of the heading we are in

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._skip:
            if tag != self._skip:
                return
            if tag not in self.OPEN_ENDED:
                self._deep += 1
                return
            self._skip = ""
        have = {k: v or "" for k, v in reversed(attrs)}
        if tag == "meta":
            name = (have.get("property") or have.get("name") or "").strip().lower()
            if name and name not in self.meta:
                self.meta[name] = have.get("content", "")
            return
        if tag == "base":
            self.base = self.base or have.get("href", "")
        if tag == "script" and have.get("type", "").split(";")[0].strip().lower() == "application/ld+json":
            self._json = True
            self.scripts.append([])
            return
        hidden = "hidden" in have or have.get("aria-hidden", "").lower() == "true" or re.search(
            r"display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0(?![\d.])", have.get("style", ""), re.I
        )
        if tag not in self.ALONE and tag not in ("html", "body") and (tag in self.UNSEEN or hidden):
            self._skip, self._deep = tag, 1
            return
        if tag == "title":
            self._title = not self.title
        if tag == "a":
            self._link = bool(have.get("href"))
            if self._link:
                self.links.append((have["href"].strip(), []))
                if len(self.flow) < 4000:
                    self.flow.append(("a", have["href"].strip(), self.links[-1][1]))
        if tag in ("h1", "h2", "h3", "h4", "h5") and len(self.flow) < 4000:
            self._heading = []
            self.flow.append((tag, "", self._heading))
        if tag not in self.INLINE:
            self.words.append("\n")
            if self._said:
                self.quotes[-1].append("\n")
        if self._said == tag and tag in self.OPEN_ENDED:
            self._said = ""
        elif self._said == tag:
            self._said_deep += 1
        if not self._said and tag not in self.ALONE and tag not in ("html", "body") and len(self.quotes) < 60 and (
            "reviewbody" in have.get("itemprop", "").lower().split() or self.SAID.search(have.get("class", "")[:300])
        ):
            self._said, self._said_deep = tag, 1
            self.quotes.append([])

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag in ("svg", "iframe", "object"):  # only there does <tag/> also close it
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        if self._json and tag == "script":
            self._json = False
        elif self._skip:
            if tag == self._skip:
                self._deep -= 1
                if not self._deep:
                    self._skip = ""
        else:
            if tag == "title":
                self._title = False
            if tag == "a":
                self._link = False
            if tag in ("h1", "h2", "h3", "h4", "h5"):
                self._heading = None
            if tag not in self.INLINE:
                self.words.append("\n")
                if self._said:
                    self.quotes[-1].append("\n")
            if tag == self._said:
                self._said_deep -= 1
                self._said = self._said if self._said_deep else ""

    def handle_data(self, data: str) -> None:
        if self._json:
            self.scripts[-1].append(data)
        elif self._skip:
            return
        elif self._title:
            self.title.append(data)
        else:
            self.words.append(data)
            if self._said:
                self.quotes[-1].append(data)
            if self._link:
                self.links[-1][1].append(data)
            if self._heading is not None:
                self._heading.append(data)


def _objects(value: Any, deep: int = 0) -> Iterator[dict[str, Any]]:
    """The things that a JSON-LD block speaks about. A maker or an offer inside a thing is not one of them."""
    if deep > 6:
        return
    if isinstance(value, list):
        for one in value[:200]:
            yield from _objects(one, deep + 1)
    elif isinstance(value, dict):
        yield value
        for key in ("@graph", "mainEntity", "itemListElement", "item"):
            yield from _objects(value.get(key), deep + 1)


def read_page(url: str, html: str, kind: str = "home") -> Sheet:
    parser = _Parser()
    parser.feed(_HUGE_SIGN.sub(" ", html))
    parser.close()
    sheet = Sheet(url, _tidy("".join(parser.title)), {k: _tidy(v) for k, v in parser.meta.items()}, kind=kind)
    try:
        base = urljoin(url, parser.base if len(parser.base) <= web.LONGEST_ADDRESS else "")
    except ValueError:
        base = url
    for href, words in parser.links[:2000]:
        if len(href) > web.LONGEST_ADDRESS:
            continue
        try:
            sheet.links.append((urljoin(base, href), _tidy(" ".join(words))))
        except ValueError:
            continue
    for tag, href, words in parser.flow:
        with contextlib.suppress(ValueError):
            sheet.flow.append((tag, urljoin(base, href) if href and len(href) <= web.LONGEST_ADDRESS else "", _tidy(" ".join(words))))
    for script in parser.scripts[:40]:
        try:
            sheet.data += list(_objects(json.loads("".join(script), strict=False)))[:200]
        except (ValueError, RecursionError):
            continue
    lines = (_tidy(line) for line in "".join(parser.words).split("\n"))
    sheet.text = "\n".join(line for line in lines if line)
    sheet.quotes = ["\n".join(x for line in "".join(q).split("\n") if (x := _tidy(line))) for q in parser.quotes]
    return sheet


def _kinds(thing: dict[str, Any]) -> set[str]:
    kinds = thing.get("@type")
    return {str(k).rsplit("/", 1)[-1].lower() for k in (kinds if isinstance(kinds, list) else [kinds]) if k}


def _word(thing: dict[str, Any], key: str) -> str:
    value = thing.get(key)
    return _tidy(value) if isinstance(value, str | int) and not isinstance(value, bool) else ""


def _plain_facts(sheet: Sheet, name: str, home: bool) -> Iterator[tuple[str, str]]:
    """What the page says about itself, without any AI: kind and text."""
    if home and (set(spoken(sheet.title).split()) - EMPTY_TITLE - set(spoken(name).split())):
        yield "title", sheet.title
    yield "about", sheet.meta.get("description") or sheet.meta.get("og:description") or ""
    if sheet.meta.get("og:type", "").lower() in ("product", "og:product"):
        yield "product", sheet.meta.get("og:title", "")
    products = 0
    for thing in sheet.data:
        kinds = _kinds(thing)
        if kinds & ORGANIZATIONS:
            yield "about", _word(thing, "description")
            yield "about", _word(thing, "slogan")
            if re.match(r"(?:1[5-9]|20)\d\d\b", year := _word(thing, "foundingDate")):
                yield "story", f"Founded in {year[:4]}."
        elif "product" in kinds and products < 5 and (called := _word(thing, "name")):
            products += 1
            says = _word(thing, "description")
            yield "product", f"{called}: {says}" if says else called


def _emails(sheet: Sheet, sites: set[str], brand: str = "") -> Iterator[tuple[str, bool]]:
    """Addresses that the page shows, each with: is it theirs for sure? One of their own domain is, and one of a free mail service that carries the name of
    the brand or its website. A foreign one on the page for contact is only shown to you."""
    found = []
    for href, words in sheet.links:
        if href.lower().startswith("mailto:"):
            one, shown = unquote(href[7:]).split("?")[0].strip().lower(), {m[0].lower() for m in _IN_TEXT.finditer(words) if m[1]}
            found += [one] if not shown or one in shown else []  # the page shows one address and the link writes to another, so one is wrong
    found += [m[0] for m in _IN_TEXT.finditer(sheet.text) if m[1]]
    found += [_word(t, "email").removeprefix("mailto:") for t in sheet.data if _kinds(t) & (ORGANIZATIONS | {"contactpoint"})]
    seen: set[str] = set()
    names = {x for x in (_joined(brand), *(_joined(near._label(s)) for s in sites)) if len(x) > 3}
    for one in found:
        one = one.strip(" .").lower()
        front, _, host = one.rpartition("@")
        if len(seen) >= MOST_EMAILS:
            return
        if one in seen or not ADDRESS.fullmatch(one) or NO_PERSON.match(one) or mailcheck.useless(one):
            continue
        own = any(host == s or host.endswith(f".{s}") for s in sites)
        shown = host in exclusions.FREE_MAIL and sheet.kind in ("home", "contact", "about", "legal")
        theirs = shown and any(_joined(front).startswith(n) or len(n) > 5 and _joined(front).endswith(n) for n in names)  # lunamoonphoto is not Moon
        if own or shown:
            seen.add(one)
            yield one, own or theirs


def _joined(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", spoken(text))


def _handles(sheets: list[Sheet], b: Mapping[str, Any]) -> tuple[str, dict[str, str]]:
    """(the Instagram name that is clearly theirs or nothing, all names with their pages). They come from links on their own website. Instagram is never opened."""
    found: dict[str, str] = {}
    for s in sheets:
        same = [x for t in s.data if _kinds(t) & ORGANIZATIONS for x in (t.get("sameAs") if isinstance(t.get("sameAs"), list) else [t.get("sameAs")]) if isinstance(x, str)]
        for href in (*(href for href, _ in s.links), *same):
            if domain(href) in ("instagram.com", "m.instagram.com") and (name := handle(href)) and name not in NO_ACCOUNT:
                found.setdefault(name, s.url)
    names = {x for x in (_joined(b["name"]), _joined(near._label(b["domain"]))) if len(x) > 2}
    fits = [h for h in found if any(n in _joined(h) or len(_joined(h)) > 4 and _joined(h) in n for n in names)]
    return (fits[0] if len(fits) == 1 else ""), dict(list(found.items())[:4])


def _own_sites(*hosts: str) -> set[str]:
    """shop.example.com also writes from example.com."""
    out = set(hosts)
    for host in hosts:
        front, _, rest = host.partition(".")
        if front in ("shop", "store", "en", "us", "uk", "eu", "in", "m") and "." in rest and not near.SECOND.fullmatch(rest):  # co.uk belongs to nobody
            out.add(rest)
    return out - {""}


NO_TEXT = ("catalogue", "gone")


def _kind_of(url: str) -> str:
    label = re.sub(r"[\W_]+", " ", unquote(urlsplit(url).path)).lower()
    return next((kind for kind, wanted in WANTED if wanted.search(label)), "about")


def _next_pages(read: list[Sheet], had: set[str]) -> list[tuple[str, str]]:
    """(kind, address) of more pages of the same website, one of each kind that is in none of the pages so far. The privacy page is only for the address
    of the company."""
    site, seen, picked = domain(read[0].url), {s.url.rstrip("/") for s in read}, []
    choices = []
    for href, words in (link for s in read for link in s.links):
        parts = urlsplit(href)
        if parts.scheme not in ("http", "https") or domain(href) != site or A_FILE.search(parts.path):
            continue
        label = re.sub(r"[\W_]+", " ", f"{unquote(parts.path)} {words}").lower()
        if len(words) <= 60:
            choices.append((parts._replace(query="", fragment="").geturl(), label, bool(UNWANTED.search(label))))
    for kind, wanted in WANTED:
        fits = [url for url, label, no in choices if kind not in had and (not no or kind == "legal") and wanted.search(label) and url.rstrip("/") not in seen]
        if fits:
            best = min(fits, key=len)  # /about before /about/press/2020
            seen.add(best.rstrip("/"))
            picked.append((kind, best))
    return picked


# Scout goes and looks --------------------------------------------------------------------------------------------------


ASKS_AI = "The website holds orders for an AI. The app took them out. Look at the facts yourself before you go on."


def _flat(text: str) -> str:
    text = text.translate({0x2018: "'", 0x2019: "'", 0x201C: '"', 0x201D: '"', 0x2013: "-", 0x2014: "-"})
    return " ".join(text.casefold().split())


def _numbers(text: str) -> set[str]:
    digits = {re.sub(r"[,.](?=\d{3}(?!\d))", "", n) for n in re.findall(r"\d+(?:[.,]\d+)*", text)}
    return digits | (set(re.findall(r"[a-z]+", text.lower())) & NUMBER_WORDS)


def site_values(sheets: list[Sheet]) -> dict[str, str]:
    """What an AI gets to read of these pages, or nothing when they say too little. Only the best few, so each one has room."""
    best = sorted((s for s in sheets if s.kind in FOR_FACTS), key=lambda s: FOR_FACTS.index(s.kind))[:MOST_AI_PAGES]
    share = MOST_AI_TEXT // max(1, len(best))
    text = guard.clean("\n\n".join(s.text[:share] for s in best))[0]
    return {"text": lanes.masked(text)} if len(text) >= 40 else {}


def _ai_facts(sheets: list[Sheet], http: Any) -> list[tuple[str, str, str, str]] | None:
    """The proven facts that the AI found. None when no AI is ready."""
    if not (values := site_values(sheets)):
        return []
    try:
        return _proven(lanes.ask("read_site", "read_site.v1", values, http=http), sheets)
    except Exception as exc:  # the plain facts are good without an AI
        log.info("Scout works without AI now: %s", type(exc).__name__)
        return None


def _says(page: str, quote: str) -> bool:
    """Do these words stand on the page, letter by letter?"""
    return quote in page and bool(re.search(_FROM + re.escape(quote) + _TO, page))


def _proven(got: Mapping[str, Any], sheets: list[Sheet]) -> list[tuple[str, str, str, str]]:
    """Kind, text, page and proof of each fact that a quote on the page proves. The others are dropped."""
    found = got.get("facts")
    if lanes.orders(got) or not isinstance(found, list):
        return []
    pages, out = [(s.url, _flat(s.text)) for s in sheets if s.kind in FOR_FACTS], []
    for one in found[:12]:
        if not isinstance(one, dict) or not all(isinstance(one.get(k), str) for k in ("text", "quote")):
            continue
        says, quote = _tidy(one["text"]), _flat(one["quote"])
        url = next((u for u, words in pages if _says(words, quote)), "") if len(quote) >= 12 else ""
        if len(says) < 3 or not url or not _numbers(says) <= _numbers(quote) or re.search(r"@|://|[<>{}]", says):
            continue
        kind = str(one.get("kind") or "").strip().lower()
        out.append((kind if kind in ("product", "story", "material", "launch", "review", "place") else "note", says, url, quote))
    return out


def _skips(me: profile.Profile) -> bool:
    return bool(me.skip_clients or me.competitors or me.contact_rules)


def fit_values(conn: sqlite3.Connection, b: Mapping[str, Any], me: profile.Profile) -> dict[str, str]:
    """What an AI needs to say if this brand fits. Empty while there is no fact, or no answer on who you want and who you skip."""
    facts = db.rows(conn, "SELECT text FROM facts WHERE brand_id=? AND active=1 AND kind NOT IN ('email','person') ORDER BY id LIMIT 20", b["id"])
    if not facts or not (me.target_client or _skips(me)):
        return {}
    return {
        "owner_name": me.owner_name or "the owner", "brand_name": me.brand_name or "a small company", "sells": me.sold or "not known",
        "target_client": me.target_client or "not known", "skip_clients": me.skip_clients or "nobody", "company": b["name"],
        "problem": me.problem or "not known", "service_area": me.service_area or "not known", "languages": me.languages or "not known",
        "competitors": ", ".join(me.competitors) or "none", "contact_rules": " ".join(me.contact_rules) or "none",
        "facts": "\n".join(f"{n}. {lanes.masked(f['text'])}" for n, f in enumerate(facts, 1)),
    }  # fmt: skip


def _advice(got: Mapping[str, Any], me: profile.Profile, who: str) -> str:
    """One sentence for you. An answer that is not clear gives none."""
    fit, why = got.get("fit"), got.get("why")
    if lanes.orders(got) or fit not in ("good", "skip") or fit == "skip" and not _skips(me):
        return ""
    why = _short(re.sub(r"\s*[\u2012-\u2015]+\s*", ", ", _tidy(why)), 160) if isinstance(why, str) and not re.search(r"@|://|[<>{}]", why) else ""
    words = f"{who} thinks that this {'is a kind you skip' if fit == 'skip' else 'may be a client you want'}"
    return f"{words}: {why.rstrip('.')}. You decide." if why else f"{words}. You decide."


def _fit(conn: sqlite3.Connection, b: sqlite3.Row, http: Any) -> str:
    """What an AI thinks about your answers on who you want and who you skip. It is advice in one sentence. You decide."""
    try:
        me = profile.load()
        values = fit_values(conn, b, me)
        return _advice(lanes.ask("judge_fit", "judge_fit.v1", values, http=http), me, "The AI") if values else ""
    except (ValueError, lanes.LanesOff) as exc:
        log.info("No word on the fit now: %s", type(exc).__name__)
        return ""


def advise(conn: sqlite3.Connection, brand_id: int, got: Mapping[str, Any], who: str) -> str:
    """Saves what an AI agent thinks about this brand, in the place of older advice. The brand stays as it is: you decide."""
    b = _not_stopped(conn, brand_id, "It needs no advice.")
    if lanes.orders(got):
        raise ValueError("The facts may hold orders for an AI, so nothing was saved. Tell the owner to read the facts of this brand.")
    say = f"{who} is not sure if this brand fits. You decide." if got.get("fit") == "unsure" else _advice(got, profile.load(), who)
    if not say:
        raise ValueError('Give "fit" as good, skip or unsure, and "why" in one short sentence. Skip needs an answer of the owner on who to skip.')
    rest = _short(_OLD_ADVICE.sub("", b["scout_say"]).strip(), 499 - len(say))
    conn.execute("UPDATE brands SET scout_say=? WHERE id=?", (f"{rest} {say}".strip(), brand_id))
    return say


def _not_stopped(conn: sqlite3.Connection, brand_id: int, so: str) -> sqlite3.Row:
    b = _brand(conn, brand_id)
    if b["status"] == "stopped" or exclusions.hit(dict(b)):
        raise ValueError(f"This brand is stopped or on your do-not-contact list. {so}")
    return b


def _may_look(conn: sqlite3.Connection, brand_id: int) -> sqlite3.Row:
    b = _not_stopped(conn, brand_id, "Scout does not read it.")
    if not b["website"]:
        raise ValueError("There is no website yet. Add facts by hand.")
    return b


def read_site(conn: sqlite3.Connection, brand_id: int, *, http: Any = None, resolver: web.Resolver | None = None) -> list[Sheet]:
    """The pages of this brand's website, for an AI agent that looks for facts. Nothing is saved."""
    return [s for s in _read_site(_may_look(conn, brand_id), http, resolver, conn)[0] if s.kind not in NO_TEXT]


def look(
    conn: sqlite3.Connection, brand_id: int, *, http: Any = None, resolver: web.Resolver | None = None, said: Mapping[str, Any] | None = None,
    read: tuple[list[Sheet], int] | None = None,
) -> dict[str, Any]:  # fmt: skip
    """Reads the home page and up to twelve more pages of the same website. When the home page cannot be read, the reason is
    saved with the brand and raised as a ValueError. `said` holds the facts that an AI agent found. They need the same proof. `read` holds
    pages that were read just now, so a website is not visited twice. A fact that the website does not say any more is taken back."""
    b = _may_look(conn, brand_id)
    old = db.rows(conn, "SELECT * FROM facts WHERE brand_id=? AND active=1 AND how<>'' ORDER BY id", brand_id)
    try:
        sheets, missed = read or _read_site(b, http, resolver, conn, [f["source"] for f in old if f["kind"] != "launch"])
    except ValueError as exc:
        _failed(conn, b, exc)
        raise
    where, everything = domain(sheets[0].url), sheets
    if say := _doubt(conn, b, sheets[0], where):
        _remember(conn, brand_id, say)
        return {"facts": [], "say": say, "proven": 0}
    products = [p for s in sheets for p in s.products]
    sheets = [s for s in sheets if s.kind not in NO_TEXT]
    pages = [s for s in sheets if s.kind != "legal"]  # the privacy page is only for the address of the company
    # Tidied once more, because many pages write &amp;amp; for one &. What is left then is saved as it is, also a tag that hides in a tag.
    found = [_Found(kind, _tidy(text), s.url, how="code") for n, s in enumerate(pages) if s.kind in FOR_FACTS[:5] for kind, text in _plain_facts(s, b["name"], n == 0)]
    now = [*catalogue.best(pages, products), *catalogue.new(products), *signals.found(pages), *filter(None, [next(filter(None, (catalogue.rating(s, b["name"]) for s in pages)), None)])]
    found += [_Found(kind, _tidy(text), url, quote, "code", day) for kind, text, url, quote, day in now]
    db.tell.get()(f"Looking for facts about {b['name']}", "Scout")
    by_ai = _ai_facts(sheets, web._mock(http)) if said is None else _proven(said, sheets)
    found += [_Found(kind, text, url, quote, "ai") for kind, text, url, quote in by_ai or [] if not _known(quote, text, old)]
    asks_ai = any(guard.clean(s.text)[1] for s in sheets)
    found = [f for f in found if not guard.clean(f"{f.text}\n{f.quote}")[1]]
    sites, listed = _own_sites(b["domain"], where), exclusions.read()
    found += [_Found("quote", _tidy(text), url, _tidy(text).partition('"')[2].rstrip('"'), "ai") for text, url in people.quotes(pages, b["name"])]
    asked_out = bool(db.note(conn, f"no_person:{brand_id}"))  # you deleted this person, so no name and no address comes back by itself
    mails: dict[str, str] = {}
    foreign: dict[str, str] = {}
    for s in [] if asked_out else sheets:
        for one, theirs in _emails(s, sites, b["name"]):
            if not exclusions.hit({}, one, listed):
                (mails if theirs else foreign).setdefault(one, s.url)
    persons = [p for p in ([] if asked_out else people.leaders(pages, b["name"])) if not exclusions.hit({"contact_name": p.name}, listed=listed)]
    sure = persons[0].name if len([p for p in persons if p.clear]) == 1 else ""
    best = "" if b["contact_email"] or b["contact_source"] or not _own_sites(b["domain"]) & _own_sites(where) else _best(conn, mails, b["contact_name"] or sure, b["name"])
    found += [_Found("email", one, url) for one, url in [*sorted(mails.items(), key=lambda x: x[0] != best)[:5], *list(foreign.items())[:2]]]
    found += [_Found("person", f"{p.name}, {p.role}", p.source, p.quote) for p in persons]
    saved = []
    with approval._together(conn):
        now = _brand(conn, brand_id)
        if any(b[k] and not now[k] for k in ("contact_name", "contact_email")) or not asked_out and db.note(conn, f"no_person:{brand_id}"):  # reading takes a while, and "deleted" must stay true
            raise ValueError("You deleted the person while Scout read the website, so nothing was saved. Start Scout again if you want.")
        gone = _retire(conn, old, everything, found)
        seen = {spoken(r["text"]) for r in db.rows(conn, "SELECT text FROM facts WHERE brand_id=? AND gone_at=''", brand_id)}
        for f in found:
            text = _short(f.text)
            key = spoken(text)
            if len(text) < 3 or key in seen:  # also one that you removed
                continue
            seen.add(key)
            saved.append({"id": _keep_fact(conn, brand_id, text, f.url, f.kind, f.quote, f.how, f.day), "kind": f.kind, "text": text, "source": f.url})
        filled = _fill(conn, now, best, mails.get(best, ""), next((p for p in persons if p.name == sure), None))
        insta = _fill_instagram(conn, now, sheets)
        named = _listed_there(conn, now, pages, listed)
        states, unsure = size.find([(s.url, f"{s.text}\n{s.meta.get('description', '')}") for s in pages], b["name"])
        if states and size.scouted(conn, brand_id, states):
            unsure = f"It states a yearly revenue: {size.called(states['amount'], states['currency'])}."
    facts = [f for f in saved if f["kind"] not in ("email", "person")]
    say = [f"Read {len(sheets)} page{'' if len(sheets) == 1 else 's'}, found {len(facts)} new fact{'' if len(facts) == 1 else 's'}."]
    if gone:
        say.append(f"{gone} older fact{' does' if gone == 1 else 's do'} not stand there any more.")
    if missed:
        say.append(f"{missed} more page{'' if missed == 1 else 's'} could not be read.")
    if named:
        say.append("The website names somebody from your do-not-contact list. Answer the question about it first.")
    if "email" in filled:
        say.append("A public email of the company is saved as its address. You see it on each text before your yes.")
    elif any(f["kind"] == "email" for f in saved) and not now["contact_email"]:
        say.append("There is a public email. Check it, then save it yourself.")
    if "name" in filled:
        say.append(f"The website names {sure} as {next(p.role for p in persons if p.name == sure)}, so the name is saved too.")
    elif any(f["kind"] == "person" for f in saved) and not now["contact_name"]:
        say.append("The website names somebody who may lead the company. Look if it is right.")
    if insta:
        say.append(f"Its website links to @{insta} on Instagram.")
    if unsure:
        say.append(unsure)
    if asks_ai:
        say.append(ASKS_AI)
        db.step(conn, "Scout", ASKS_AI, "stuck", b["name"])
    if by_ai is None:
        say.append("No AI read the pages, so these are only the basic facts.")
    if not facts and not db.one(conn, "SELECT 1 FROM facts WHERE brand_id=? AND active=1 AND kind NOT IN ('email','person')", brand_id):
        say.append("The website says very little. Add a fact by hand.")
    db.tell.get()(f"Looking if {b['name']} fits", "Scout")
    if said is None and (fit := _fit(conn, b, web._mock(http))):
        say.append(fit)
    _remember(conn, brand_id, " ".join(say))
    return {"facts": saved, "say": " ".join(say), "proven": len(by_ai or [])}


@dataclass(frozen=True)
class _Found:
    """One fact before it is saved. `how` is code or ai for a fact that Scout may take back later."""

    kind: str
    text: str
    url: str
    quote: str = ""
    how: str = ""
    day: str = ""


def _doubt(conn: sqlite3.Connection, b: Mapping[str, Any], home: Sheet, where: str) -> str:
    """Why nothing is saved from this website now. It is one question to you, and after your yes Scout reads it again."""
    asks.drop(conn, b["id"], "dead", "moved")
    why, say = closed(home)
    if why and asks.said(conn, b["id"], "dead", why) != "yes":
        asks.ask(conn, b["id"], "dead", why, say, home.url)
        return f"{say} Scout saved nothing. Say on the page of this brand if it is still open."
    if not _same_house(b["domain"], where):
        asks.ask(conn, b["id"], "moved", where, "", home.url)
        return f"The website now leads to {where}. Scout saved nothing. Say on the page of this brand if that is the same company."
    return ""


def _listed_there(conn: sqlite3.Connection, b: Mapping[str, Any], pages: list[Sheet], listed: list[dict[str, str]]) -> bool:
    """Does their own website name somebody from your do-not-contact list? It may be a sister company, or only a neighbour. You decide."""
    asks.drop(conn, b["id"], "names")
    out = False
    for s in pages:
        for row, sentence in exclusions.named_on(s.text, listed, b["name"]):
            out = asks.ask(conn, b["id"], "names", near._candidate(row), sentence, s.url) or out
    return out


def _known(quote: str, text: str, old: Iterable[Mapping[str, Any]]) -> bool:
    """An AI finds other words for the same thing each time. A fact with the same proof, or with nearly the same words, is there already."""
    mine = set(spoken(text).split())
    return any(quote and f["quote"] and (quote in f["quote"] or f["quote"] in quote) or len(mine & (theirs := set(spoken(f["text"]).split()))) > 0.7 * len(mine | theirs) for f in old if f["how"] == "ai")


def _retire(conn: sqlite3.Connection, old: Iterable[Mapping[str, Any]], sheets: list[Sheet], found: Iterable[_Found]) -> int:
    """Takes back what Scout read there before and what does not stand there any more. Your own facts stay. A fact on a page that could not be read
    now stays too."""
    read, shop = {s.url for s in sheets}, any(s.kind == "catalogue" for s in sheets)
    words, now, n = [_flat(s.text) for s in sheets], {spoken(_short(f.text)) for f in found}, 0
    for f in old:
        if f["kind"] in ("email", "person") or f["source"] not in read and not (f["kind"] == "launch" and f["how"] == "code" and shop):
            continue
        there = spoken(f["text"]) in now or f["how"] == "ai" and any(_says(w, _flat(f["quote"])) for w in words)
        if not there:
            n += conn.execute("UPDATE facts SET active=0, gone_at=? WHERE id=? AND active=1", (clock.iso(), f["id"])).rowcount
    return n


_GENERAL = re.compile(r"(?:info|hello|hi|hey|hola|contact|contactus|office|mail|email|team|studio|founders?|owner)@")


def _best(conn: sqlite3.Connection, mails: Mapping[str, str], person: str, brand: str) -> str:
    """The address of this person, else the one for the whole company, or nothing. Only one that stands on the website, and only when its domain
    takes email. The desk for jobs, for the press or of an unknown colleague is only shown to you."""
    mails = {one: url for one, url in mails.items() if not mail_of(conn, one)}
    ranks = {one: {"person": 0, "shared": 1 if _GENERAL.match(one) else 2}.get(mailcheck.kind(one, person, brand), 9) for one in mails}
    ranks |= {one: 2 for one in mails if ranks[one] == 9 and one.rpartition("@")[2] in exclusions.FREE_MAIL and mailcheck.kind(one, person, brand) == "unknown"}  # it carries the name of the shop
    fits = sorted((one for one in mails if ranks[one] < 9), key=lambda one: ranks[one])  # the first on the website wins
    return next((one for one in fits[:3] if not mailcheck.look(conn, one)), "")


def _fill(conn: sqlite3.Connection, b: Mapping[str, Any], mail: str, source: str, who: people.Person | None) -> list[str]:
    """Fills only the empty boxes of the contact. A name goes in only when the address can belong to it, and never one that you said no to."""
    out = []
    if mail and not b["contact_email"] and not b["contact_source"]:
        conn.execute("UPDATE brands SET contact_email=?, contact_source=?, contact_found_at=? WHERE id=?", (mail, source, clock.iso(), b["id"]))
        out.append("email")
    mail = b["contact_email"] or (mail if out else "")
    if who and not b["contact_name"] and (not mail or mailcheck.kind(mail, who.name, b["name"]) in ("person", "shared")):
        if db.one(conn, "SELECT 1 FROM facts WHERE brand_id=? AND kind='person' AND active=1 AND text=?", b["id"], f"{who.name}, {who.role}"):
            conn.execute("UPDATE brands SET contact_name=?, contact_role=? WHERE id=?", (who.name, b["contact_role"] or who.role, b["id"]))
            out.append("name")
    return out


def _fill_instagram(conn: sqlite3.Connection, b: Mapping[str, Any], sheets: list[Sheet]) -> str:
    """The Instagram name that their own website links to goes into the empty box. When it is not clear whose it is, you are asked. It gives back the name."""
    asks.drop(conn, b["id"], "instagram")
    if b["instagram"]:
        return ""
    sure, found = _handles(sheets, b)
    free = lambda h: not (asks.said(conn, b["id"], "instagram", h) or exclusions.hit({"instagram": h}) or db.one(conn, "SELECT 1 FROM brands WHERE instagram=? AND id<>?", h, b["id"]))
    if sure and free(sure):
        conn.execute("UPDATE brands SET instagram=?, instagram_source=? WHERE id=?", (sure, found[sure], b["id"]))
        return sure
    for h, url in found.items() if not sure else ():
        if free(h):
            asks.ask(conn, b["id"], "instagram", h, source=url)
    return ""


def use_person(conn: sqlite3.Connection, brand_id: int, fact_id: int) -> str:
    """You said yes to a name that Scout found and was not sure about."""
    b = _brand(conn, brand_id)
    f = db.one(conn, "SELECT text FROM facts WHERE id=? AND brand_id=? AND kind='person' AND active=1", fact_id, brand_id)
    if not f:
        raise ValueError("This name is gone.")
    name, _, role = f["text"].rpartition(", ")
    if who := exclusions.hit(dict(b) | {"contact_name": name}):
        raise ValueError(f"This is on your do-not-contact list ({who}). Nothing was saved.")
    conn.execute("UPDATE brands SET contact_name=?, contact_role=? WHERE id=?", (name, role, brand_id))
    return name


def _read_site(b: Mapping[str, Any], http: Any, resolver: web.Resolver | None, conn: sqlite3.Connection | None = None, also: Iterable[str] = (),
               first: Callable[[Sheet], None] | None = None) -> tuple[list[Sheet], int]:  # fmt: skip
    """(the pages, how many could not be read). `also` are pages where a saved fact stands. `first` may stop after the home page with a ValueError."""
    with web.Reader(http, resolver, conn=conn) as reader:
        page = reader.get(b["website"])
        where = domain(page.url)
        if who := exclusions.hit({"website": page.url}):
            raise ValueError(f"The website leads to somebody on your do-not-contact list ({who}).")
        sheets, missed, had = [read_page(page.url, page.html)], 0, {"home"}
        if first:
            first(sheets[0])
        if closed(sheets[0])[0]:
            return sheets, 0
        for turn in range(2):  # a page can link to one that the home page does not name
            todo = _next_pages(sheets, had)[: MOST_PAGES + 1 - len(sheets) - missed]
            known = {url.rstrip("/") for _, url in todo} | {s.url.rstrip("/") for s in sheets}
            todo += [(_kind_of(url), url) for url in dict.fromkeys(also) if not turn and domain(url) == where and url.rstrip("/") not in known]
            for kind, url in todo:
                had.add(kind)
                try:
                    more = reader.get(url)
                except web.Enough:
                    return sheets, missed
                except web.WebError as exc:
                    if exc.status in (404, 410) and url in also:
                        sheets.append(Sheet(url, kind="gone"))  # the page is no more, so its facts go too
                        continue
                    missed += 1
                    if exc.until:  # the website wants a rest now
                        return sheets, missed
                    continue
                if domain(more.url) == where and more.url not in {s.url for s in sheets}:
                    sheets.append(read_page(more.url, more.html, kind))
        at, products = "", []
        with contextlib.suppress(web.Enough):  # the pages that were read already still count
            at, products = catalogue.read(reader, page.url, page.html)
        if products:
            sheets.append(Sheet(at, text="\n".join(p.name for p in products), kind="catalogue", products=products))
    return sheets, missed


_EMPTY_SITE = re.compile(
    r"domain (?:name )?(?:is|may be) for sale|buy this domain|this domain (?:is parked|has expired)|parked free|website (?:is )?(?:coming soon|under construction)"
    r"|account (?:has been )?suspended|default web ?page", re.I,
)  # fmt: skip
_SHUT = re.compile(
    r"\b(?:we (?:have|are|'ve|'re) (?:now |sadly |permanently )?clos(?:ed|ing) (?:our (?:doors|shop|store|business|studio)|down|for good|permanently)|(?:we are|we're|shop is|store is|business is)"
    r" (?:now )?(?:permanently closed|closed for good)|(?:is|are) no longer trading|(?:has|have) (?:ceased|stopped) trading|gone out of business)\b", re.I,
)  # fmt: skip


def closed(home: Sheet) -> tuple[str, str]:
    """(short name, one sentence) when this website is not in use: a shop behind a password, a domain for sale, or a shop that says goodbye. Else nothing."""
    text = f"{home.title} {home.text}"
    if urlsplit(home.url).path.rstrip("/").endswith("/password") or len(home.text) < 1500 and re.search(r"enter (?:store|shop) (?:using|with) password", text, re.I):
        return "password", "The shop is behind a password."
    if len(home.text) < 1500 and _EMPTY_SITE.search(text):
        return "unused", "The website is not in use."
    if len(home.text) < 6000 and _SHUT.search(text):
        return "closed", "The website says that it is closed."
    return "", ""


def _same_house(old: str, new: str) -> bool:
    """claymoon.example.com and shop.claymoon.example.com are one house, and so are two endings of the same name."""
    return not old or bool(_own_sites(old) & _own_sites(new)) or web.under(new, old) or web.under(old, new) or near._label(old) == near._label(new) != ""


def _called(home: Sheet, name: str) -> str:
    """The name of the company behind this website. The name from a search counts only when the website carries it too. Else the website says its own."""
    says = " ".join((home.title, home.meta.get("og:site_name", ""), home.text))
    same = spoken(name).replace(" ", "")
    if exclusions.says(says, name) or len(same) > 3 and same in spoken(domain(home.url)).replace(" ", ""):
        return name
    own = [home.meta.get("og:site_name", ""), *(_word(t, "name") for t in home.data if _kinds(t) & ORGANIZATIONS)]
    return next((x for x in own if 1 < len(x) <= 60 and not re.search(r"[<>]|://", x)), "")


def add_found(conn: sqlite3.Connection, lead: Mapping[str, Any], *, http: Any = None, resolver: web.Resolver | None = None) -> dict[str, Any]:
    """One company that the search found. Scout opens its website first. Only a website that works and names its company comes on your list, as a new
    brand that waits for your word. A ValueError says why it was left out."""
    def right(home: Sheet) -> None:  # asked before the other pages are opened
        if not search.own_site(home.url):
            raise ValueError("This is no website of one company.")
        if why := closed(home)[1]:
            raise ValueError(why if "password" in why or "closed" in why else "This website is not in use.")
        if not _called(home, lead["name"]):
            raise ValueError("The website does not name this company.")

    sheets, missed = _read_site(lead, http, resolver, conn, first=right)
    home = sheets[0]
    name = _called(home, lead["name"])
    brand_id = add_brand(conn, name=name, website=search.own_site(home.url), category=lead["kind"], city=lead["city"])
    return {"id": brand_id, "name": name, **look(conn, brand_id, http=http, resolver=resolver, read=(sheets, missed))}


def opinion(say: str) -> str:
    """good, skip or unsure: what an AI thought about the fit, read from the words that are saved with the brand. Empty when no AI said anything."""
    found = re.search(r"\b(thinks that this is a kind you skip|thinks that this may be a client you want|is not sure if this brand fits)\b", say or "")
    return {"thinks that this is a kind you skip": "skip", "thinks that this may be a client you want": "good"}.get(found[1], "unsure") if found else ""


def _remember(conn: sqlite3.Connection, brand_id: int, say: str) -> None:
    """A brand can be stopped while Scout reads. Then the reason of the stop stands there and must stay."""
    conn.execute("UPDATE brands SET scouted_at=?, scout_say=?, look_tries=0, next_try='' WHERE id=? AND status<>'stopped'", (clock.iso(), say[:500], brand_id))


def _failed(conn: sqlite3.Connection, b: Mapping[str, Any], exc: ValueError) -> None:
    """A website that is down is read again after one hour, six hours, and then after a day, two times. Every other reason stays, so nobody
    knocks at a closed door again and again."""
    if isinstance(exc, web.Enough):  # it says nothing about this website
        return
    if getattr(exc, "again", False) and b["scouted_at"]:  # what was read there before still counts, so only the next try moves
        conn.execute("UPDATE brands SET next_try=? WHERE id=? AND status<>'stopped'", (max(clock.iso(clock.epoch() + RETRY[-1]), exc.until or "", key=_moment), b["id"]))
        return None
    if not getattr(exc, "again", False):
        return _remember(conn, b["id"], str(exc))
    if (tries := b["look_tries"]) >= len(RETRY):
        return _remember(conn, b["id"], f"{exc} The app tried it {tries + 1} times.")
    conn.execute("UPDATE brands SET scout_say=?, look_tries=?, next_try=? WHERE id=? AND status<>'stopped'",
                 (f"{exc} The app tries it again later.", tries + 1, max(clock.iso(clock.epoch() + RETRY[tries]), exc.until or "", key=_moment), b["id"]))  # fmt: skip


def _moment(at: str) -> float:
    return datetime.fromisoformat(at).timestamp() if at else 0.0


def not_counted(conn: sqlite3.Connection, brand_ids: Iterable[int]) -> None:
    """Your internet was off, so these tries say nothing about the websites."""
    for one in brand_ids:
        conn.execute("UPDATE brands SET look_tries=max(0, look_tries-1), next_try=? WHERE id=? AND next_try<>''", (clock.iso(clock.epoch() + RETRY[0]), one))


# What waits for your look ----------------------------------------------------------------------------------------------


def held_back(conn: sqlite3.Connection, me: profile.Profile) -> dict[str, int]:
    """How many good brands wait for you before the Writer may start: for your look at Instagram, at the size, and in all. It only reads."""
    if not me.look_first and not size.limits(me):  # you did not ask for it
        return {"instagram": 0, "size": 0, "all": 0}
    asks = [size.waits(conn, b["id"], me) for b in db.rows(conn, "SELECT id FROM brands b WHERE status='good' AND NOT EXISTS (SELECT 1 FROM drafts"
            " WHERE brand_id=b.id AND kind='first' AND status='sent')") if not db.wrote_back(conn, b["id"])]  # fmt: skip
    return {"instagram": sum(size.LOOK_FIRST in a for a in asks), "size": sum(any(x != size.LOOK_FIRST for x in a) for a in asks), "all": sum(map(bool, asks))}
