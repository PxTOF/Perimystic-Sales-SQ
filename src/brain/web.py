"""A careful reader of public web pages. It visits only the open internet, asks robots.txt first, goes slowly, and connects to
the exact address that it checked, so a website cannot send it into your home network."""

from __future__ import annotations

import ipaddress
import re
import socket
import sqlite3
import threading
import time
import zlib
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import quote, urlsplit

import httpx

from . import clock as day
from . import db
from .exclusions import SHARED_SITES

USER_AGENT = "PerimysticSalesSQ/1.0"
MAX_BYTES = 2_000_000
MAX_ROBOTS = 500_000
MAX_REDIRECTS = 4
MOST_SECONDS = 25.0  # for one page with its redirects. Polite waiting is not counted
LONGEST_ADDRESS = 2000  # letters. A longer one is made to keep a program busy
GAP_SECONDS = 1.0
LONGEST_GAP = 10.0  # a site that asks for a longer pause is left alone
LONGEST_REST = 30 * 86_400  # seconds that a site can ask the app to stay away
PAGES_A_DAY = 600  # in all, so a mistake can never open thousands
NEVER = SHARED_SITES | {"instagr.am", "ig.me", "fb.com", "fb.me", "m.me", "threads.com", "youtu.be", "lnkd.in", "t.co", "pin.it"}
_LOCAL = ("localhost", "local", "internal", "home.arpa", "lan", "intranet")
_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_V6 = ipaddress.ip_network("2000::/3")
_V6_TUNNELS = (ipaddress.ip_network("2002::/16"), ipaddress.ip_network("2001::/32"))  # they hide an IPv4 address inside

Resolver = Callable[[str], list[str]]


class WebError(ValueError):
    """Its words go on the page. `again` says that it may work a little later, because the website or your internet was down or slow. `until` is the
    time before which nobody should ask again, and `status` what the website answered."""

    def __init__(self, say: str, *, again: bool = False, until: str = "", status: int = 0) -> None:
        super().__init__(say)
        self.again, self.until, self.status = again, until, status


class Enough(WebError):
    """The app opened its pages for today. That says nothing about the website."""


@dataclass
class Page:
    url: str  # where it ended after redirects
    html: str


def under(host: str, site: str) -> bool:
    return host == site or host.endswith("." + site)


