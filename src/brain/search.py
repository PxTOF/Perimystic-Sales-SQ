"""Looks for new companies on the internet, from your answers on who you want and where you work. Two free ways, one after the other: the
web search of an AI service that you gave a free key for, and the open map OpenStreetMap, which needs no key.

What comes back is only a lead: a name and a website. Scout opens each website itself before a company comes on your list. Your own name, your
brand and your list never leave this Mac for a search."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx

from . import clock, db, exclusions, lanes, places, profile, web

log = logging.getLogger("brain.search")

MAP = "https://overpass.private.coffee/api/interpreter"  # a free server for the map. Its rules allow this use, also for a business
MAP_NAME, MAP_PAGE = "OpenStreetMap", "https://www.openstreetmap.org/"
MAP_WAITS = (11, 11, 15, 20, 30, 45, 60)  # it is often too busy for some minutes, and asks for at least 10 seconds before the next try
MAP_SECONDS = 60.0
MOST_BYTES = 3_000_000
RADIUS = 12_000  # meters around the middle of a city
MOST_LEADS = 80  # of one question to the map
SEARCHES = 3  # new questions in one press
AGAIN_DAYS = 30  # after these days the same question may be asked again
STEP = Callable[[str, str], None]
# Websites about many companies. They are never a company that you want.
PORTALS = {
    "yelp.com", "tripadvisor.com", "wikipedia.org", "wikimedia.org", "reddit.com", "quora.com", "medium.com", "substack.com", "trustpilot.com", "yellowpages.com",
    "crunchbase.com", "glassdoor.com", "indeed.com", "booking.com", "airbnb.com", "ebay.co.uk", "alibaba.com", "aliexpress.com", "indiamart.com", "justdial.com",
    "flipkart.com", "walmart.com", "target.com", "notonthehighstreet.com", "faire.com", "foursquare.com", "openstreetmap.org", "bing.com", "yahoo.com",
    "duckduckgo.com", "github.com", "blogspot.com", "wordpress.com", "vimeo.com", "spotify.com", "apple.com", "microsoft.com", "business.site", "goo.gl", "bit.ly",
    "linkin.bio", "beacons.ai", "carrd.co", "timeout.com", "thefork.com", "ubereats.com", "deliveroo.com", "just-eat.com", "zomato.com", "swiggy.com",
}  # fmt: skip
_SHOPS = re.compile(r"^(?:[\w-]+\.)*(?:amazon|ebay|etsy|google|yelp|tripadvisor|facebook|instagram|booking)\.[a-z]{2,3}(?:\.[a-z]{2})?$")


class Nothing(ValueError):
    """No search was possible. Its words go on the page."""


@dataclass(frozen=True)
class Lead:
    name: str
    website: str
    city: str = ""
    kind: str = ""
    via: str = ""  # who named it
    source: str = ""  # the page where it stands


@dataclass(frozen=True)
class Plan:
    kinds: tuple[str, ...]  # in words, the best first
    tags: tuple[str, ...]  # for the map
    cities: tuple[tuple[str, float, float], ...]
    known_place: bool  # did you say where you work?


# Who and where ---------------------------------------------------------------------------------------------------------


def ready(me: profile.Profile) -> bool:
    return bool(me.target_client.strip())


def _skipped(me: profile.Profile) -> set[str]:
    """The tags of all that you skip. They are never searched, whoever made the plan."""
    return {tag for _, tags in places.kinds(" ".join((me.skip_clients, *me.contact_rules))) for tag in tags} if me.skip_clients or me.contact_rules else set()


def by_hand(me: profile.Profile) -> Plan:
    """A plan from the words of your answers alone, without any AI."""
    skip = _skipped(me) - {t for name, _, tags in places.KINDS if name in places.WIDE for t in tags}
    found = places.kinds(me.target_client)
    tags = [t for t in dict.fromkeys(t for _, ts in found for t in ts) if t not in skip]
    cities, known = places.cities(me.service_area)
    return Plan(tuple(name for name, ts in found if set(ts) & set(tags)), tuple(tags[:8]), tuple(cities), known)


def _words(value: Any, most: int) -> str:
    text = " ".join(str(value or "").split()) if isinstance(value, str) else ""
    return text if 2 < len(text) <= most and not re.search(r"[<>{}@\\\"]|://", text) else ""


def _by_ai(me: profile.Profile, http: Any) -> Plan | None:
    hand = by_hand(me)
    try:
        got = lanes.ask("plan_search", "plan_search.v1", {
            "target_client": lanes.masked(me.target_client), "skip_clients": lanes.masked(" ".join((me.skip_clients, *me.contact_rules))) or "nobody",
            "sells": lanes.masked(me.sold) or "not known", "service_area": lanes.masked(me.service_area) or "not known",
        }, http=http)  # fmt: skip
    except Exception as exc:  # the words of your answers are a good plan too
        log.info("The search is planned without AI: %s", type(exc).__name__)
        return None
    if lanes.orders(got):
        return None
    lists = {k: v if isinstance(v := got.get(k), list) else [] for k in ("kinds", "tags", "places")}
    skip = _skipped(me)
    kinds = [w for x in lists["kinds"][:6] if (w := _words(x, 60)) and not (skip and {t for _, ts in places.kinds(w) for t in ts} & skip)]
    tags = [x for x in lists["tags"][:8] if isinstance(x, str) and places.TAG.fullmatch(x) and x not in skip]
    if not kinds and not tags:
        return None
    named, known = places.cities(" , ".join(w for x in lists["places"][:8] if (w := _words(x, 80))))
    # Only cities inside the area that you named count. An AI may not send the app somewhere else.
    allowed = {c[0] for c in hand.cities} if hand.known_place else {c[0] for c in named}
    picked = tuple(c for c in named if c[0] in allowed) if known else ()
    return Plan(tuple(kinds) or hand.kinds, tuple(tags) or hand.tags, tuple(dict.fromkeys(picked + hand.cities)), hand.known_place)


def plan(conn: sqlite3.Connection, me: profile.Profile, http: Any = None) -> Plan:
    """The plan of an AI is kept until you change an answer, so it is asked only one time."""
    mark = hashlib.sha256(json.dumps([me.target_client, me.skip_clients, me.contact_rules, me.sold, me.service_area]).encode()).hexdigest()[:16]
    kept, _, rest = db.note(conn, "search_plan").partition(" ")
    if kept == mark:
        try:
            d = json.loads(rest)
            return Plan(tuple(d["kinds"]), tuple(d["tags"]), tuple((str(n), float(a), float(b)) for n, a, b in d["cities"]), bool(d["known_place"]))
        except (ValueError, KeyError, TypeError):
            log.info("The kept search plan cannot be read, so a new one is made")
    if made := _by_ai(me, http):
        db.note(conn, "search_plan", f"{mark} {json.dumps(made.__dict__)}")
        return made
    return by_hand(me)


# The open map ----------------------------------------------------------------------------------------------------------


def question(tags: Iterable[str], lat: float, lon: float) -> str:
    """One small question to the map: companies of these kinds around this place that have a website."""
    by_key: dict[str, list[str]] = {}
    for tag in tags:
        key, _, value = tag.partition("=")
        by_key.setdefault(key, []).append(value)
    near = f"(around:{RADIUS},{lat:.3f},{lon:.3f})"
    parts = [f'nwr["{key}"~"^({"|".join(values)})$"]["{site}"]{near};' for key, values in by_key.items() for site in ("website", "contact:website")]
    return f"[out:json][timeout:25][maxsize:67108864];({''.join(parts)});out tags {MOST_LEADS * 2};"


def _post(asked: str, http: Any) -> httpx.Response:
    """One question. Only this one address is ever asked, it gets no cookie, and no answer can send us somewhere else."""
    body, until = bytearray(), time.monotonic() + MAP_SECONDS
    with (
        httpx.Client(transport=http, timeout=httpx.Timeout(MAP_SECONDS, connect=10.0), trust_env=False, follow_redirects=False,
                     headers={"User-Agent": web.USER_AGENT}) as client,
        client.stream("POST", MAP, data={"data": asked}) as got,
    ):  # fmt: skip
        for part in got.iter_bytes():
            body += part
            if len(body) > MOST_BYTES or time.monotonic() > until:
                raise httpx.ReadTimeout("")
        return httpx.Response(got.status_code, content=bytes(body))


def on_map(kind: str, tags: Iterable[str], city: tuple[str, float, float], tell: STEP, *, http: Any = None, sleep: Callable[[float], None] = time.sleep) -> list[Lead]:
    asked = question(tags, city[1], city[2])
    for turn in range(1, len(MAP_WAITS) + 2):
        try:
            got = _post(asked, http)
        except httpx.HTTPError:
            raise Nothing("The open map does not answer. Look at your internet and try again later.") from None
        if got.status_code == 200:
            break
        if got.status_code not in (429, 502, 503, 504) or turn > len(MAP_WAITS):
            raise Nothing("The open map is too busy now. Press Start finding clients again in a few minutes.")
        tell(f"The free map is busy. Trying again for {city[0]}, try {turn + 1} of {len(MAP_WAITS) + 1}", "Scout")
        sleep(MAP_WAITS[turn - 1])
    try:
        things = json.loads(got.content)["elements"]
        assert isinstance(things, list)
    except (ValueError, KeyError, TypeError, AssertionError, RecursionError):
        raise Nothing("The open map gave an answer that cannot be read. Try again later.") from None
    out = []
    for x in things:
        tag = x.get("tags") if isinstance(x, dict) else None
        if not isinstance(tag, dict) or tag.get("brand") or tag.get("brand:wikidata"):  # one shop of a chain
            continue
        name, site = tag.get("name:en") or tag.get("name"), tag.get("website") or tag.get("contact:website")
        if not isinstance(name, str) or not isinstance(site, str):
            continue
        where = f"{MAP_PAGE}{x['type']}/{x['id']}" if x.get("type") in ("node", "way", "relation") and isinstance(x.get("id"), int) else MAP_PAGE
        what = next((t for t in tags if tag.get(t.partition("=")[0]) == t.partition("=")[2]), "")
        called = next((n for n, _, ts in places.KINDS if what in ts and n not in places.WIDE), kind)
        out.append(Lead(name, site.split(";")[0].strip(), str(tag.get("addr:city") or city[0]), called, MAP_NAME, where))
    return out


# The web search of an AI service -----------------------------------------------------------------------------------------


def on_web(me: profile.Profile, kind: str, place: str, http: Any = None) -> list[Lead]:
    """What the web search of your own free AI service names. LanesOff when none is ready. An address that it made up fails later, because Scout opens each one."""
    got = lanes.ask("search_web", "search_web.v1", {
        "kind": kind, "place": place, "target_client": lanes.masked(me.target_client), "skip_clients": lanes.masked(me.skip_clients) or "nobody",
    }, http=http)  # fmt: skip
    found, via = got.get("companies"), lanes.label(got.model)
    out = []
    for x in found[:20] if isinstance(found, list) else []:
        if isinstance(x, dict) and isinstance(x.get("name"), str) and isinstance(x.get("website"), str):
            site = x["website"].strip()
            out.append(Lead(x["name"], site, _words(x.get("city"), 60) or place, kind, f"the web search of {via}", site))
    return out


# What is kept ----------------------------------------------------------------------------------------------------------


def own_site(address: str) -> str:
    """The home page of a company's own website, or nothing. A page of a big portal is no company."""
    site = exclusions.domain(address)
    if not site or len(address) > web.LONGEST_ADDRESS or any(web.under(site, x) for x in web.NEVER | PORTALS) or _SHOPS.match(site):
        return ""
    secure = "http" if address.lower().startswith("http://") else "https"
    host = urlsplit(address if "//" in address else f"//{address}").hostname or site
    try:
        return f"{secure}://{host.encode('idna').decode()}/"
    except UnicodeError:
        return ""


