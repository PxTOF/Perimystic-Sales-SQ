"""The do-not-contact list. It is one CSV file that you can also open in Numbers or Excel. It is read again before every yes and
before every email. While it cannot be read, nothing gets a yes and nothing is sent."""

from __future__ import annotations

import csv
import fcntl
import io
import re
import sqlite3
import unicodedata
from collections.abc import Mapping
from functools import lru_cache
from typing import Any, TextIO
from urllib.parse import urlsplit

from . import paths

HEADER = ["brand", "instagram", "domain", "email", "person", "reason"]
MOST = 300  # letters in one field. Python cannot read a CSV file with a very long one, and then no email could leave
FREE_MAIL = {
    "gmail.com", "googlemail.com", "yahoo.com", "hotmail.com", "outlook.com", "live.com", "icloud.com", "me.com", "aol.com",
    "proton.me", "protonmail.com", "gmx.com", "gmx.de", "zoho.com", "mail.com", "yahoo.co.in", "yahoo.co.uk", "rediffmail.com",
}  # fmt: skip
SHARED_SITES = FREE_MAIL | {
    "instagram.com", "facebook.com", "linkedin.com", "youtube.com", "tiktok.com", "x.com", "twitter.com", "threads.net",
    "pinterest.com", "linktr.ee", "google.com", "amazon.com", "etsy.com", "ebay.com", "wa.me", "whatsapp.com",
}  # fmt: skip


_remembered = lru_cache(maxsize=20_000)  # every page compares the same names again, so each one is folded only once


class ListBroken(ValueError):
    """Its words go on the page."""


@_remembered
def domain(value: str) -> str:
    """https://www.Shop.example.com/x becomes shop.example.com. Empty when it is not a website."""
    value = (value or "").strip().lower()
    if not value or re.search(r"[\s@]", value):
        return ""
    try:
        host = urlsplit(value if "//" in value else f"//{value}").hostname or ""
    except ValueError:
        return ""
    host = host.removeprefix("www.").rstrip(".")
    try:
        host = host.encode("idna").decode() if host else ""
    except UnicodeError:
        return ""
    return host if re.fullmatch(r"[a-z0-9\-]+(\.[a-z0-9\-]+)+", host) else ""


# Letters that look like plain Latin ones, most of them Cyrillic or Greek. The big and the small one of a letter do not always look like the same.
_LOOKS = str.maketrans(
    "\u0410\u0412\u0415\u041a\u041c\u041d\u041e\u0420\u0421\u0422\u0423\u0425\u0406\u0408\u0405\u04c0\u051a\u051c\u0430\u0435\u043e\u0440\u0441\u0443\u0445\u0456\u0458\u0455\u04bb\u04cf\u0501\u051b\u051d\u043a\u0251\u0261"
    "\u0391\u0392\u0395\u0396\u0397\u0399\u039a\u039c\u039d\u039f\u03a1\u03a4\u03a5\u03a7\u03b1\u03b9\u03ba\u03bd\u03bf\u03c1\u03c5\u03c7",
    "ABEKMHOPCTYXIJSIQWaeopcyxijshldqwkag" "ABEZHIKMNOPTYXaikvopux",
)


def _looks(text: str) -> str:
    return text.translate(_LOOKS)


def latin(text: str) -> str:
    """A letter that only looks like a Latin one counts as that one when it stands in a Latin word. So nobody hides a name or a price
    behind it. A word that is all Cyrillic or Greek stays as it is."""
    return re.sub(r"[^\W\d_]+", lambda m: _looks(m[0]) if re.search("[A-Za-z]", m[0]) else m[0], text)


def _seen(text: str) -> str:
    """The text as the eye sees it: without invisible signs, and with wide letters as normal ones."""
    return "".join(c for c in unicodedata.normalize("NFKC", text or "") if unicodedata.category(c) != "Cf")


@_remembered
def handle(value: str) -> str:
    value = _seen(value).strip().lower()
    if found := re.search(r"instagram\.com/(?:stories/)?@?([a-z0-9._]+)", value):
        value = found[1]
        if value in ("p", "reel", "reels", "stories", "explore", "tv", "accounts"):  # one post, and not a person
            return ""
    value = value.lstrip("@").strip("/").rstrip(".")
    return value if re.fullmatch(r"[a-z0-9._]{1,30}", value) else ""


