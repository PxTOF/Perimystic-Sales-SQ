"""Which AI does which work. If one is full, slow or wrong, the next one takes over: first your next key of the same service, then the
next service. When you picked Claude, Claude Code on this Mac is asked first, and the free keys only when you ticked that.

The list of free models is locked in lanes.json. A task that is not on that list counts as personal, and personal words are never sent.

What is remembered (lanes.db): which lane rests, how often it was used today and the last test. Never a key, a question or an
answer."""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import time
import unicodedata
from collections.abc import Iterable, Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import timedelta
from email.utils import parsedate_to_datetime
from functools import lru_cache, wraps
from pathlib import Path
from typing import Any

import httpx

from . import choice, claude, clock, keys, paths

log = logging.getLogger("brain.lanes")
logging.getLogger("httpx").setLevel(logging.WARNING)  # it logs each address, and one of them holds an account ID

FILE = paths.ROOT / "lanes.json"
TOTAL_SECONDS = 150.0  # for all lanes together
WAIT = {"smart": 45.0, "fast": 25.0, "web": 75.0}  # the most for one lane. Slow ones leave a share of the time for those after them
WEB = "web"  # the web search of a service. Only a free key can do it, and it says nothing about how well the service writes
CLAUDE = "claude"  # its name next to the free services
CLAUDE_WAIT = {"smart": 100.0, "fast": 60.0}  # it starts a program first
NEW = {"rest_until": 0, "why": "", "misses": 0, "day": "", "used": 0}
MOST_BYTES = 4_000_000
MOST_BRACES = 200  # in the words around an answer
REFUSED_REST, GONE_REST, LONGEST_REST = 3600, 6 * 3600, 3600
BUSY = "model is busy now"  # everybody shares the free model. The key was accepted
KEY_IS_GOOD = "The key is good, but the free model is busy now. Try again later."
PASSES = tuple(claude.WHY[why] for why in ("limit", "busy", "slow", "waits"))  # Claude is connected. This gets good again by itself
# These do not get good by themselves. So they count like a failed test, and the pages say it until an answer comes again.
STAYS = ("key refused", "model not found", "no free use left", *(claude.WHY[why] for why in ("signed out", "credit", "old", "model")))
OWN_LIMIT = "our own limit for today is used"
_by_itself: ContextVar[dict[str, Any] | None] = ContextVar("by_itself", default=None)
TEST_TRIES, TEST_WAIT = 3, 8.0  # a busy free model is often back within seconds
SCHEMA = """
CREATE TABLE IF NOT EXISTS lane (name TEXT PRIMARY KEY, rest_until INTEGER NOT NULL DEFAULT 0, why TEXT NOT NULL DEFAULT '',
  misses INTEGER NOT NULL DEFAULT 0, day TEXT NOT NULL DEFAULT '', used INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS test (provider TEXT PRIMARY KEY, ok INTEGER NOT NULL, say TEXT NOT NULL, at TEXT NOT NULL);
"""


class LanesOff(Exception):
    """No lane gave an answer. `tried` names lanes and short reasons, never a key or a text."""

    def __init__(self, say: str, tried: list[str] | None = None) -> None:
        super().__init__(say)
        self.tried = tried or []

    @property
    def rests(self) -> bool:
        """Is there an AI that is only full or busy now? Then work that nobody waits for can wait for it."""
        never = ("no key", "no account ID", "not for client data", *STAYS)
        return any(not one.endswith(never) for one in self.tried)


class Miss(Exception):
    """One lane did not answer. `rest` is how long to leave it alone: 0 when only this one question did not fit. `whole` rests all work of
    this key. `mine` says that only this key is full or refused, so another key of the same service may still work."""

    def __init__(self, why: str, rest: float = 0, *, whole: bool = False, mine: bool = False) -> None:
        super().__init__(why)
        self.why, self.rest, self.whole, self.mine = why, rest, whole, mine