def keep(conn: sqlite3.Connection, leads: Iterable[Lead]) -> int:
    """Puts new leads in the row. Left out: who is on your list or was a lead before, who is on your do-not-contact list, and portals."""
    listed, new = exclusions.read(), 0
    have = {r[0] for r in db.rows(conn, "SELECT domain FROM brands WHERE domain<>''")}
    names = {exclusions.spoken(r[0]).replace(" ", "") for r in db.rows(conn, "SELECT name FROM brands")}
    for lead in leads:
        name, home = " ".join(lead.name.split())[:120], own_site(lead.website)
        site = exclusions.domain(home)
        same = exclusions.spoken(name).replace(" ", "")
        if not site or not same or re.search(r"[<>\x00-\x1f]", name) or site in have or same in names:
            continue
        if exclusions.hit({"name": name, "website": home}, listed=listed):
            continue
        new += conn.execute(
            "INSERT OR IGNORE INTO leads(domain,name,website,city,kind,via,source,at) VALUES (?,?,?,?,?,?,?,?)",
            (site, name, home, _words(lead.city, 60), lead.kind[:60], lead.via[:80], lead.source[:500], clock.iso()),
        ).rowcount
    return new


def waiting(conn: sqlite3.Connection) -> int:
    return int(db.scalar(conn, "SELECT count(*) FROM leads WHERE state='waits'") or 0)