@_remembered
def mailbox(value: str) -> str:
    """Two spellings of one Gmail mailbox become the same: dots and +tags do not count there."""
    value = (value or "").strip().lower()
    user, at, host = value.rpartition("@")
    if not at:
        return ""
    user = user.split("+")[0]
    if host in ("gmail.com", "googlemail.com"):
        user, host = user.replace(".", ""), "gmail.com"
    return f"{user}@{host}"


def _address(value: str) -> str:
    """The one bare address in "Mira <mira@x>", "mira@x (Mira)", "Email: mira@x" or "mailto:mira@x". Empty when it is not exactly one."""
    if len(value or "") > 1000:
        return ""
    value = _seen(value).strip().strip("\"'`,;").strip()
    if found := re.fullmatch(r"[^<>()@]*[<(]([^<>()]*@[^<>()]*)[>)]", value) or re.fullmatch(r"([^<>()\s]+@[^<>()\s]+)\s*\([^<>()@]*\)", value):
        value = found[1].strip()
    value = re.sub(r"^(?:e-?mail|to)\s*:\s*", "", value, flags=re.I)
    value = re.sub(r"\?.*$", "", value[7:]).lstrip("/").strip() if value.lower().startswith("mailto:") else value
    user, _, host = value.rpartition("@")
    if not re.fullmatch(r"[^\s@<>()\[\],;:\"\\*]+", user) or not re.fullmatch(r"[\w\-]+(?:\.[\w\-]+)+\.?", host):
        return ""
    try:
        return f"{user}@{host.rstrip('.').encode('idna').decode()}".lower()
    except UnicodeError:
        return ""


def _shared(host: str) -> bool:
    """A website of many people, also as m.facebook.com or in.linkedin.com."""
    return host in SHARED_SITES or re.sub(r"^(?:m|mobile|[a-z]{2})\.", "", host) in SHARED_SITES


# Accents of Latin, Greek and Cyrillic, and the points of Hebrew and Arabic. Many people leave them out.
_ACCENT = re.compile("[\u0300-\u036f\u0483-\u0489\u0591-\u05c7\u0610-\u061a\u064b-\u065f\u0670\u06d6-\u06ed\u1ab0-\u1aff\u1dc0-\u1dff\u20d0-\u20ff\ufe00-\ufe0f\ufe20-\ufe2f]")


# Letters that many people write in the plain way. Unicode has no accent to take away there.
_PLAIN = str.maketrans({"\u00f8": "o", "\u0142": "l", "\u0111": "d", "\u00e6": "ae", "\u0153": "oe", "\u0131": "i"})
_HIDDEN = re.compile("[\u00ad\u200b\u2060\ufeff\u200e\u200f\u202a-\u202e\u2066-\u2069]")  # signs that nobody can see


def spoken(text: str) -> str:
    """Only the words, so Caf\u00e9 Faux, cafe-faux and CAFE FAUX read the same. "&" and "and" are left out.
    The vowel signs of Hindi and other scripts are letters, so they stay."""
    text = latin(re.sub("['\u2018\u2019`]", "", _HIDDEN.sub("", text or ""))).casefold().translate(_PLAIN)
    out = ""
    for c in unicodedata.normalize("NFKD", text).casefold():
        if _ACCENT.match(c) or unicodedata.combining(c) == 7:  # 7 is the dot below a Hindi letter, which is often left out
            continue
        if c in "\u200c\u200d" and out and unicodedata.combining(out[-1]) == 9:  # only changes how a joined letter looks
            continue
        out += c if c.isalnum() or unicodedata.category(c)[0] == "M" else " "
    return " ".join(w for w in out.split() if w != "and")


@_remembered
def _key(name: str) -> str:
    """What two spellings of one name share. A name of signs only, or the name "And", is compared as it is."""
    return spoken(name).replace(" ", "") or " ".join((name or "").split()).casefold()


