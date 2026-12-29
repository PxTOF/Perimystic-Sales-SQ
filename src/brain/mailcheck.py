"""Is this an address that somebody reads? It looks at the words of the address, and asks the internet if the domain takes email at all.
No email is sent for it, and no mailbox is asked. An address is never made up here."""

from __future__ import annotations

import logging
import re
import sqlite3
import subprocess
import unicodedata

from . import clock, db, exclusions

log = logging.getLogger("brain.mailcheck")
HOST = "/usr/bin/host"  # part of macOS. It asks for the mail server of a domain
GOOD_DAYS, BAD_DAYS = 7, 1  # so long an answer is believed before the domain is asked again
KEEPS = 7  # a no from the last round counts so long, also when nobody could ask again
_DOMAIN = re.compile(r"(?=.{4,253}\Z)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:[a-z]{2,24}|xn--[a-z0-9-]{2,59})")
THROWAWAY = frozenset(
    "mailinator.com guerrillamail.com guerrillamail.info sharklasers.com grr.la 10minutemail.com 10minutemail.net tempmail.com temp-mail.org temp-mail.io "
    "tempmail.net tempmailo.com yopmail.com yopmail.net throwawaymail.com trashmail.com trashmail.de getnada.com nada.email dispostable.com maildrop.cc "
    "mintemail.com mohmal.com fakeinbox.com mailnesia.com mailcatch.com spamgourmet.com moakt.com emailondeck.com tempinbox.com discard.email mytemp.email "
    "burnermail.io 33mail.com inboxkitten.com mail-temp.com minuteinbox.com tempail.com 1secmail.com spam4.me mailsac.com".split()
)
_NOBODY = re.compile(r"(?:no|do[._-]?not)[._-]?reply|mailer-daemon|postmaster|null|none")
# Words that a website template brings along, before somebody writes the real address there.
_EXAMPLE = re.compile(
    r"example|sample|test|tester|testing|demo|user|username|someone|somebody|anyone|name|firstname|lastname|first[._-]?last|firstname[._-]?lastname|your|yourname|"
    r"your[._-](?:name|email|address)|youremail|youraddress|email[._-]?address|john[._-]?doe|jane[._-]?doe|abc|abc123|xyz|xxx+|asdf|qwerty|filler|placeholder|dummy|"
    r"lorem|ipsum"
)
_TEMPLATE = frozenset(
    "domain.com yourdomain.com your-domain.com mydomain.com yourstore.com your-store.com mystore.com yourbrand.com yourcompany.com yoursite.com yourwebsite.com "
    "mysite.com website.com company.com email.com test.com sample.com wixpress.com sentry.io shopify.com myshopify.com wordpress.com godaddy.com squarespace.com".split()
)
SHARED = frozenset(
    "info hello hi hey hola contact contacts contactus care cares wecare customer customers customercare customerservice customersupport support help helpdesk assist "
    "assistance concierge service services sales order orders enquiry enquiries inquiry inquiries query queries question questions office team shop store ecom ecommerce "
    "online web website mail email inbox connect feedback reach talk chat ask say love delight happy smile welcome write marketing social socialmedia content collab collabs "
    "collaborate collaboration collaborations business founder founders cofounder owner studio".split()
)
_JOINS = frozenset("the to us me my we our you your for at of and with now here there lets is it all any official".split())
SIDE = frozenset(
    "press pr media publicity wholesale bulk b2b trade export exports import imports distributor distributors distribution dealer dealers dealership franchise franchisee "
    "franchising stockist stockists retail vendor vendors supplier suppliers procurement purchase sourcing warehouse logistics dispatch shipping delivery events event "
    "workshop workshops gifting corporate partner partners partnership partnerships affiliate affiliates influencer influencers creator creators agency tech dev "
    "developer".split()
)
# Here an offer is read as a job application, a refund or a legal letter.
WRONG = frozenset(
    "hr humanresources career careers job jobs hrd recruit recruiter recruitment recruiting hiring hire vacancy vacancies intern interns internship internships cv cvs resume "
    "resumes joinus workwithus apply talent privacy dpo gdpr dataprotection legal law lawyer grievance grievances complaint complaints compliance nodal return returns refund "
    "refunds exchange exchanges cancellation cancellations account accounts accounting finance billing invoice invoices payroll tax gst security abuse webmaster postmaster "
    "hostmaster".split()
)


def _parts(address: str) -> tuple[str, str]:
    front, _, host = address.strip().rstrip(".").casefold().rpartition("@")
    return front, host


def _plain(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text.casefold()) if "a" <= c <= "z")


def _made_of(text: str, words: frozenset[str] | set[str]) -> bool:
    """Can the text be cut into these words, with no letter left over? hellostudio is hello and studio."""
    ends = [True] + [False] * len(text)
    for end in range(1, len(text) + 1):
        ends[end] = any(ends[start] and text[start:end] in words for start in range(end))
    return bool(text) and ends[-1]