@lru_cache(maxsize=1)
def plan() -> dict[str, Any]:
    found = json.loads(FILE.read_text(encoding="utf-8"))
    for name, p in found["providers"].items():
        local = p.get("gateway") is True and re.match(r"http://127\.0\.0\.1:\d+/", p["base"])  # a gateway is another app on this Mac, never one in a network
        if not local and (p.get("gateway") or not p["base"].startswith("https://")):
            raise ValueError(f"{name}: a free service needs https, and a gateway must run on this Mac")
        for m in p["models"].values():
            every = [m["model"], *m.get("extra", {}).get("models", [])]  # OpenRouter takes the next one when the first is busy
            if p.get("only_free") and not all(x.endswith(":free") for x in every):
                raise ValueError(f"{name}: only models that end in :free are allowed")
    return found


@contextmanager
def by_itself(questions: int = 100, *, claude: bool = False) -> Iterator[dict[str, Any]]:
    """Work that nobody pressed a button for: the daily round. It asks at most so many questions, so your free limits last for your own work, and
    it asks Claude only when you allowed that. What is inside counts only for this one piece of work. `left` says how many questions remain.
    Inside the daily round a part of it can say this again. Then the count and your word about Claude stay as they are."""
    if (outer := _by_itself.get()) is not None:
        yield outer
        return
    work = {"left": questions, "claude": claude}
    before = _by_itself.set(work)
    try:
        yield work
    finally:
        _by_itself.reset(before)


def order(job: str, pick: choice.Choice | None = None) -> list[str]:
    """Who is asked, one after the other. The service that you put first comes first, and then the others in our order."""
    pick = pick or choice.load()
    free = sorted(plan()["routes"][job], key=lambda name: name != pick.first.get(job)) if pick.uses_keys else []
    alone = _by_itself.get()
    return [CLAUDE, *free] if pick.way == "claude" and job != WEB and (alone is None or alone["claude"]) else free


def _spot(name: str, n: int) -> str:
    """The name of one key in lanes.db. The first key keeps the name from before there could be more."""
    return name if n < 2 else f"{name}#{n}"


# What is remembered ----------------------------------------------------------------------------------------------------


@contextmanager
def _state() -> Iterator[sqlite3.Connection]:
    file = paths.home() / "lanes.db"
    file.parent.mkdir(parents=True, exist_ok=True)
    try:
        conn = _open(file)
    except sqlite3.OperationalError:
        raise  # busy or no room on the disk: the file itself is good
    except sqlite3.DatabaseError:
        log.exception("lanes.db is damaged. It is put aside and a new one starts, it only holds counters")
        file.replace(file.with_name("lanes.db.damaged"))
        conn = _open(file)
    try:
        yield conn
    finally:
        conn.close()