def _alike(one: str, other: str) -> bool:
    """Two spellings of one name, also when every letter of one of them only looks like a Latin one."""
    return _key(one) == _key(other) or _key(_looks(one)) == _key(_looks(other))


# Chinese, Japanese and Thai have no space between words.
_NO_SPACES = re.compile("[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff]{2,}")


def says(text: str, name: str) -> bool:
    """Is this name in the text? Also as "Fern Lane's", and as "FernLane" for "Fern Lane"."""
    return _says(_words(text), name)


def _words(text: str) -> str:
    """The spoken text in all its shapes: as it is, without each "'s", and with every look-alike letter as a Latin one. With a space at both ends."""
    text = text or ""
    shapes = dict.fromkeys((text, re.sub("['\u2018\u2019`]s\\b", "", text, flags=re.I), _looks(text)))
    return f" {' | '.join(dict.fromkeys(map(spoken, shapes)))} "


_spoken_name = _remembered(spoken)  # the names of the list, and not whole texts


def _says(words: str, name: str) -> bool:
    name = _spoken_name(name)
    if _NO_SPACES.fullmatch(name):
        return name in words
    if len(name) < 3:
        return False
    if f" {name} " in words:
        return True
    joined = name.replace(" ", "")
    # A short word could be made of two others by chance, like "into".
    return len(joined) > 6 and bool(re.search(f"(?<= ){' ?'.join(map(re.escape, joined))}(?= )", words))


@_remembered
def _person(name: str) -> tuple[str, ...]:
    """ "Sample, Mira" and "Mira Sample" are one person."""
    return tuple(sorted(spoken(name).split()))


def _under(host: str, listed: str) -> bool:
    return bool(host and listed) and (host == listed or host.endswith(f".{listed}") or listed.endswith(f".{host}"))


def read() -> list[dict[str, str]]:
    try:
        raw = paths.exclusions().read_bytes().decode("utf-8-sig")
        lines = list(csv.reader(io.StringIO(raw), strict=True))
    except FileNotFoundError:
        raise ListBroken(
            "The do-not-contact list is missing. Put exclusions.csv back in your data folder. If it is lost, write a new one. "
            f"Its first line must be: {','.join(HEADER)}"
        ) from None
    except (OSError, UnicodeDecodeError, csv.Error):
        raise ListBroken("The do-not-contact list cannot be read. Save exclusions.csv as CSV, UTF-8.") from None
    if "\0" in raw:  # a crash can leave empty signs where names should be
        raise ListBroken("The do-not-contact list is damaged. Put a good copy of exclusions.csv in your data folder.")
    if not lines or [c.strip().lower() for c in lines[0]] != HEADER:
        raise ListBroken(f"The first line of exclusions.csv must be: {','.join(HEADER)}")
    if len(lines) > 1 and any(lines[-1]) and len(lines[-1]) < len(HEADER) and not raw.endswith(("\n", "\r")):
        raise ListBroken("The last line of exclusions.csv is not whole. Look if a name is cut off there, and press Return at the end of the line.")
    out = []
    for n, cells in enumerate(lines[1:], 2):
        if not any(c.strip() for c in cells):
            continue
        if len(cells) > len(HEADER) and any(c.strip() for c in cells[len(HEADER):]):
            raise ListBroken(f"Line {n} of exclusions.csv has too many commas. Put quote marks around words with a comma.")
        row = dict(zip(HEADER, [c.strip() for c in cells] + [""] * len(HEADER), strict=False))
        if row["domain"] and not domain(row["domain"]):
            raise ListBroken(f"Line {n} of exclusions.csv: the domain is not a website.")
        if row["domain"] and _shared(domain(row["domain"])):
            raise ListBroken(f"Line {n} of exclusions.csv: many people use this website. Write the brand or its Instagram name in its own column.")
        if row["email"]:
            if not (bare := _address(row["email"])):
                raise ListBroken(
                    f"Line {n} of exclusions.csv: the email is not right. Write one address, like mira@fakebrand.example.com."
                    " To stop a whole company, use the domain column."
                )
            row["email"] = bare
        if row["instagram"] and not handle(row["instagram"]):
            raise ListBroken(f"Line {n} of exclusions.csv: the Instagram name is not right.")
        if not any(row[k] for k in HEADER[:5]):
            raise ListBroken(f"Line {n} of exclusions.csv has only a reason. Write who it is about.")
        out.append(row)
    return out