def next_lead(conn: sqlite3.Connection) -> sqlite3.Row | None:
    """The next one that nobody opened yet. The newest search comes first, because your answers may have changed since."""
    return db.one(conn, "SELECT * FROM leads WHERE state='waits' ORDER BY substr(at,1,16) DESC, rowid LIMIT 1")


def done(conn: sqlite3.Connection, site: str, state: str, why: str = "", brand_id: int | None = None) -> None:
    conn.execute("UPDATE leads SET state=?, why=?, brand_id=? WHERE domain=?", (state, why[:300], brand_id, site))


def of_brand(conn: sqlite3.Connection, brand_id: int) -> sqlite3.Row | None:
    """How the app found this company, or nothing when you brought it."""
    return db.one(conn, "SELECT * FROM leads WHERE brand_id=?", brand_id)


def left_out(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """The newest websites that the app opened and did not take, each with the reason."""
    return db.rows(conn, "SELECT * FROM leads WHERE state='left' ORDER BY at DESC, rowid DESC LIMIT 12")


def _fresh(conn: sqlite3.Connection, key: str) -> bool:
    at = db.scalar(conn, "SELECT at FROM searches WHERE key=?", key)
    return not at or clock.days_since(at) >= AGAIN_DAYS


def _asked(conn: sqlite3.Connection, key: str, found: int) -> None:
    conn.execute("INSERT OR REPLACE INTO searches VALUES (?,?,?)", (key, found, clock.iso()))


# One search ------------------------------------------------------------------------------------------------------------


def fill(conn: sqlite3.Connection, me: profile.Profile, want: int, tell: STEP = lambda label, who: None, *, http: Any = None,
         sleep: Callable[[float], None] = time.sleep) -> str:  # fmt: skip
    """Searches until `want` leads wait, or until a few questions were asked. It gives back one sentence, and Nothing when no search could work."""
    if waiting(conn) >= want:
        return ""
    if not ready(me):
        raise Nothing("The app does not know yet who you want as a client. Answer that in Ask Brain first.")
    tell("Making a plan for the search from your answers", "Scout")
    p = plan(conn, me, http)
    if not p.kinds and not p.tags:
        raise Nothing("The app cannot tell from your answer which kind of company to look for. In Ask Brain, name the kind, like small pottery shops or family hotels.")
    new, asked, problem, web_works = 0, 0, "", True
    for city in p.cities:
        for n, kind in enumerate(p.kinds or ("company",)):
            if asked >= SEARCHES or waiting(conn) >= want:
                break
            key = f"web|{kind}|{city[0]}".casefold()
            if web_works and _fresh(conn, key):
                tell(f"Searching the internet for {kind} in {city[0]}", "Scout")
                try:
                    found = keep(conn, on_web(me, kind, city[0], http))
                    _asked(conn, key, found)
                    new, asked = new + found, asked + 1
                    continue
                except lanes.LanesOff as off:
                    log.info("No AI service searches the web now: %s", "; ".join(off.tried) or off)
                    web_works = False
            key = f"map|{','.join(sorted(p.tags))}|{city[0]}".casefold()
            if n or not p.tags or not _fresh(conn, key):  # the map answers for all kinds at once
                continue
            tell(f"Searching the open map for {kind} in {city[0]}", "Scout")
            asked += 1
            try:
                found = keep(conn, on_map(kind, p.tags, city, tell, http=http, sleep=sleep))
                _asked(conn, key, found)
                new += found
            except Nothing as exc:
                problem = str(exc)
                log.info("The map gave nothing: %s", exc)
                break
        if asked >= SEARCHES or problem or waiting(conn) >= want:
            break
    if not new and not waiting(conn):
        if problem:
            raise Nothing(problem)
        raise Nothing("The search found no new company now. Name one more kind of client or one more place in Ask Brain, and press the button again.")
    said = f"The search found {new} new website{'' if new == 1 else 's'}." if new else ""
    return said + ("" if p.known_place else " You did not say where you work, so the app looked in big cities of many countries. You can change that in Ask Brain.")