def useless(address: str) -> bool:
    """An example that a website template brought along, a machine, or a mailbox for one day."""
    front, host = _parts(address)
    return len(front) > 64 or bool(_NOBODY.fullmatch(front) or _EXAMPLE.fullmatch(front)) or host in THROWAWAY or host in _TEMPLATE


def kind(address: str, person: str = "", brand: str = "") -> str:
    """Who reads this address, as far as its words say it: person (of this name), shared (the whole company), side (another desk), wrong (jobs,
    refunds, legal), useless (an example or a machine), or unknown."""
    front, host = _parts(address)
    if useless(address):
        return "useless"
    words = [w for w in re.split(r"[^a-z]+", front) if w]
    whole, name = "".join(words), [p for p in map(_plain, person.split()) if p]
    if name:
        first, last = name[0], name[-1] if len(name) > 1 else ""
        if whole in {x for x in (first, first + last, last + first if last else "", first[0] + last if last else "", first + last[:1]) if len(x) > 1}:
            return "person"
    if any(w in WRONG for w in words) or whole in WRONG or re.match(r"grievance|career|privacy|recruit|hiring|compliance|legal", whole):
        return "wrong"
    own = {w for w in (_plain(brand), _plain(host.split(".")[0]), *map(_plain, brand.split())) if len(w) > 1}
    if _made_of(whole, SHARED | _JOINS | own) and not whole.isdigit():
        return "shared"
    return "side" if any(w in SIDE for w in words) or _made_of(whole, SHARED | _JOINS | SIDE | own) else "unknown"


# Does the domain take email? -------------------------------------------------------------------------------------------


def _host(domain: str, what: str) -> str | None:
    """What macOS says about this domain. None when it could not ask. Tests put a pretend answer here."""
    try:
        got = subprocess.run([HOST, "-W", "3", "-R", "1", "-t", what, f"{domain}."], capture_output=True, text=True, timeout=8, check=False, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    said = got.stdout + got.stderr
    return said if not got.returncode or "NXDOMAIN" in said else None


def takes_mail(domain: str) -> bool | None:
    """False only when the internet says so clearly. None when nobody knows, for example without internet."""
    if not _DOMAIN.fullmatch(domain):
        return False
    if (said := _host(domain, "MX")) is None:
        return None
    if "NXDOMAIN" in said:
        return False
    if servers := re.findall(r"mail is handled by \d+ (\S+)", said):
        return any(s != "." for s in servers)  # one lone point says that this domain never takes email
    for what in ("A", "AAAA"):  # without a mail server of its own, email goes to the address of the domain itself
        if (said := _host(domain, what)) is None:
            return None
        if re.search(r"has (?:IPv6 )?address", said):
            return True
    return False


def _kept(conn: sqlite3.Connection, domain: str) -> sqlite3.Row | None:
    return db.one(conn, "SELECT ok, at FROM mail_domains WHERE domain=?", domain)


def came_back(conn: sqlite3.Connection, address: str) -> bool:
    """Did an email to this mailbox come back?"""
    return bool(db.one(conn, "SELECT 1 FROM bad_emails WHERE mailbox=?", exclusions.mailbox(address)))


def give_up(conn: sqlite3.Connection, address: str, why: str) -> None:
    """The Sender says that this one came back. Nobody uses it again."""
    conn.execute("INSERT OR REPLACE INTO bad_emails VALUES (?,?,?)", (exclusions.mailbox(address), why[:300], clock.iso()))


def known_bad(conn: sqlite3.Connection, address: str) -> str:
    """Why nobody would get an email to this address, or an empty string. It only reads what is known already, so every page may ask."""
    front, host = _parts(address)
    if not host:
        return ""
    if _NOBODY.fullmatch(front):
        return "Nobody reads this address. Save another one."
    if host in THROWAWAY:
        return "This is a throwaway address. Save another one."
    if came_back(conn, address):
        return "An email to this address came back. Save another one."
    found = _kept(conn, host)
    return f"No email arrives at {host}. Check the address." if found and not found["ok"] and clock.days_since(found["at"]) <= KEEPS else ""


def look(conn: sqlite3.Connection, address: str, *, now: bool = False) -> str:
    """The same, and it asks the internet when the last answer is old. `now` asks in any case. Without a clear answer the old one stays."""
    host = _parts(address)[1]
    found = _kept(conn, host) if host else None
    if host and host not in THROWAWAY and (now or not found or clock.days_since(found["at"]) >= (GOOD_DAYS if found["ok"] else BAD_DAYS)):
        if (ok := takes_mail(host)) is not None:
            conn.execute("INSERT OR REPLACE INTO mail_domains VALUES (?,?,?)", (host, int(ok), clock.iso()))
        elif found is None:
            log.info("Nobody could say if a domain takes email.")
    return known_bad(conn, address)


def waiting(conn: sqlite3.Connection) -> int:
    """Asks again for each email that waits, one time a day. Returns how many of them would not arrive."""
    seen = {_parts(d["to_email"])[1]: d["to_email"] for d in db.rows(conn, "SELECT DISTINCT to_email FROM drafts WHERE kind<>'reply' AND status IN ('ready','approved')")}
    return sum(bool(look(conn, one)) for one in seen.values())
