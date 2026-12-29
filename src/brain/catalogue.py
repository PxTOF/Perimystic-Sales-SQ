"""What a shop sells and what it calls its best. It reads the public product list of a Shopify or WooCommerce shop, and the products under a heading like
"Bestsellers". Names, pages and days only. A price is never kept."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from html import unescape
from typing import Any
from urllib.parse import urljoin, urlsplit

from . import signals, web

EACH, PAGES = 100, 2
MOST_LABELLED = 12  # a shop that calls more than this its bestsellers says nothing with it
SHOPIFY = re.compile(r"cdn\.shopify\.com|\bShopify\.(?:theme|shop)\b")
WOO = re.compile(r"woocommerce", re.I)
BEST = re.compile(r"\b(?:best[- ]?sell(?:ers?|ing)|most[- ]loved|customer favou?rites?|most popular)\b", re.I)
_PRODUCT = re.compile(r"/(?:products?|shop|p|item)/[^/?#]+")
_NO_THING = re.compile(r"\b(?:gift ?cards?|vouchers?|test product|sample product|shipping|deposit|route|insurance)\b", re.I)
_SOLD = re.compile(r"\b(?:sold[- ]?out|out of stock|unavailable)\b", re.I)
_REST = re.compile(r"\s*(?:\b(?:regular|sale|unit) price\b|\bfrom\b(?= ?\W?\d)|[$\u20ac\u00a3\u20b9]|\b(?:rs|usd|eur|gbp|inr)\b\.? ?\d|\d+[.,]\d\d\b|\d+ reviews?\b).*", re.I)


@dataclass(frozen=True)
class Product:
    name: str
    url: str
    day: str = ""  # when the shop put it online
    there: bool = True  # can it be bought now?


def _name(value: Any) -> str:
    text = " ".join(re.sub(r"<[^<>]*>", " ", unescape(value)).split()) if isinstance(value, str) else ""
    text = _REST.sub("", text[:300]).strip(" -|,:")  # a giant name would keep the app busy for a long time
    return text if 2 < len(text) <= 80 and not _NO_THING.search(text) and not re.search(r"[<>@{}\"]|://", text) else ""


def _shopify(said: Any, site: str) -> list[Product] | None:
    if not isinstance(said, dict) or not isinstance(said.get("products"), list):
        return None
    out = []
    for p in said["products"][:EACH]:
        if isinstance(p, dict) and (name := _name(p.get("title"))) and isinstance(p.get("handle"), str) and re.fullmatch(r"[\w%.-]{1,200}", p["handle"]):
            kinds = [v for v in p.get("variants") or [] if isinstance(v, dict)] if isinstance(p.get("variants"), list) else []
            there = not kinds or any(v.get("available") is not False for v in kinds)
            out.append(Product(name, urljoin(site, f"/products/{p['handle']}"), signals.day_in(str(p.get("published_at") or "")[:10]), there))
    return out


def _woo(said: Any, site: str) -> list[Product] | None:
    if not isinstance(said, list):
        return None
    out, host = [], urlsplit(site).hostname
    for p in said[:EACH]:
        if isinstance(p, dict) and (name := _name(p.get("name"))) and isinstance(p.get("permalink"), str) and urlsplit(p["permalink"]).hostname == host:
            out.append(Product(name, p["permalink"], "", p.get("is_in_stock") is not False))
    return out


def read(reader: web.Reader, home: str, html: str) -> tuple[str, list[Product]]:
    """(the address of the list, its products). Both are empty when this is no such shop, when it does not want it, or when the answer has another shape."""
    if SHOPIFY.search(html):
        path, take = "/products.json?limit={n}&page={page}", _shopify
    elif WOO.search(html):
        path, take = "/wp-json/wc/store/v1/products?per_page={n}&page={page}", _woo
    else:
        return "", []
    at, out = "", []
    for page in range(1, PAGES + 1):
        try:
            got = reader.get(urljoin(home, path.format(n=EACH, page=page)), kind="application/json")
            made = take(json.loads(got.html), home)
        except web.Enough:
            raise
        except (web.WebError, ValueError, RecursionError):
            break
        if made is None or urlsplit(got.url).hostname != urlsplit(home).hostname:
            break
        at, out = at or got.url, out + made
        if len(made) < EACH:
            break
    return at, out


def new(products: list[Product]) -> list[tuple[str, str, str, str, str]]:
    """(kind, text, page, words, day) for at most two products of the last weeks. When most of the shop is that young, it only moved, and nothing is new."""
    young = [p for p in products if p.day and 0 <= signals.age(p.day) <= signals.NEW_DAYS]
    if not young or len(young) > max(3, len(products) * 0.4):
        return []
    fresh = sorted((p for p in young if p.there), key=lambda p: p.day, reverse=True)[:2]
    return [("launch", f"New in the shop: {p.name}.", p.url, p.name, p.day) for p in fresh]


def best(sheets: Iterable[Any], products: list[Product]) -> list[tuple[str, str, str, str, str]]:
    """The same for what the website itself calls a bestseller, at most three. A block with too many products, and a product that is sold out, do not count."""
    gone, out = {p.name.casefold() for p in products if not p.there}, {}
    for s in sheets:
        for names in _blocks(s):
            if 0 < len(names) <= MOST_LABELLED:
                for name in names:
                    if name.casefold() not in gone:
                        out.setdefault(name.casefold(), ("bestseller", f"{name} is a bestseller on the website.", s.url, name, ""))
    return list(out.values())[:3]


def _blocks(sheet: Any) -> list[list[str]]:
    """The names of the products below each heading that says bestseller, up to the next heading of the same size. On a page of that name all products count."""
    blocks: list[dict[str, str]] = [{}] if sheet.kind == "bestsellers" else []
    level = 0 if sheet.kind == "bestsellers" else 9  # 9: we are in no such block
    for tag, href, words in sheet.flow:
        size = int(tag[1]) if tag[0] == "h" else 0
        if size and size <= level and level != 9:
            level = 9
        if size and level == 9 and BEST.search(words) and len(words) <= 60:
            level = size
            blocks.append({})
        elif tag == "a" and level != 9 and _PRODUCT.search(urlsplit(href).path):
            if _SOLD.search(words):
                blocks[-1][href.split("?")[0]] = ""
            elif name := _name(words):
                blocks[-1].setdefault(href.split("?")[0], name)
    return [[n for n in dict.fromkeys(b.values()) if n] for b in blocks]


def rating(sheet: Any, brand: str) -> tuple[str, str, str, str, str] | None:
    """The stars that the website shows to machines, with the number of reviews. It never opens an email."""
    for thing in sheet.data:
        stars = thing.get("aggregateRating")
        if not isinstance(stars, Mapping):
            continue
        value, most = str(stars.get("ratingValue") or "").strip(), str(stars.get("bestRating") or "5").strip()
        n = str(stars.get("reviewCount") or stars.get("ratingCount") or "").strip().replace(",", "")
        if re.fullmatch(r"\d(?:\.\d{1,2})?", value) and re.fullmatch(r"5(?:\.0+)?", most) and 0 < float(value) <= 5 and re.fullmatch(r"\d{1,7}", n) and int(n) > 0:
            about = _name(thing.get("name"))
            what = f"{about} has" if about and about.casefold() != brand.casefold() else "The website shows"
            return "rating", f"{what} {value} of 5 stars from {int(n)} review{'' if n == '1' else 's'}.", sheet.url, f"{value} {n}", ""
    return None