def hit(brand: dict[str, Any], to: str = "", listed: list[dict[str, str]] | None = None) -> str:
    """Why this brand or address may not be contacted, or an empty string. Any one match is enough."""
    listed = read() if listed is None else listed
    sites = {domain(str(brand.get("website") or "")), domain(str(brand.get("domain") or ""))}
    mails = {mailbox(x) for x in (to, str(brand.get("contact_email") or "")) if x}
    sites |= {m.rpartition("@")[2] for m in mails}
    sites -= {""} | SHARED_SITES
    name, person = str(brand.get("name") or ""), str(brand.get("contact_name") or "")
    for r in listed:
        same = (
            r["brand"] and _key(name) and _alike(r["brand"], name)
            or r["domain"] and any(_under(s, domain(r["domain"])) for s in sites)
            or r["email"] and mailbox(r["email"]) in mails
            or r["instagram"] and handle(r["instagram"]) == handle(str(brand.get("instagram") or ""))
            or r["person"] and _key(person) and (_alike(r["person"], person) or _person(r["person"]) == _person(person) != ())
        )
        if same:
            return r["brand"] or r["person"] or r["domain"] or r["email"] or r["instagram"]
    return ""


def hit_person(conn: sqlite3.Connection, brand: dict[str, Any], listed: list[dict[str, str]] | None = None) -> str:
    """The same as hit for a saved brand, and it also knows the LinkedIn name that you saved for the person."""
    listed = read() if listed is None else listed
    if who := hit(brand, listed=listed):
        return who
    found = conn.execute("SELECT name FROM linkedin WHERE brand_id=?", (brand["id"],)).fetchone()
    return "the LinkedIn name of the person" if found and hit({"name": found[0], "contact_name": found[0]}, listed=listed) else ""


def _shown(site: str) -> str:
    """xn--mnchen-3ya.example.com as people write it."""
    try:
        return site.encode("ascii").decode("idna") if "xn--" in site else ""
    except UnicodeError:
        return ""


def named_in(text: str, listed: list[dict[str, str]] | None = None) -> list[str]:
    """Everybody of the list who is named in the words. A false alarm costs one look, a miss could cost more."""
    listed = read() if listed is None else listed
    words, low, out = _words(text), _seen(text).casefold(), []
    for r in listed:
        for key in ("brand", "person"):
            if _says(words, r[key]):
                out.append(r[key])
        site = domain(r["domain"])
        # "shop." in front of a listed website is still that website, but "mira" in front of "sample.pots" is another name.
        looks = [(site, r"(?<![\w\-])"), (_shown(site), r"(?<![\w\-])"), (r["email"].lower(), r"(?<![\w.])"), (handle(r["instagram"]), r"(?<![\w.])")]
        for value, start in looks:
            if len(value) > 2 and re.search(rf"{start}{re.escape(value)}(?!\w)", low):
                out.append(value)
    return list(dict.fromkeys(out))


def named_on(text: str, listed: list[dict[str, str]], own: str) -> list[tuple[dict[str, str], str]]:
    """(row, sentence) for everybody of the list whom a website names. Only a name of two or more words in capitals counts, or a website, because one plain word
    stands on many pages. `own` is the name of the company itself."""
    out, low = [], " ".join(text.casefold().split())
    for r in listed:
        for name in (r["brand"], r["person"]):
            if len(name.split()) < 2 or " ".join(name.casefold().split()) not in low or _alike(name, own) or says(own, name) or says(name, own):
                continue
            found = re.search(rf"(?<!\w){r'\s+'.join(map(re.escape, name.split()))}(?!\w)", text, re.I)
            if found and all(w[:1].isupper() or not w[:1].isalpha() or w in ("and", "of", "the") for w in found[0].split()):
                out.append((r, _around(text, found.start(), found.end())))
                break
        else:
            site = domain(r["domain"])
            if site and site in low and (found := re.search(rf"(?<![\w\-]){re.escape(site)}(?!\w)", text, re.I)):
                out.append((r, _around(text, found.start(), found.end())))
    return out