def _open(file: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(file, timeout=10, isolation_level=None)
    try:
        conn.row_factory = sqlite3.Row
        conn.executescript(SCHEMA)
        file.chmod(0o600)
    except BaseException:
        conn.close()
        raise
    return conn


def _never_stops(work: Any) -> Any:
    """Counting must never stop the work itself."""

    @wraps(work)
    def run(*args: Any) -> Any:
        try:
            return work(*args)
        except (sqlite3.Error, OSError):
            log.exception("lanes.db cannot be used now")
            return dict(NEW)

    return run


@_never_stops
def _lane(name: str) -> dict[str, Any]:
    with _state() as conn:
        row = conn.execute("SELECT * FROM lane WHERE name=?", (name,)).fetchone()
    found = dict(row) if row else dict(NEW)
    return found if found["day"] == clock.today() else found | {"used": 0}


@_never_stops
def _count(name: str) -> None:
    with _state() as conn:
        conn.execute(
            "INSERT INTO lane(name, day, used) VALUES (?,?,1) ON CONFLICT(name) DO UPDATE SET"
            " used=CASE WHEN day=excluded.day THEN used+1 ELSE 1 END, day=excluded.day", (name, clock.today()),
        )  # fmt: skip


@_never_stops
def _rest(name: str, seconds: float, why: str) -> None:
    """A short problem never ends a longer rest. A key that is full until tomorrow is still full when its service was away for a minute."""
    with _state() as conn:
        conn.execute(
            "INSERT INTO lane(name, rest_until, why, misses) VALUES (?,?,?,1) ON CONFLICT(name) DO UPDATE SET misses=misses+1,"
            " why=CASE WHEN excluded.rest_until<rest_until THEN why ELSE excluded.why END, rest_until=max(rest_until, excluded.rest_until)",
            (name, int(clock.epoch() + seconds), why),
        )


@_never_stops
def _well(name: str, model: str = "") -> None:
    """It works now. So an older test that says that this model does not work is not true any more."""
    with _state() as conn:
        conn.execute("UPDATE lane SET rest_until=0, why='', misses=0 WHERE name=?", (name,))
        if model:
            conn.execute("DELETE FROM test WHERE provider=? AND ok=0 AND instr(say, ?)", (name.rpartition(":")[0], f"{model}: "))


def label(model: str) -> str:
    """The name of the service that wrote an answer, for the pages."""
    name = model.partition("/")[0]
    return "Claude" if name == CLAUDE else plan()["providers"].get(name, {}).get("label", name)


def forget(provider: str, n: int = 1) -> None:
    """A new key starts fresh: no rest and no old test result."""
    with _state() as conn:
        conn.execute("DELETE FROM test WHERE provider=?", (_spot(provider, n),))
        for job in WAIT:
            conn.execute("UPDATE lane SET rest_until=0, why='', misses=0 WHERE name=?", (f"{_spot(provider, n)}:{job}",))


# One lane --------------------------------------------------------------------------------------------------------------


def _asked_wait(resp: httpx.Response) -> float | None:
    said = resp.headers.get("retry-after", "")
    try:
        return max(1.0, float(said))
    except ValueError:
        try:
            return max(1.0, parsedate_to_datetime(said).timestamp() - time.time())
        except (TypeError, ValueError):
            return None


def _codes(resp: httpx.Response) -> set[str]:
    """Only the error codes are read. The words of a provider could repeat a key or a question."""
    try:
        body = resp.json()
        body = body[0] if isinstance(body, list) and body else body
        errors = [body.get("error"), *(body.get("errors") or [])]
        errors += [e["metadata"] for e in errors if isinstance(e, dict) and isinstance(e.get("metadata"), dict)]
        return {str(e[k]) for e in errors if isinstance(e, dict) for k in ("code", "status", "limit_source") if e.get(k) is not None}
    except (ValueError, AttributeError, TypeError, RecursionError):
        return set()


def _miss(resp: httpx.Response, misses: int) -> Miss:
    code, inner = resp.status_code, _codes(resp)
    grow = min(60.0 * 2 ** min(misses, 6), LONGEST_REST)
    if code == 429 and "1113" in inner or code == 402:
        return Miss("no free use left", REFUSED_REST, mine=True)
    if code == 429 and "3036" in inner:
        return Miss("free limit for today is used", LONGEST_REST, mine=True)
    if code == 429 and inner & {"1302", "1305", "upstream_provider_shared_pool"}:  # Z.ai: too quick, overloaded. OpenRouter: its host is full
        return Miss(BUSY, min(_asked_wait(resp) or grow, 86_400))
    if code == 429:
        return Miss("free limit reached", min(_asked_wait(resp) or grow, 86_400), mine=True)
    if code in (401, 403) or (code == 400 and b"API key not valid" in resp.content):
        return Miss("key refused", REFUSED_REST, whole=code != 403, mine=True)
    if code in (404, 410):
        return Miss("model not found", GONE_REST, mine=True)  # some accounts may use a model that others may not
    if code in (400, 413, 422):
        return Miss("question not accepted")
    return Miss(f"service problem {code}", min(_asked_wait(resp) or grow, 86_400))


def _body(p: dict[str, Any], m: dict[str, Any], asked: dict[str, Any]) -> dict[str, Any]:
    """Only known fields are passed on, so no caller can choose another model or switch on something that costs money."""
    room = max(int(asked.get("max_tokens") or 1000), m.get("min_tokens", 0))
    body = {"model": m["model"], "messages": asked["messages"], "stream": False, p.get("tokens_field", "max_tokens"): room}
    if p.get("temperature", True) and asked.get("temperature") is not None:
        body["temperature"] = asked["temperature"]
    body |= m.get("extra", {})
    if p.get("only_free"):
        body["provider"] = {"max_price": {"prompt": 0, "completion": 0}}
    return body


def _ask(
    name: str, job: str, asked: dict[str, Any], seconds: float, http: httpx.BaseTransport | None, misses: int = 0, n: int = 1
) -> dict[str, Any]:  # fmt: skip
    """One question to one free service, with your key number n."""
    p = plan()["providers"][name]
    m, key, base = p["models"][job], keys.get(p, n), p["base"]
    if not key:
        raise Miss("no key", mine=True)
    if p.get("id_service"):
        account = keys.account_id(p, n)
        if not account:
            raise Miss("no account ID", mine=True)
        base = base.replace("{account_id}", account)
    # A broken half of an emoji cannot be sent, so it becomes a question mark.
    text = json.dumps(_body(p, m, asked), ensure_ascii=False).encode("utf-8", "replace")
    head = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    until = time.monotonic() + seconds
    try:
        # No proxy from the environment and no redirects: the key and the words go to this one address only.
        limit = httpx.Timeout(seconds, connect=min(8.0, seconds))
        with (
            httpx.Client(transport=http, timeout=limit, trust_env=False, follow_redirects=False) as web,
            web.stream("POST", f"{base}/chat/completions", content=text, headers=head) as got,
        ):
            parts, size = [], 0
            for part in got.iter_bytes():  # the time limit of httpx starts again with every piece, so the whole is timed here
                parts.append(part)
                size += len(part)
                if time.monotonic() > until:
                    raise httpx.ReadTimeout("")
                if size > MOST_BYTES:
                    raise Miss("answer too long")
            headers = {k: v for k, v in got.headers.items() if k == "retry-after"}
            resp = httpx.Response(got.status_code, headers=headers, content=b"".join(parts))
    except httpx.TimeoutException:
        raise Miss("too slow", min(60.0 * 2 ** min(misses, 6), LONGEST_REST)) from None
    except httpx.HTTPError:  # its words can hold the address, so they are dropped
        raise Miss("not running" if p.get("gateway") else "no connection", 60) from None
    if resp.status_code != 200:
        raise _miss(resp, misses)
    try:
        body = resp.json()
        choice = body["choices"][0]
        text = choice["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError, RecursionError):
        raise Miss("answer not readable", 60) from None
    if choice.get("finish_reason") == "error":
        raise Miss("answer broke off", 60)
    if isinstance(text, list):
        text = "".join(str(x.get("text") or "") for x in text if isinstance(x, dict))
    if not isinstance(text, str) or not text.strip():
        raise Miss("empty answer")
    said = body.get("model")  # only a name from our own list is believed
    used = f"{name}/{said if said in m.get('extra', {}).get('models', []) else m['model']}"
    return {
        "model": used,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": choice.get("finish_reason")}],
    }


def _ask_claude(job: str, asked: dict[str, Any], seconds: float, misses: int = 0) -> dict[str, Any]:
    """One question to your own Claude Code. It gives the same shape of answer as a free service."""
    says = lambda role: "\n\n".join(str(m["content"]) for m in asked["messages"] if m["role"] == role)
    try:
        text, model = claude.ask(says("system") or "You do one small text task.", says("user"), choice.load().models[job], seconds)
    except claude.Off as off:
        grow = min(60.0 * 2 ** min(misses, 6), LONGEST_REST)
        why = f"{off}, it opens again at {off.back}" if off.back else str(off)
        # A missing program or sign-in is looked at again soon, because you may be repairing it right now.
        rest = {"missing": 5, "signed out": 15, "waits": 0, "limit": max(grow, 600), "credit": max(grow, 600), "old": 60, "model": GONE_REST}.get(off.why, grow)
        raise Miss(why, rest, whole=off.why in ("signed out", "limit", "credit", "old")) from None
    return {"model": f"{CLAUDE}/{model}", "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}]}


# All lanes -------------------------------------------------------------------------------------------------------------


def _spots(name: str) -> list[int]:
    return [1] if name == CLAUDE else keys.slots(plan()["providers"][name])


def _used_up(name: str, spots: list[int], n: int, job: str) -> bool:
    """Our own limit for today. It counts for the whole account, because more keys do not make the free plan of an account bigger."""
    p = plan()["providers"][name]
    if not (most := p["models"][job].get("daily")):
        return False
    account = keys.account_id(p, n)
    return sum(_lane(f"{_spot(name, k)}:{job}")["used"] for k in spots if keys.account_id(p, k) == account) >= most


def send(job: str, data: str, asked: dict[str, Any], *, http: httpx.BaseTransport | None = None) -> dict[str, Any]:
    """The first good answer, in the shape of an OpenAI reply. `job` is smart or fast, `data` is public, client or personal."""
    if data not in ("public", "client"):
        raise LanesOff("Personal data stays on this Mac. Nothing was sent.")
    if (alone := _by_itself.get()) is not None:
        if alone["left"] <= 0:
            raise LanesOff("The daily round asked enough for today.")
        alone["left"] -= 1
    until, tried = time.monotonic() + TOTAL_SECONDS, []
    avoid = str(asked.get("avoid") or "").split("/")[0]  # the lane whose last answer was no good goes to the end
    names = sorted(order(job), key=lambda name: name == avoid)
    if alone is not None and not alone["claude"] and choice.load().way == CLAUDE:
        tried.append(f"{CLAUDE}: waits for a press")
    if not names:
        raise LanesOff("No AI is connected for this work.", tried)
    for place, name in enumerate(names):
        p, after = {} if name == CLAUDE else plan()["providers"][name], len(names) - place - 1
        if p and data == "client" and p.get("client") is not True:
            tried.append(f"{name}: not for client data")
            continue
        spots = _spots(name)
        if not spots:
            tried.append(f"{name}: no key")
        for n in spots:
            lane = f"{_spot(name, n)}:{job}"
            state, left = _lane(lane), until - time.monotonic()
            if state["rest_until"] > clock.epoch():
                tried.append(f"{_spot(name, n)}: rests, {state['why']}")
                continue
            if p and _used_up(name, spots, n, job):
                tried.append(f"{_spot(name, n)}: {OWN_LIMIT}")
                continue
            # Each service after this one keeps at least five seconds, also when this one has many keys.
            seconds = min(WAIT[job], 2 * left / (after + 1), left - 5 * after) if p else min(CLAUDE_WAIT[job], left - 5 * after)
            if seconds < (3 if p else 10):  # Claude starts a program first
                tried.append(f"{_spot(name, n)}: no time left")
                break
            _count(lane)
            try:
                answer = _ask(name, job, asked, seconds, http, state["misses"], n) if p else _ask_claude(job, asked, seconds, state["misses"])
            except Miss as miss:
                tried.append(f"{_spot(name, n)}: {miss.why}")
                # When the service itself has a problem, its other keys rest too, because they would run into the same one.
                for spot in [n] if miss.mine else spots:
                    for each in WAIT if miss.whole else (job,):
                        if miss.rest:
                            _rest(f"{_spot(name, spot)}:{each}", miss.rest, miss.why)
                if miss.why in STAYS:
                    refused(_spot(name, n), miss.why, "" if miss.whole else job)
                if miss.mine:
                    continue
                break
            _well(lane, p["models"][job]["model"] if p else choice.load().models[job])
            if tried:
                log.info("%s work went to %s. Before it: %s", job, _spot(name, n), "; ".join(tried))
            return answer
    log.warning("No AI answered for %s work: %s", job, "; ".join(tried))
    raise LanesOff("No AI model is ready now.", tried)


_ONE_WORD = {"messages": [{"role": "user", "content": "Reply with the one word OK."}], "max_tokens": 200, "temperature": 0}


def _remember(spot: str, ok: bool, say: str) -> None:
    with _state() as conn:
        conn.execute("INSERT OR REPLACE INTO test VALUES (?,?,?,?)", (spot, int(ok), say, clock.iso()))


@_never_stops
def refused(spot: str, why: str, job: str = "") -> None:
    """Notes a no that stays, in the words of a failed test. It is about the model for this job, or about all models of this key."""
    name = spot.partition("#")[0]
    models = choice.load().models if name == CLAUDE else {j: m["model"] for j, m in plan()["providers"][name]["models"].items()}
    _remember(spot, False, " ".join(f"{m}: {why}." for m in dict.fromkeys([models[job]] if job else models.values())))


def test(name: str, n: int = 1, *, http: httpx.BaseTransport | None = None) -> dict[str, Any]:
    """One tiny real question to each locked model of this provider. A busy model is asked again, up to three times."""
    p, spot = plan()["providers"][name], _spot(name, n)
    bad, done, busy = [], {}, True
    for job, m in p["models"].items():
        if m["model"] in done:
            if done[m["model"]]:
                _well(f"{spot}:{job}")
            continue
        for turn in range(1, TEST_TRIES + 1):
            _count(f"{spot}:{job}")
            miss = None
            try:
                _ask(name, job, _ONE_WORD, 40.0, http, 0, n)
            except Miss as again:
                miss = again
            if miss is None or miss.why != BUSY or turn == TEST_TRIES:
                break
            time.sleep(TEST_WAIT)
        if miss:
            busy = busy and miss.why == BUSY
            bad.append(f"{m['model']}: {miss.why}.")
            done[m["model"]] = False
        else:
            done[m["model"]] = True
            _well(f"{spot}:{job}")
    ok, say = not bad, " ".join(bad) or "It works."
    if bad and busy:
        say = f"{KEY_IS_GOOD} {say}"
    _remember(spot, ok, say)
    return {"ok": ok, "say": say, "busy": bool(bad and busy)}


def test_claude() -> dict[str, Any]:
    """One tiny real question to each Claude model that you picked. {"ok", "say", "models"}."""
    bad, models, picked = [], [], choice.load().models
    for model in dict.fromkeys(picked.values()):
        jobs = [job for job in choice.JOBS if picked[job] == model]
        _count(f"{CLAUDE}:{jobs[0]}")
        try:
            models.append(_ask_claude(jobs[0], _ONE_WORD, 60.0)["model"].partition("/")[2])
        except Miss as miss:
            bad.append(f"{model}: {miss.why}.")
            continue
        for job in jobs:
            _well(f"{CLAUDE}:{job}")
    say = " ".join(bad) or f"It works, with {' and '.join(models)}."
    _remember(CLAUDE, not bad, say)
    return {"ok": not bad, "say": say, "models": models}


def _until(at: int) -> str:
    """Like 14:30, or the day too when it is not today."""
    there = clock.iso(at)
    return there[11:16] if there[:10] == clock.today() else there[:16].replace("T", " ")


def _midnight() -> int:
    return int((clock.now() + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0).timestamp())


def _row(spot: str, smart: str, jobs: Iterable[str], tested: dict[str, Any] | None) -> dict[str, Any]:
    """What is known about one key, or about Claude."""
    lanes = {job: _lane(f"{spot}:{job}") for job in jobs}
    resting = [x for x in lanes.values() if x["rest_until"] > clock.epoch()]
    return {
        "test": tested, "used": sum(x["used"] for x in lanes.values()), "rests": resting[0]["why"] if resting else "",
        "until": _until(resting[0]["rest_until"]) if resting else "",
        # Can it write now? One bad small model does not switch off a good big one.
        "writes": lanes["smart"]["rest_until"] <= clock.epoch() and not (tested and not tested["ok"] and not tested["busy"] and f"{smart}: " in tested["say"]),
    }  # fmt: skip


def _busy(test: sqlite3.Row) -> bool:
    """A failed test that says nothing against your key or your Claude, because the reason passes by itself."""
    if test["provider"] != CLAUDE:
        return test["say"].startswith(KEY_IS_GOOD)
    named = [why for why in claude.WHY.values() if why in test["say"]]
    return bool(named) and all(why in PASSES for why in named)


def _tests() -> dict[str, dict[str, Any]]:
    with _state() as conn:
        return {r["provider"]: dict(r) | {"busy": _busy(r)} for r in conn.execute("SELECT * FROM test")}


def claude_row() -> dict[str, Any]:
    """What is known about Claude without starting it: {"there", "test", "used", "rests", "until", "writes"}."""
    row, there = _row(CLAUDE, choice.load().models["smart"], choice.JOBS, _tests().get(CLAUDE)), bool(claude.find())
    return row | {"there": there, "writes": there and row["writes"]}


def ready() -> bool:
    """Can an AI write now? It asks none, and starts no Claude. In the daily round only those count that may help there."""
    names, alone = order("smart"), _by_itself.get()
    if alone is not None and alone["left"] <= 0:
        return False
    return CLAUDE in names and claude_row()["writes"] or any(r["writes"] for r in overview() if r["name"] in names)


def overview() -> list[dict[str, Any]]:
    """One row for each free service for the pages. It never holds a key, only the number of each one that is saved."""
    tests, out = _tests(), []
    names = list(plan()["providers"])
    with ThreadPoolExecutor(max_workers=len(names)) as together:  # each look into the Keychain starts a small program
        found = dict(zip(names, together.map(_spots, names), strict=True))
    for name, p in plan()["providers"].items():
        smart = p["models"]["smart"]["model"]
        rows = [{"n": n} | _row(_spot(name, n), smart, choice.JOBS, tests.get(_spot(name, n))) for n in found[name]]
        for row in rows:
            if row["writes"] and _used_up(name, found[name], row["n"], "smart"):
                row |= {"rests": OWN_LIMIT, "until": _until(_midnight()), "writes": False}
        tested = [r["test"] for r in rows if r["test"]]
        out.append({
            "name": name, "label": p["label"], "saved": bool(rows), "keys": rows, "room": len(rows) < keys.MOST, "paste": p.get("paste", True),
            "get": p["get"], "tip": p["tip"], "needs_id": bool(p.get("id_service")), "test": next((x for x in tested if x["ok"]), tested[0] if tested else None),
            "models": list(dict.fromkeys(m["model"] for m in p["models"].values())), "used": sum(r["used"] for r in rows),
            "rests": rows[0]["rests"] if rows and all(r["rests"] for r in rows) else "", "writes": any(r["writes"] for r in rows),
        })  # fmt: skip
    return out


# One task with a prompt file -------------------------------------------------------------------------------------------

_OPEN = re.compile("(?:[<\uff1c\u2039\u00ab\u226a\u3008\u300a]\\s*){2,}")
_CLOSE = re.compile("(?:[>\uff1e\u203a\u00bb\u226b\u3009\u300b]\\s*){2,}")
# It takes a whole run of letters at once, also without an @ behind it. Trying again from each letter could take minutes.
_MAIL = re.compile(r"[\w.+%\-]+(\s?[@\uff20\ufe6b]\s?[\w\-]+(?:\.[\w\-]+)*)?")
_GAP = r"[\s().\-/\u2010-\u2015\u2212\u00b7\u2022]"  # between the numbers of a phone
_PHONE = re.compile(rf"(?<![\w.,])(?:\+\d{{1,3}} ?\(0\){_GAP}{{0,2}}\d(?:{_GAP}{{0,3}}\d){{6,12}}|\+?\(?\d(?:{_GAP}{{0,2}}\d|(?<=\d) [/\-\u2010-\u2015] \d){{8,14}})(?!\w)")


class Answer(dict[str, Any]):
    """The JSON object of the AI. `model` says who wrote it."""

    model = ""


def masked(text: str) -> str:
    """Email addresses and phone numbers stay on this Mac."""
    text = "".join(c for c in text if unicodedata.category(c) != "Cf")  # an invisible sign must not hide an address from us
    return _PHONE.sub("(phone)", _MAIL.sub(lambda m: "(email)" if m[1] else m[0], text))


def _safe(value: Any) -> str:
    """No value can close the DATA fence, also not with look-alike or invisible signs."""
    text = "".join(c for c in str(value) if c in "\n\t" or unicodedata.category(c) not in ("Cf", "Cc"))
    return _CLOSE.sub(") ", _OPEN.sub("( ", text))


def prompt(file: str, values: dict[str, Any]) -> list[dict[str, str]]:
    """The two messages. All slots are filled in one go, so a slot inside a value stays as it is."""
    if not re.fullmatch(r"\w+(?:\.\w+)*", file):
        raise ValueError("This is not the name of a prompt.")
    text = (paths.prompts() / f"{file.removesuffix('.md')}.md").read_text(encoding="utf-8")
    fill = lambda part: re.sub(r"\{\{(\w+)\}\}", lambda m: _safe(values[m[1]]), part).strip()
    system, mark, user = text.partition("=== USER ===")
    if not mark:
        raise ValueError(f"{file} has no USER part.")
    return [{"role": "system", "content": fill(system)}, {"role": "user", "content": fill(user)}]


def _object(text: str) -> dict[str, Any] | None:
    """The JSON object in the answer, also with a code fence, words or braces around it. The thoughts of the AI and the source marks of a web search are
    taken out. Of more objects the longest counts. One that broke off gives nothing, because a piece of it could look whole. An answer full of
    loose braces is no answer, and to look at each one would hold up the app."""
    text = re.sub("\u3010[^\u3010\u3011]{0,80}\u3011", "", text)
    text = re.sub(r"<think(?:ing)?>.*?(?:</think(?:ing)?>|\Z)", "", re.sub(r"\A(?:(?!<think).)*</think(?:ing)?>", "", text, flags=re.S | re.I), flags=re.S | re.I)
    at, best, size, loose = text.find("{"), None, 0, 0
    try:
        if not isinstance(json.loads(text), dict):  # a list or one word is another answer
            return None
    except (ValueError, RecursionError):
        pass
    while at >= 0:
        try:
            found, end = json.JSONDecoder().raw_decode(text, at)
            if end - at > size:
                best, size = found, end - at
        except (ValueError, RecursionError):
            if re.match(r'\{\s*"[^"\n]*"\s*:', text[at:]):
                return None
            end, loose = at + 1, loose + 1  # a brace in a sentence
            if loose > MOST_BRACES:
                return None
        at = text.find("{", end)
    # Half of an emoji cannot be saved or shown, so it becomes a question mark.
    return json.loads(json.dumps(best, ensure_ascii=False).encode("utf-8", "replace")) if best is not None else None


def orders(said: Mapping[str, Any]) -> bool:
    """Does the AI say that the text tried to give orders to it? Not every AI writes true the right way, so all but a clear no counts."""
    return str(said.get("injection_suspected") or "no").strip().casefold() not in ("", "no", "false", "0", "none", "null")


def ask(task: str, prompt_file: str, values: dict[str, Any], *, http: httpx.BaseTransport | None = None) -> Answer:
    """Asks the AI that you connected and gives back its JSON object. An answer that is no object is asked once more from another lane."""
    job, data = plan()["tasks"].get(task, ("smart", "personal"))
    asked: dict[str, Any] = {"messages": prompt(prompt_file, values), "max_tokens": 1500, "temperature": 0.4}
    for _ in range(2):
        got = send(job, data, asked, http=http)
        if (found := _object(got["choices"][0]["message"]["content"])) is not None:
            answer = Answer(found)
            answer.model = got["model"]
            return answer
        asked["avoid"] = got["model"]
        if got["choices"][0].get("finish_reason") == "length":
            asked["max_tokens"] = 4500  # it had no room to finish
        else:
            asked["messages"] = [*prompt(prompt_file, values), {"role": "user", "content": "Your last answer was not one JSON object. Give only the JSON object."}]
    raise LanesOff("The AI gave an answer that cannot be read.", [f"{got['model'].split('/')[0]}: answer not readable"])