def is_public(address: str) -> bool:
    """True only for an address on the open internet. What cannot be read counts as private."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        if ip in _NAT64:  # phone hotspots write normal IPv4 websites like this
            ip = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        elif ip not in _V6 or any(ip in net for net in _V6_TUNNELS):
            return False
    return ip.is_global and not (ip.is_multicast or ip.is_reserved)


def system_resolver(host: str) -> list[str]:
    return list(dict.fromkeys(str(i[4][0]) for i in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)))


def _test_resolver(host: str) -> list[str]:
    """For httpx.MockTransport, which opens no connection: every name looks public."""
    try:
        return [str(ipaddress.ip_address(host))]
    except ValueError:
        return ["93.184.215.14"]


class PinnedTransport(httpx.BaseTransport):
    """Connects to the checked address, never to a second DNS answer. The Host line and TLS still use the name."""

    def __init__(self, inner: httpx.BaseTransport | None = None):
        # No kept connections: one could belong to another site on the same address.
        self._inner = inner or httpx.HTTPTransport(trust_env=False, limits=httpx.Limits(max_keepalive_connections=0))

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        addresses = request.extensions.get("checked")
        if not addresses:
            raise httpx.ConnectError("This address was not checked.", request=request)
        rest = {k: v for k, v in request.extensions.items() if k != "checked"}
        rest["sni_hostname"] = request.url.raw_host.decode("ascii").rstrip(".")
        problem: Exception | None = None
        for address in sorted(addresses, key=lambda a: ":" in a)[:2]:  # IPv4 first, one spare
            try:
                return self._inner.handle_request(httpx.Request(
                    request.method, request.url.copy_with(host=address), headers=request.headers, stream=request.stream, extensions=rest
                ))  # fmt: skip
            except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                problem = exc
        assert problem is not None
        raise problem

    def close(self) -> None:
        self._inner.close()


# ---------- robots.txt: the longest rule wins, * and $ work ----------


@dataclass
class Robots:
    rules: list[tuple[bool, str]] = field(default_factory=list)
    delay: float = 0.0

    def allowed(self, url: str) -> bool:
        parts = urlsplit(url)
        path = _path(parts.path or "/") + (f"?{_path(parts.query)}" if parts.query else "")
        best, verdict = -1, True
        for allow, rule in self.rules:
            if (len(rule) > best or len(rule) == best and allow) and _fits(rule, path):
                best, verdict = len(rule), allow
        return verdict


def _path(text: str) -> str:
    def fix(m: re.Match[str]) -> str:
        char = chr(int(m[1], 16))
        return char if re.fullmatch(r"[A-Za-z0-9._~-]", char) else m[0].upper()

    return re.sub(r"%([0-9a-fA-F]{2})", fix, quote(text, safe="%/?#[]@!$&'()*+,;=:~"))


def _fits(rule: str, path: str) -> bool:
    """No regular expression, so a nasty rule cannot make the Mac hang."""
    ends = rule.endswith("$")
    first, *more = (rule[:-1] if ends else rule).split("*")
    if not path.startswith(first):
        return False
    at = len(first)
    if not more:
        return not ends or at == len(path)
    for part in more[:-1]:
        found = path.find(part, at)
        if found < 0:
            return False
        at = found + len(part)
    if ends:
        return len(path) - len(more[-1]) >= at and path.endswith(more[-1])
    return path.find(more[-1], at) >= 0


def read_robots(text: str) -> Robots:
    """The rules for this reader by name, or else the rules for everybody."""
    me = USER_AGENT.split("/")[0].lower()
    groups: dict[str, Robots] = {}
    names: list[str] = []
    naming = False
    for line in text.lstrip("\ufeff").splitlines():
        key, colon, value = line.split("#", 1)[0].partition(":")
        key, value = key.strip().lower(), value.strip()
        if not colon:
            continue
        if key == "user-agent":
            names = names if naming else []
            naming = True
            name = value.split("/")[0].strip().lower()
            if name in (me, "*") and name not in names:  # a file with thousands of other names must not cost time
                names.append(name)
                groups.setdefault(name, Robots())
        elif key in ("allow", "disallow"):
            naming = False
            if value:  # an empty Disallow allows everything
                for name in names:
                    groups[name].rules.append((key == "allow", _path(value if value[0] in "/*" else f"/{value}")))
        elif key == "crawl-delay":
            naming = False
            if re.fullmatch(r"\d{1,6}(\.\d{1,6})?", value):
                for name in names:
                    groups[name].delay = max(groups[name].delay, float(value))
    return groups.get(me) or groups.get("*") or Robots()


# ---------- the reader ----------


@dataclass
class _Reply:
    status: int
    headers: httpx.Headers
    body: bytes
    cut: bool = False


_last: dict[str, float] = {}  # when each site was last asked, for the whole program
_turn = threading.Lock()


def _within(seconds: float, work: Callable[[], Any]) -> Any:
    """Gives up after some seconds, also when a website or the DNS answers one letter at a time."""
    box: dict[str, Any] = {}

    def run() -> None:
        try:
            box["done"] = work()
        except BaseException as exc:  # noqa: BLE001 - it is raised again below
            box["problem"] = exc

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(max(0.01, seconds))
    if "problem" in box:
        raise box["problem"]
    if "done" not in box:
        raise WebError("The website is too slow. Try again later.", again=True)
    return box["done"]


def _unpack(chunks: Iterator[bytes], encoding: str) -> Iterator[bytes]:
    """Opens gzip in small steps, so a tiny file cannot grow and fill the memory."""
    if encoding in ("", "identity"):
        yield from chunks
        return
    if encoding not in ("gzip", "x-gzip", "deflate"):
        raise WebError("The website answers in a form that cannot be read.")
    opener = zlib.decompressobj(47)
    for chunk in chunks:
        while chunk and not opener.eof:
            yield opener.decompress(chunk, 65_536)
            chunk = opener.unconsumed_tail
    yield opener.flush()


def _mock(http: Any) -> httpx.MockTransport | None:
    """Only a test transport may replace the pinned one. A normal client given by mistake never skips the address check."""
    inner = getattr(http, "_transport", http)
    return inner if isinstance(inner, httpx.MockTransport) else None


class Reader:
    """Reads a few pages of one website, one after the other. With `conn` it remembers which website wants a rest, and how many pages it opened today."""

    def __init__(self, http: Any = None, resolver: Resolver | None = None, *, sleep: Callable[[float], None] | None = None,
                 clock: Callable[[], float] = time.monotonic, conn: sqlite3.Connection | None = None):  # fmt: skip
        mock, self._conn = _mock(http), conn
        self._resolve = resolver or (_test_resolver if mock else system_resolver)
        self._sleep = sleep or ((lambda _: None) if mock else time.sleep)
        self._clock = clock
        self._robots: dict[str, Robots] = {}
        self._kind = "text/html"
        self._client = httpx.Client(
            transport=mock or PinnedTransport(), trust_env=False, follow_redirects=False, timeout=10.0,
            headers={"User-Agent": USER_AGENT, "Accept": "text/html", "Accept-Encoding": "gzip"},
        )  # fmt: skip

    def __enter__(self) -> Reader:
        return self

    def __exit__(self, *_: object) -> None:
        self._client.close()

    def get(self, url: str, *, kind: str = "text/html") -> Page:
        """One page. A WebError says in plain words why it could not be read. `kind` can also be application/json, for the public list of a shop."""
        self._left, self._kind = MOST_SECONDS, kind
        target = self._address(url)
        self._count()
        for _ in range(MAX_REDIRECTS + 1):
            self._check(target)
            robots = self._robots_for(target)
            if not robots.allowed(str(target)):
                raise WebError("The website asks programs not to read this page (robots.txt).")
            self._rested(target)
            reply = self._ask(target, MAX_BYTES, robots.delay)
            if step := self._next(reply, target):
                target = step
                continue
            if reply.status in (401, 403, 429, 503):
                until = "" if reply.status == 401 or reply.status == 403 and kind != "text/html" else self._rest(target, reply)
                raise WebError("The website does not let this program in now. Open it yourself and add facts by hand.", again=reply.status in (429, 503),
                               until=until, status=reply.status)  # fmt: skip
            if reply.status != 200:
                raise WebError(f"The website answered with error {reply.status}. Check the address.", again=reply.status >= 500, status=reply.status)
            if reply.headers.get("content-type", "").split(";")[0].strip().lower() != kind:
                raise WebError("This address is not a normal web page.")
            return Page(str(target), _decode(reply))
        raise WebError("The website sends us from page to page. Check the address.")

    def _count(self) -> None:
        """One more page of today."""
        if self._conn is None:
            return
        today, _, n = db.note(self._conn, "pages_opened").partition(" ")
        n = int(n) if today == day.today() and n.isdigit() else 0
        if n >= PAGES_A_DAY:
            raise Enough("The app opened enough pages for today. It goes on tomorrow.", again=True, until=_midnight())
        db.note(self._conn, "pages_opened", f"{day.today()} {n + 1}")

    def _rested(self, url: httpx.URL) -> None:
        """A website that asked for a rest is not asked before that time, also not after the app was closed."""
        found = db.one(self._conn, "SELECT until, status FROM site_rest WHERE domain=?", _site(url)) if self._conn is not None else None
        if found and day.before(day.iso(), found["until"]):
            raise WebError(f"The website asked the app to stay away until {found['until'][:10]}. Open it yourself, or wait.", again=found["status"] != 403,
                           until=found["until"], status=found["status"])  # fmt: skip

    def _rest(self, url: httpx.URL, reply: _Reply) -> str:
        """Until midnight, or longer when the website names a time. A 503 without a time is only a problem of the website, and the app tries it a bit later."""
        wait = _asked_to_wait(reply.headers.get("retry-after", ""))
        if self._conn is None or reply.status == 503 and not wait:
            return ""
        until = max(_midnight(), day.iso(day.epoch() + wait), key=datetime.fromisoformat)
        self._conn.execute("INSERT OR REPLACE INTO site_rest VALUES (?,?,?)", (_site(url), until, reply.status))
        return until

    @staticmethod
    def _address(url: str, base: httpx.URL | None = None) -> httpx.URL:
        try:
            out = base.join(url.strip()) if base else httpx.URL(url.strip())
            out.raw_host.decode("ascii")
            if len(str(out)) > LONGEST_ADDRESS:
                raise ValueError
            return out.copy_with(fragment=None)
        except (httpx.InvalidURL, ValueError, TypeError):
            raise WebError("This is not a right website address.") from None

    @staticmethod
    def _check(url: httpx.URL) -> None:
        host = url.raw_host.decode("ascii").lower().rstrip(".")
        if url.scheme not in ("http", "https") or url.port not in (None, 80, 443) or url.userinfo:
            raise WebError("Only normal http and https website addresses can be read.")
        if not re.fullmatch(r"[a-z0-9._-]+|[0-9a-f:.]+", host):
            raise WebError("This is not a right website address.")
        if any(under(host, n) for n in _LOCAL):
            raise WebError("This address is inside a private network. It is not read.")
        if any(under(host, n) for n in NEVER):
            raise WebError(f"Scout never opens {host}. Look there yourself and add facts by hand.")

    def _next(self, reply: _Reply, target: httpx.URL) -> httpx.URL | None:
        place = reply.headers.get("location")
        return self._address(place, target) if reply.status in (301, 302, 303, 307, 308) and place else None

    def _robots_for(self, url: httpx.URL) -> Robots:
        site = f"{url.scheme}://{url.netloc.decode('ascii').lower()}"
        if site not in self._robots:
            self._robots[site] = self._fetch_robots(url.copy_with(raw_path=b"/robots.txt"))
        if self._robots[site].delay > LONGEST_GAP:
            raise WebError("The website asks programs to go very slowly. Open it yourself and add facts by hand.")
        return self._robots[site]

    def _fetch_robots(self, target: httpx.URL) -> Robots:
        for _ in range(MAX_REDIRECTS + 1):
            self._check(target)
            self._rested(target)
            reply = self._ask(target, MAX_ROBOTS)
            if step := self._next(reply, target):
                target = step
                continue
            if reply.status >= 500 or reply.status == 429:
                until = self._rest(target, reply) if reply.status in (429, 503) else ""
                raise WebError("The website has a problem now. Try again later.", again=True, until=until, status=reply.status)
            return read_robots(reply.body.decode("utf-8", "replace")) if reply.status == 200 else Robots()
        raise WebError("The website sends us from page to page. Check the address.")

    def _ask(self, url: httpx.URL, most: int, delay: float = 0.0) -> _Reply:
        """The only place that goes online. Every request, also for robots.txt and after a redirect, comes through here."""
        host = url.raw_host.decode("ascii").lower().rstrip(".")
        self._wait(host.removeprefix("www."), max(GAP_SECONDS, delay))
        started = self._clock()
        try:
            return _within(self._left, lambda: self._exchange(url, host, most, started + self._left))
        except (httpx.HTTPError, httpx.StreamError, httpx.InvalidURL, zlib.error, OSError, UnicodeError):
            raise WebError("The website does not answer. Check the address and your internet.", again=True) from None
        finally:
            self._left -= self._clock() - started
            with _turn:
                _last[host.removeprefix("www.")] = self._clock()

    def _wait(self, site: str, gap: float) -> None:
        with _turn:
            now = self._clock()
            start = max(now, _last.get(site, now - gap) + gap)
            _last[site] = start  # the next one in line waits behind this one
        if start > now:
            self._sleep(start - now)

    def _exchange(self, url: httpx.URL, host: str, most: int, deadline: float) -> _Reply:
        found = self._resolve(host)
        if not found:  # a Mac without internet gets the same empty answer
            raise WebError("This website was not found. Check the address.", again=True)
        if not all(is_public(a) for a in found):  # one private answer is enough
            raise WebError("This address is inside a private network. It is not read.")
        self._client.cookies.clear()  # before the request is made, or a cookie of the last page would go along
        request = self._client.build_request("GET", url, headers={"Accept": self._kind}, extensions={"checked": found, "timeout": httpx.Timeout(10.0).as_dict()})
        response = self._client.send(request, stream=True)
        try:
            if response.status_code != 200:
                return _Reply(response.status_code, response.headers, b"")
            if response.is_stream_consumed:  # a test answer that is already in memory
                return _Reply(200, response.headers, response.content[:most], len(response.content) > most)
            body = bytearray()
            for part in _unpack(response.iter_raw(), response.headers.get("content-encoding", "").strip().lower()):
                body += part
                if len(body) > most:
                    return _Reply(200, response.headers, bytes(body[:most]), True)
                if self._clock() > deadline:
                    raise WebError("The website is too slow. Try again later.", again=True)
            return _Reply(200, response.headers, bytes(body))
        finally:
            response.close()


def _site(url: httpx.URL) -> str:
    return url.raw_host.decode("ascii").lower().rstrip(".").removeprefix("www.")


def _midnight() -> str:
    return (day.now() + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0).isoformat(timespec="seconds")


def _asked_to_wait(value: str) -> int:
    """Retry-After as seconds. It holds a number or a date."""
    if re.fullmatch(r"\d{1,9}", value := value.strip()):
        return min(int(value), LONGEST_REST)
    try:
        return max(0, min(int(parsedate_to_datetime(value).timestamp()) - day.epoch(), LONGEST_REST))
    except (ValueError, TypeError, OverflowError, OSError):
        return 0


def _decode(reply: _Reply) -> str:
    said = re.search(r"charset=[\"']?([\w-]+)", reply.headers.get("content-type", ""), re.I)
    inside = re.search(rb"<meta[^>]{0,200}charset=[\"']?([\w-]+)", reply.body[:4096], re.I)
    name = (said[1] if said else inside[1].decode("ascii", "replace") if inside else "utf-8").lower()
    if not re.fullmatch(r"utf-?8|us-ascii|iso-8859-\d+|latin-?1|windows-125\d|shift_jis|euc-jp|euc-kr|gb2312|gbk|gb18030|big5|koi8-r", name):
        name = "utf-8"
    try:
        text = reply.body.decode(name, "replace")
    except LookupError:
        text = reply.body.decode("utf-8", "replace")
    # Only the first 2 MB are read. A half word or half number at the cut is thrown away.
    return text[: text.rfind("<")] if reply.cut else text