def _around(text: str, start: int, end: int) -> str:
    """The sentence around these letters, not longer than a few lines."""
    first = max(text.rfind("\n", 0, start), text.rfind(". ", 0, start)) + 1
    last = min((x for x in (text.find("\n", end), text.find(". ", end)) if x >= 0), default=len(text))
    return " ".join(text[max(first, start - 120) : min(last + 1, end + 120)].split())


def same_key(row: Mapping[str, str]) -> tuple[str, ...]:
    """Two rows with the same key are about the same names, however they are written. The reason does not count."""
    get = lambda k: row.get(k) or ""
    return spoken(get("brand")), handle(get("instagram")), domain(get("domain")), mailbox(get("email")), spoken(get("person"))


def open_to_change() -> TextIO:
    """The file, open to be changed. A ListBroken says in plain words why that is not possible."""
    read()  # a list that is missing or broken is repaired by hand first
    try:
        return paths.exclusions().open("r+", encoding="utf-8", newline="")
    except OSError:
        raise ListBroken("Nothing was saved. The app may not change exclusions.csv in your data folder. Look at the rights of the file.") from None


def add(**given: str) -> None:
    """One more line at the end of the file. The other lines stay as they are."""
    row = {k: re.sub(r"\s+", " ", given.get(k) or "").strip() for k in HEADER}
    if not any(row[k] for k in HEADER[:5]):
        raise ValueError("Write a brand, a person, a website or an email.")
    if any(len(x) > MOST for x in row.values()):
        raise ValueError(f"This is too long for the do-not-contact list. Use at most {MOST} letters for each part.")
    if row["domain"]:
        row["domain"] = domain(row["domain"])
        if not row["domain"] or _shared(row["domain"]):
            raise ValueError("This is not the brand's own website. Write it like fakebrand.example.com, or leave it empty.")
    if row["instagram"]:
        row["instagram"] = handle(row["instagram"])
        if not row["instagram"]:
            raise ValueError("This is not an Instagram name. Write it like @fakebrand, or leave it empty.")
    if row["email"]:
        row["email"] = _address(row["email"])
        if not row["email"]:
            raise ValueError("This is not one email address. Write it like mira@fakebrand.example.com. To stop a whole company, write its website.")
    with open_to_change() as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        read()  # a broken list is repaired by hand first
        text = fh.read()
        if text and not text.endswith("\n"):
            fh.write("\n")
        csv.writer(fh, lineterminator="\n").writerow([row[k] for k in HEADER])


def sync(conn: sqlite3.Connection) -> int:
    """Stops every waiting text for somebody on the list. Returns how many were stopped."""
    from . import messages  # late, because it needs this file

    listed, stopped = read(), 0
    if not listed:
        return 0
    for b in conn.execute("SELECT * FROM brands WHERE status<>'stopped'").fetchall():
        if who := hit_person(conn, dict(b), listed):
            conn.execute("UPDATE brands SET status='stopped', scout_say=? WHERE id=?", (f"On the do-not-contact list ({who}).", b["id"]))
    # The Sender still has to write down how an email ended that is on its way. It can never go a second time.
    known = conn.execute("SELECT 1 FROM sqlite_master WHERE name='mail'").fetchone()
    leaving = {r[0] for r in conn.execute("SELECT draft_id FROM mail WHERE state<>'refused'")} if known else set()
    for d in conn.execute(
        "SELECT d.id, d.to_email, b.* FROM drafts d JOIN brands b ON b.id=d.brand_id WHERE d.status IN ('ready','approved','parked')"
    ).fetchall():
        if d[0] not in leaving and (d["status"] == "stopped" or hit(dict(d), d["to_email"], listed)):
            stopped += conn.execute(
                "UPDATE drafts SET status='blocked', approved_mark=NULL, why='On the do-not-contact list.' WHERE id=?", (d[0],)
            ).rowcount
    return stopped + messages.stop_listed(conn, listed)
