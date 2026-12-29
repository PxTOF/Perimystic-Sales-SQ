"""The local web app. Simple pages on top of the agents. There is no button here that sends an email without your yes, and no
code that sends a direct message or a post. A message for Instagram or LinkedIn is only text that you copy."""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import re
import secrets
import signal
import socket
import sqlite3
import sys
import threading
from collections import OrderedDict
from collections.abc import Callable, Iterator
from dataclasses import asdict
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import parse_qsl, urlencode, urlsplit

from fastapi import APIRouter, Depends, FastAPI, Form, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from jinja2 import Environment, FileSystemLoader, StrictUndefined
from starlette.exceptions import HTTPException as WebError
from starlette.staticfiles import StaticFiles

from . import (
    NAME,
    PORT,
    VERSION,
    after,
    agent,
    anytext,
    approval,
    asks,
    auditor,
    backup,
    call,
    checks,
    choice,
    clock,
    connect,
    daily,
    db,
    exclusions,
    finder,
    joiner,
    keys,
    lanes,
    live,
    login,
    lookup,
    mailcheck,
    meet,
    memory,
    messages,
    near,
    never,
    onboard,
    onepage,
    ownwords,
    pasted,
    paths,
    profile,
    replies,
    rules,
    scout,
    search,
    sender,
    share,
    size,
    teach,
    terms,
    today,
    ways,
    writer,
)
from .gate import Gate, guarded, window_key

log = logging.getLogger("brain")
HERE = Path(__file__).parent
NAV = (("/", "Home", ""), ("/scout", "Brands", ""), ("/writer", "Messages", "ready"), ("/ask", "Ask Brain", ""))  # Settings and More tools stand below them
TOOLS = (("/meet", "Call assistant"), ("/sender", "Sending"), ("/auditor", "Check a text and replies"), ("/live", "What runs now"), ("/connect", "Who does the thinking"))
SHOWS = {"ready": "To read", "approved": "With your yes", "sent": "Sent", "aside": "Put aside", "blocked": "Stopped"}
KNOWS = "/ask#knows"  # the part of Ask your Brain with all your answers
CAME = {"/do/check-text": "/auditor", "/do/answer": "/ask"}  # a button that shows its page at once, and that page
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
MOST_AT_ONCE = 50

Text = Annotated[str, Form(max_length=2000)]
LongText = Annotated[str, Form(max_length=300_000)]
Word = Annotated[str, Query(max_length=300)]
Nth = Annotated[int, Form(ge=1, le=keys.MOST)]  # which key of a service


def _conn(request: Request) -> Iterator[sqlite3.Connection]:
    conn = db.connect()
    try:
        yield conn
    finally:
        conn.close()


Conn = Annotated[sqlite3.Connection, Depends(_conn)]


async def _typed(request: Request) -> dict[str, Any]:
    """The words of a form with many boxes. A box that can come more than once gives a list. The gate already keeps it small."""
    form = await request.form()
    return {k: [str(x) for x in form.getlist(k)] if k in ("type", "weekday") else str(v) for k, v in form.items() if k != "form_token"}


Typed = Annotated[dict[str, Any], Depends(_typed)]


def never_current(request: Request, conn: Conn) -> None:
    """The do-not-contact list counts from the moment its file is saved: it is read before any page or button works."""
    try:
        exclusions.sync(conn)
        request.state.never_problem = ""
    except ValueError as exc:
        request.state.never_problem = f"{exc} Until then no email gets a yes and none is sent."


class TermsFirst(Exception):
    """The Terms and Conditions are not accepted yet, so every page and every button leads to them."""


class FirstSetup(Exception):
    """The questions are not done yet, so every page leads to them."""


def terms_first(conn: Conn) -> None:
    if not terms.accepted(conn):
        raise TermsFirst


def questions_first(request: Request, conn: Conn) -> None:
    me, broken = _me()
    if not onboard.finished(conn, me, broken):
        raise FirstSetup
    if not broken and not onboard.begun(conn):  # an older install with all answers: it is never sent back to the first question
        db.note(conn, onboard.NOTE, onboard.DONE)


door = APIRouter(default_response_class=HTMLResponse, dependencies=[Depends(never_current)])  # the terms. Only this page works before you accept them
pages = APIRouter(default_response_class=HTMLResponse, dependencies=[Depends(never_current), Depends(terms_first), Depends(questions_first)])
first = APIRouter(prefix="/welcome", default_response_class=HTMLResponse, dependencies=[Depends(never_current), Depends(terms_first)])
early = APIRouter(default_response_class=HTMLResponse, dependencies=[Depends(never_current), Depends(terms_first)])  # open before the first questions are done
doing = APIRouter(prefix="/do", dependencies=[Depends(guarded), Depends(never_current), Depends(terms_first)])
AD_CLOSED = "perimystic_card"  # the note with the day on which you closed the card about Perimystic on Home


class Messages:
    """One-time messages. The text stays here, so a link can never put words on a page."""

    def __init__(self) -> None:
        self._kept: OrderedDict[str, dict[str, Any]] = OrderedDict()

    def add(self, kind: str, text: str, kept: dict[str, Any] | None = None) -> str:
        key = secrets.token_urlsafe(9)
        self._kept[key] = {"kind": kind, "text": text, "kept": kept or {}}
        while len(self._kept) > 40:
            self._kept.popitem(last=False)
        return key

    def take(self, key: str | None) -> dict[str, Any] | None:
        return self._kept.pop(key, None) if key else None


class Jobs:
    """Slow work, one at a time, so a page never waits for a website or an AI model."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.label, self._last = "", {}
        self.about = ("", 0)  # who does the work, and since when

    def news(self) -> dict[str, str]:
        """How the last work ended, one time."""
        last, self._last = self._last, {}
        return last

    def ended(self) -> dict[str, str]:
        """The same, only to look at. The next page still says it."""
        return dict(self._last)

    def start(self, label: str, work: Callable[[sqlite3.Connection], str], who: str, *, parts: bool = False, brand: str = "") -> bool:
        """`parts` is work that writes down each of its parts itself, so its end is no step of its own. `brand` is the company that it is for."""
        with self._lock:
            if self.label:
                return False
            self.about = (who, clock.epoch())
            self.label, self._last = label, {}
        threading.Thread(target=self._run, args=(work, who, parts, brand), name="job", daemon=True).start()
        return True

    def tell(self, label: str, who: str) -> None:
        """Work with many parts says what it does now."""
        with self._lock:
            if self.label:
                self.label, self.about = label, (who, clock.epoch())

    def _run(self, work: Callable[[sqlite3.Connection], str], who: str, parts: bool, brand: str) -> None:
        said, kind = "", "ok"
        db.tell.set(self.tell)
        try:
            conn = db.connect()
            try:
                try:
                    said = work(conn)
                except ValueError as exc:
                    said, kind = str(exc), "bad"
                if not parts:
                    db.step(conn, who, said, "done" if kind == "ok" else "stuck", brand)
            finally:
                conn.close()
        except Exception as exc:
            log.exception("The work failed")
            share.failed(who, exc)
            said, kind = "This did not work. See app.log in the logs folder.", "bad"
            if brand:
                with contextlib.suppress(sqlite3.Error), contextlib.closing(db.connect()) as conn:
                    db.step(conn, who, said, "stuck", brand)
        finally:
            self._last = {"text": said, "kind": kind}
            self.label = ""


# Shared helpers --------------------------------------------------------------------------------------------------------


def _me() -> tuple[profile.Profile, str]:
    try:
        return profile.load(), ""
    except ValueError as exc:
        return profile.Profile(), str(exc)


class Look(StaticFiles):
    """The files of the look. Fonts and marks never change between two versions, so the window keeps them for a day and no page waits for them."""

    async def get_response(self, path: str, scope: Any) -> Any:
        got = await super().get_response(path, scope)
        if path.startswith(("fonts/", "marks/")):
            got.headers["cache-control"] = "private, max-age=86400"
        return got


def _show(request: Request, conn: sqlite3.Connection, template: str, title: str, **data: Any) -> HTMLResponse:
    if request.cookies.get("renewed") != "1":  # Home opened itself again, so nobody has to sit there
        share.seen()
    me, broken = _me()
    message = request.app.state.messages.take(request.query_params.get("m"))
    ready = db.scalar(conn, "SELECT count(*) FROM drafts WHERE status='ready' AND kind<>'reply'") + messages.counts(conn)["ready"]
    jobs = request.app.state.jobs
    news = {} if jobs.label else jobs.news()
    if request.url.path == "/":  # Home names no helper
        message, news = message and message | {"text": today.plain(message["text"])}, news and news | {"text": today.plain(news["text"])}
    html = request.app.state.templates.get_template(template).render(
        title=title, path=request.url.path, form_token=request.app.state.form_token, message=message, kept=(message or {}).get("kept", {}),
        me=me, missing=me.missing(), broken=broken, never_problem=request.state.never_problem, n={"ready": ready},
        working=jobs.label, news=news, still=db.note(conn, "motion") == "off", assistant=None if request.url.path == "/meet" else joiner.bar(conn, request.app.state.joiner), **data,
    )  # fmt: skip
    return HTMLResponse(html)


def back(request: Request, text: str, *, kind: str = "ok", to: str = "", kept: dict[str, Any] | None = None) -> RedirectResponse:
    """Back to the page of the click, with one message. Only a path of this app is ever used."""
    path, query = to or "/", ""
    if not to:
        came = urlsplit(request.headers.get("referer", ""))
        page = CAME.get(came.path, came.path)
        if page.startswith("/") and not page.startswith(("//", "/\\", "/do/")):
            path, query = page, urlencode([(k, v) for k, v in parse_qsl(came.query) if k != "m"])
    key = request.app.state.messages.add(kind, text, kept)
    return RedirectResponse(f"{path}?{query + '&' if query else ''}m={key}", 303)


def tried(request: Request, work: Callable[[], str | tuple[str, str]], *, keep: dict[str, Any] | None = None, to: str = "") -> RedirectResponse:
    kept = {"form": request.url.path, **keep} if keep else None
    try:
        said = work()
        text, kind = said if isinstance(said, tuple) else (said, "ok")
        return back(request, text, kind=kind, to=to)
    except ValueError as exc:
        return back(request, str(exc), kind="bad", kept=kept)
    except sqlite3.IntegrityError as exc:
        log.warning("The database refused: %s", exc)
        return back(request, "The database refused this change, so nothing was saved.", kind="bad", kept=kept)


def _brand(conn: sqlite3.Connection, brand_id: int) -> sqlite3.Row:
    row = db.one(conn, "SELECT * FROM brands WHERE id=?", brand_id)
    if not row:
        raise HTTPException(404, "There is no such brand.")
    return row


def _is_id(said: str) -> bool:
    return bool(re.fullmatch(r"[0-9]{1,15}", said))


def _read_mark(d: sqlite3.Row) -> str:
    """Knows again what the check said about a text, so a page that is older than the check is seen."""
    return hashlib.sha256((d["audit_json"] or "").encode()).hexdigest()[:16]


def _same_ai(one: str, other: str) -> bool:
    """Claude that the app asks and Claude that works with the commands are the same AI."""
    names = {"claude" if re.match(r"claude\b", x, re.I) else x for x in (one, other)}
    return len(names) == 1 and "" not in names


def _drafts(conn: sqlite3.Connection, where: str, *args: Any) -> list[dict[str, Any]]:
    """Texts with everything a page shows: the mark for the yes, the checks, and why it may not go."""
    me, _ = _me()
    gone, out, answers_at = sender.tried(conn), [], db.note(conn, "answers_at")
    for d in db.rows(conn, f"SELECT d.*, b.name AS brand FROM drafts d JOIN brands b ON b.id=d.brand_id WHERE {where}", *args):
        try:
            audit = json.loads(d["audit_json"] or "null")
        except ValueError:
            audit = None
        waits, ai = d["status"] in ("ready", "approved"), (audit or {}).get("ai")
        found = ai and (ai.get("unsupported") or ai.get("too_generic") or ai.get("broken_rules") or ai.get("injection_suspected"))
        out.append({
            **dict(d), "mark": approval.mark(d), "check": _read_mark(d), "checks": rules.check(d["subject"], d["body"], d["kind"], me, rules.known(conn, d["brand_id"])),
            "ai": ai, "found": bool(found), "bad": bool(audit) and audit.get("ok") is False, "same": bool(ai) and _same_ai(str(ai.get("model") or ""), d["made_by"]),
            "old": bool(ai) and clock.before(audit.get("at", ""), answers_at), "unread": not audit and d["kind"] != "reply", "stop": approval.problem(conn, d["id"]) if waits and d["kind"] != "reply" else "",
            "size": size.note(conn, d["brand_id"], me) if waits and d["kind"] == "first" else "",
            "soon": approval.too_soon(conn, d) if d["status"] == "ready" else "", "went": d["id"] in gone, "words": len(d["body"].split()), **_answer_view(conn, d, me),
        })  # fmt: skip
    return out


def _answer_view(conn: sqlite3.Connection, d: sqlite3.Row, me: profile.Profile) -> dict[str, Any]:
    """What a page shows only for an answer: its red flags, if it may be copied, and what kind of answer it is."""
    if d["kind"] != "reply":
        return {"flags": [], "shut": False, "idea": "", "reply_id": None}
    flags, of = writer.answer_flags(conn, d, me), db.one(conn, "SELECT reply_id, idea FROM answer_of WHERE draft_id=?", d["id"])
    return {"flags": flags, "shut": replies.shut(flags), "idea": writer.IDEAS.get(of["idea"], "") if of else "", "reply_id": of["reply_id"] if of else None}


def _setup_steps(me: profile.Profile, accounts: list[dict[str, Any]], brain: dict[str, Any]) -> list[dict[str, Any]]:
    services, muse = brain["services"], brain["pick"].way == "muse"
    thinks = bool(onboard._ai("write_email", services)) or muse and connect.came(brain["muse"]["seen"])
    no_ai = brain["now"]["say"]
    if brain["pick"].way == "keys" and not any(s["saved"] for s in services):
        no_ai = "Without an AI the Writer makes simple texts without your voice, and nobody but you checks your own rules."
    return [
        {"ok": not me.missing(), "label": "Tell the Brain about your company", "why": f"Still open: {', '.join(me.missing())}." if me.missing() else "",
         "to": "/setup#company", "must": True},
        {"ok": thinks, "label": "Connect your brain", "why": no_ai, "to": "/connect", "must": False},
        {"ok": any(a["test"] and a["test"]["ok"] for a in accounts), "label": "Connect one Gmail account",
         "why": "You need it only for sending.", "to": "/setup#gmail", "must": False},
    ]  # fmt: skip


# The first questions ----------------------------------------------------------------------------------------------------


def _step(name: str) -> onboard.Step:
    if name not in onboard.BY_NAME:
        raise HTTPException(404, "There is no such question.")
    return onboard.BY_NAME[name]


def _listed() -> list[dict[str, str]]:
    try:
        return exclusions.read()
    except ValueError:  # the notice on top of the page says what is wrong
        return []


@door.get("/welcome/terms")
def terms_page(request: Request, conn: Conn):
    """The first page of all. After your yes the same address shows the words that you accepted, to read or print them."""
    yes = terms.accepted(conn)
    return _show(request, conn, "terms.html", "Terms and Conditions" if yes else "Before you start", accepted=yes, terms_date=terms.day(yes["at"] if yes else ""), tick=terms.TICK)


@door.post("/do/terms", dependencies=[Depends(guarded)])
def accept_terms(request: Request, conn: Conn, accept: Text = ""):
    if accept != "yes":
        return back(request, terms.TICK, kind="bad", to="/welcome/terms")
    try:
        sharing = terms.accept(conn)
    except ValueError as exc:
        return back(request, str(exc), kind="bad", to="/welcome/terms")
    to = "/" if onboard.finished(conn, *_me()) else "/welcome"
    return RedirectResponse(to, 303) if sharing else back(request, "Thank you. Sharing stays off, because you said no to it before. You can switch it on in Settings.", to=to)


@first.get("")
def welcome(request: Request, conn: Conn):
    me, broken = _me()
    if onboard.finished(conn, me, broken):
        return RedirectResponse("/welcome/ready", 303)
    at = onboard.place(conn)
    return _show(request, conn, "welcome.html", "Welcome", begun=onboard.begun(conn), all_questions=len(teach.NAMES), step=onboard.BY_NAME[at],
                 steps=onboard.big_steps(conn, False), number=onboard.NAMES.index(at) + 1, to=onboard.page_of(at), sharing=share.on())  # fmt: skip


@doing.post("/share")
def save_share(request: Request, conn: Conn, choice: Text = ""):
    """The switch for sharing, in Settings and on the page with the 3 steps."""
    if choice not in ("yes", "no"):
        return back(request, "Press one of the two buttons. Nothing was changed.", kind="bad")
    yes, settings = choice == "yes", urlsplit(request.headers.get("referer", "")).path == "/setup"
    try:
        if not (yes and share.on()):  # a second press changes nothing
            share.turn(yes)
    except ValueError as exc:
        return back(request, str(exc), kind="bad")
    said = "Thank you. Sharing is on. You can switch it off in Settings at any time." if yes else "Good. Nothing is shared."
    if not yes and (kept := share.status()["kept"]):
        said = "Good. From now on nothing is shared." + (
            " Perimystic keeps what was shared before. Ask Perimystic if you want it deleted." if kept == "yes"
            else " Perimystic may already have some lines. Ask Perimystic if you want them deleted.")  # fmt: skip
    return back(request, said, to="/setup" if settings else "/welcome")


@first.get("/ready")
def ready_page(request: Request, conn: Conn):
    me, broken = _me()
    if not onboard.finished(conn, me, broken):
        return RedirectResponse("/welcome", 303)
    mail, services, sample = sender.overview(conn), lanes.overview(), request.app.state.sample
    return _show(
        request, conn, "ready.html", "Start finding clients", team=(team := onboard.team(me, request.state.never_problem, mail, services)),
        taught=teach.state(me, len(_listed())), change=next((a["say"] for a in team if a["tag"] == "Needs a change"), ""),
        answers=[a | {"to": onboard.page_of(a["name"])} for a in onboard.answers(me, len(_listed()), mail, services)],
        sample=sample["text"] if sample and sample["me"] == asdict(me) else None,
    )  # fmt: skip


def _moved(request: Request, name: str) -> RedirectResponse:
    """The first questions live inside Ask your Brain. An old address still finds its place."""
    return RedirectResponse(onboard.page_of(name) + (f"?{request.url.query}" if request.url.query else ""), 303)


@early.get("/ask/start/{name}")
def first_question(request: Request, conn: Conn, name: str):
    return _first_question(request, conn, _step(name)) if name not in onboard.CONNECT else _moved(request, name)


@first.get("/{name}")
def question(request: Request, conn: Conn, name: str):
    return _first_question(request, conn, _step(name)) if name in onboard.CONNECT else _moved(request, _step(name).name)


def _first_question(request: Request, conn: sqlite3.Connection, step: onboard.Step):
    name, (me, broken) = step.name, _me()
    done = onboard.finished(conn, me, broken)
    if not onboard.may_open(conn, name, done):
        return RedirectResponse(onboard.page_of(onboard.place(conn)) if onboard.begun(conn) else "/welcome", 303)
    part = onboard.BRAND if name in onboard.BRAND else onboard.CONNECT
    values = onboard.words_now(step, me)
    return _show(
        request, conn, "question.html", step.short, step=step, number=part.index(name) + 1, total=len(part), brand_part=part is onboard.BRAND, done=done,
        values=values, was=onboard.shown(values), example=profile.EXAMPLE, never=len(_listed()) if name == "never" else 0,
        accounts=sender.overview(conn)["accounts"] if name == "email" else [], brain=connect.view(conn) if name == "ai" else {}, roomy=name == "ai",
        ask=onboard.said(step.ask, me), say=onboard.said(step.say, me),
    )  # fmt: skip


@doing.post("/welcome/{name}")
def save_answer(
    request: Request, conn: Conn, name: str, go: Text = "next", brand_name: LongText = "", website: LongText = "", owner_name: LongText = "",
    sells: LongText = "", target_client: LongText = "", skip_clients: LongText = "", offer: LongText = "", call_to_action: LongText = "",
    voice: LongText = "", proof: LongText = "", own_rules: Annotated[str, Form(alias="rules", max_length=300_000)] = "",
    never_brands: LongText = "", never_people: LongText = "", address: Text = "", password: Text = "", was: Text = "",
):  # fmt: skip
    """Saves one answer and opens the next question. Back keeps what you typed too. Skip with an empty box takes an old answer away."""
    step, (me, broken) = _step(name), _me()
    done = onboard.finished(conn, me, broken)
    here = onboard.page_of(name)
    if not onboard.may_open(conn, name, done):
        return back(request, "One question after the other, please.", kind="bad", to="/welcome")
    typed = {
        "brand_name": brand_name, "website": website, "owner_name": owner_name, "sells": sells, "target_client": target_client,
        "skip_clients": skip_clients, "offer": offer, "call_to_action": call_to_action, "voice": voice, "proof": proof, "rules": own_rules,
        "never_brands": never_brands, "never_people": never_people, "address": address,
    }  # fmt: skip
    keep = onboard.saver(step, conn, typed | {"password": password})

    def save() -> str:
        with onboard._LOCK:
            if was and was != onboard.shown(onboard.words_now(step, profile.load())):
                raise ValueError(onboard.MOVED)
            words = keep()
        onboard.changed(conn, me)
        return words

    emptied = bool(step.boxes and step.skip) and not any(typed[b.name].strip() for b in step.boxes)
    if go == "back":
        n = onboard.NAMES.index(name)
        to = "/welcome/ready" if done else onboard.page_of(onboard.NAMES[n - 1]) if n else "/welcome"
        if done or name in ("email", "ai") or not (emptied or any(v.strip() for v in typed.values())):
            return RedirectResponse(to, 303)
        try:
            save()
        except ValueError as exc:
            return back(request, f"Your last answer was not saved. {exc}", kind="bad", to=to)
        return RedirectResponse(to, 303)
    if go == "skip" and not step.skip:
        return back(request, "The Brain needs this answer to work.", kind="bad", to=here)
    try:
        words = save() if go != "skip" or emptied else ""
    except ValueError as exc:  # the password is never kept, so it has to be pasted again
        mine, _ = onboard.yours(typed, was, {})
        return back(request, str(exc), kind="bad", to=here, kept={"form": here, **{k: v[:20_000] for k, v in mine.items()}})
    following = onboard.DONE if done else onboard.move_on(conn, name)
    to = onboard.page_of(following) if following != onboard.DONE else "/welcome/ready"
    if name == "offer" and (wrong := onboard.trouble(_me()[0])):
        how = "Change it below." if done else "Press Back and change it."
        return back(request, f"Saved, but a simple email with these answers cannot get a yes. {wrong} {how}", kind="bad", to=to)
    return back(request, onboard.said(words, _me()[0]), to=to) if words else RedirectResponse(to, 303)


@doing.post("/sample")
def sample(request: Request):
    """One example email to an invented brand. It is not saved, it has no address, and it can never be sent."""
    state = request.app.state

    def work(_: sqlite3.Connection) -> str:
        me = profile.load()
        if me.missing():
            raise ValueError(f"Set up is not finished: {', '.join(me.missing())}.")
        state.sample = {"me": asdict(me), "text": writer.sample(me)}
        return "Your sample email is ready. It goes to nobody."

    return _job(request, "The Writer makes a sample email", work, "Writer")


# Ask your Brain: ask, and answer what it does not know yet --------------------------------------------------------------


def _question(name: str) -> teach.Question:
    if name not in teach.BY_NAME:
        raise HTTPException(404, "There is no such question.")
    return teach.BY_NAME[name]


def _unread(conn: sqlite3.Connection) -> dict[str, Any]:
    """The answers that an AI agent wrote and you did not read yet, with their names on the page. Empty when there are none. Without
    names the note about them is damaged, and then you have to read all answers."""
    found = approval.to_read(conn)
    return found and found | {"who": connect.called(found["who"]), "shorts": [teach.BY_NAME[n].short for n in found["names"] if n in teach.BY_NAME]}


def _ask(request: Request, conn: sqlite3.Connection, q: str, said: Any = None, problem: str = "", found: Any = None, sample: Any = None) -> HTMLResponse:
    """`said` is the short answer of an AI: None when none was asked, and empty when it found nothing that fits."""
    unread = _unread(conn)  # before the answers. When an agent writes right after this, the mark on the page is too old to count
    (me, _), never = _me(), len(_listed())
    found = lookup.find(q) if q and found is None else found or []
    old = memory.known(q, me)
    return _show(request, conn, "ask.html", "Ask your Brain", q=q, found=found, said=said, problem=problem, folder=str(paths.knowledge()),
                 stays=bool(found) and not memory.for_ai(q, found), old=old, was=memory.mark(old), unread=unread,
                 ways=ways.listed(conn, q) if old else [], ideas=pasted.listed(conn, me), paste_to=pasted.goes_to(), most_paste=pasted.MOST_TEXT,
                 learned=teach.learned(me, never), state=teach.state(me, never), sample=sample,
                 read={"notes": memory.learn()["files"], "brands": lookup.count(), "left": memory.left_out()})  # fmt: skip


@early.get("/ask")
def ask_page(request: Request, conn: Conn, q: Word = "", try_: Annotated[str, Query(alias="try", max_length=5)] = ""):
    return _ask(request, conn, q.strip(), sample=writer.try_line(_me()[0]) if try_ and not request.state.never_problem else None)


@early.get("/teach", include_in_schema=False)
@early.get("/teach/{name}", include_in_schema=False)
def old_address(request: Request, name: str = ""):
    """The questions had a page of their own before. An old address still finds its place."""
    part = "#knows" if name == "learned" else ""
    query = f"?{request.url.query}" if request.url.query else ""
    return RedirectResponse(f"/ask/questions/{name}{query}" if name in teach.BY_NAME else f"/ask{query}{part}", 302)


@early.get("/ask/questions/{name}")
def question_page(request: Request, conn: Conn, name: str, came: Annotated[str, Query(alias="from", max_length=20)] = ""):
    q, (me, _) = _question(name), _me()
    n, never, values = teach.NAMES.index(name), len(_listed()), teach.values(me, name)
    return _show(request, conn, "ask_question.html", q.short, q=q, values=values, was=onboard.shown(values), state=teach.state(me, never), number=n + 1,
                 total=len(teach.NAMES), came="ask" if came in ("ask", "learned", "overview") else "", never=never,
                 always_yours=profile.ALWAYS_YOURS, lengths=profile.LENGTHS)  # fmt: skip


@doing.post("/ask/questions/{name}")
def answer_question(request: Request, conn: Conn, name: str, typed: Typed):
    """Saves one answer and opens the next question. Skip and Back never change an answer that is saved."""
    _question(name)
    me, broken = _me()
    go, came, page = typed.pop("go", "next"), typed.pop("from", ""), typed.pop("was", "")
    n, home = teach.NAMES.index(name), KNOWS if came else ""
    here = f"/ask/questions/{name}"

    def following() -> str:
        """The next question that is still open, so nobody is asked two times. After the last one comes what the Brain knows."""
        still = [r["name"] for r in teach.state(_me()[0], len(_listed()))["missing"]]
        return home or next((f"/ask/questions/{x}" for x in teach.NAMES[n + 1 :] if x in still), KNOWS)

    if go == "back":
        return RedirectResponse(home or (f"/ask/questions/{teach.NAMES[n - 1]}" if n else KNOWS), 303)
    if go == "skip":
        return RedirectResponse(following(), 303)
    if broken:
        return back(request, broken, kind="bad", to=here)
    try:
        with onboard._LOCK:  # no agent can write in between, so only your own words count as read
            if page and page != onboard.shown(teach.values(profile.load(), name)):
                raise ValueError(onboard.MOVED)
            said = teach.take(conn, name, None if go == "none" else typed)
            approval.owner_wrote(conn, name)
            ways.tidy(conn)
    except ValueError as exc:
        mine, _ = onboard.yours(typed, page, {})
        message = request.app.state.messages.add("bad", str(exc), {"form": here, **{k: v[:20_000] for k, v in mine.items()}})
        return RedirectResponse(f"{here}?{urlencode({'from': 'ask', 'm': message} if home else {'m': message})}", 303)
    now, _ = _me()
    if (wrong := onboard.trouble(now)) and wrong != onboard.trouble(me):  # said one time, not after each answer
        return back(request, f"Saved, but a simple email with these answers cannot get a yes. {wrong}", kind="bad", to=following().partition("#")[0])
    return back(request, said, to=following().partition("#")[0])  # the message stands on top of the page


@doing.post("/ask/answer")
def answer_here(request: Request, conn: Conn, question: LongText = "", answer: LongText = "", private: Text = "", was: Text = ""):
    """Saves what the Brain did not know. The typed words are kept when it is refused. It says nothing about answers of an AI agent, so
    these still have to be read."""
    kept: dict[str, Any] = {}
    try:
        kind, said = "ok", memory.add_private(conn, question, answer, was) if private else memory.add_answer(conn, question, answer, was)
    except ValueError as exc:
        kind, said = "bad", str(exc)
        if isinstance(exc, teach.OnlyForYou):
            said += ' Nothing was saved. To keep it only for you, tick "Only for me" below and save again.'
        kept = {"form": "/do/ask/answer", "question": question[:20_000], "answer": answer[:20_000], "private": bool(private)}
    key = request.app.state.messages.add(kind, said, kept)
    return RedirectResponse(f"/ask?{urlencode({'q': ' '.join(question.split())[:300], 'm': key})}", 303)


@doing.post("/ask/ways")
def other_ways(request: Request, conn: Conn, question: LongText = "", ways_: Annotated[str, Form(alias="ways", max_length=20_000)] = "", go: Text = "save"):
    """More wordings of one common question, for the assistant in a call. An AI only suggests them. Nothing counts before you press Save."""
    kept: dict[str, Any] = {}
    try:
        if go == "suggest":
            with request.app.state.watch.thinking():
                more = ways.suggest(conn, question)
            kept = {"form": "/do/ask/ways", "ways": "\n".join([*profile._clean_lines(ways_), *more])}
            kind, said = ("ok", "An AI wrote these. Take out each line that your answer does not fit. Then save them.") if more else ("bad", "The AI found no other way to ask this.")
        else:
            kind, said = "ok", ways.save(conn, question, ways_)
    except ValueError as exc:
        kind, said, kept = "bad", str(exc), {"form": "/do/ask/ways", "ways": ways_}
    key = request.app.state.messages.add(kind, said, kept)
    return RedirectResponse(f"/ask?{urlencode({'q': ' '.join(question.split())[:300], 'm': key})}#ways", 303)


@doing.post("/ask/paste")
def read_pasted(request: Request, text: LongText = ""):
    """Your click sends a text about your company to the AI that you connected. It only proposes answers."""
    kept = {"form": "/do/ask/paste", "text": text[: pasted.MOST_TEXT]}
    if why := pasted.refused(text):
        return back(request, why, kind="bad", to="/ask", kept=kept)
    if request.app.state.jobs.label:
        return back(request, f"The Brain is still busy: {request.app.state.jobs.label}. Try again in a moment.", kind="bad", to="/ask", kept=kept)
    done = _job(request, "An AI looks for answers in your text", lambda c: pasted.read(c, text), "Ask")
    done.headers["location"] = f"/ask?{urlsplit(done.headers['location']).query.rpartition('&')[2]}"
    return done


@doing.post("/ask/ideas")
def answer_from_text(request: Request, conn: Conn, item: Annotated[int, Form(ge=0, le=2**63 - 1)] = 0, go: Text = "", text: LongText = "", was: Text = ""):
    """Your Save or your No for an answer that was found in your text."""
    if go != "save":
        return tried(request, lambda: pasted.drop(conn, item), to="/ask")

    def work() -> str | tuple[str, str]:
        before = onboard.trouble(_me()[0])
        said = pasted.save(conn, item, text, was)
        wrong = onboard.trouble(_me()[0])
        return (f"Saved, but a simple email with these answers cannot get a yes. {wrong}", "bad") if wrong and wrong != before else said

    return tried(request, work, keep={"idea": item, "words": text[:20_000]}, to="/ask")


@doing.post("/ask/read")
def answers_read(request: Request, conn: Conn, mark: Text = ""):
    """You read what an AI agent wrote for you. It counts only for the answers that stood on the page."""

    def work() -> str:
        with onboard._LOCK:  # an agent that is saving right now is finished first, and then this mark is too old
            approval.owner_read(conn, mark)
        return "Good. These answers do not stop your yes any more."

    return tried(request, work, to="/ask")


# Connect your brain ----------------------------------------------------------------------------------------------------


@early.get("/connect")
def connect_page(request: Request, conn: Conn):
    return _show(request, conn, "connect.html", "Connect your brain", brain=connect.view(conn))


@doing.post("/connect")
def pick_way(request: Request, way: Text = "", keys_too: Text = ""):
    return tried(request, lambda: connect.choose(way, bool(keys_too)))


@doing.post("/connect/first")
def ask_first(request: Request, smart: Text = "", fast: Text = ""):
    return tried(request, lambda: connect.put_first(smart, fast))


@doing.post("/connect/models")
def pick_models(request: Request, smart: Text = "", fast: Text = ""):
    return tried(request, lambda: connect.put_models(smart, fast))


@doing.post("/connect/test-claude")
def try_claude(request: Request):
    return _job(request, "Claude answers a tiny test question", connect.test_claude, "Claude")


@doing.post("/connect/test-muse")
def try_commands(request: Request, conn: Conn):
    return tried(request, lambda: connect.test_commands(conn))


# Pages -----------------------------------------------------------------------------------------------------------------


@pages.get("/")
def home(request: Request, conn: Conn):
    me, broken = _me()
    if not me.missing():
        daily.followups(conn)
        # You are here now, so also an AI that may not work by itself can read them. When the Brain is busy, their pages say that nobody read them yet.
        if db.note(conn, "followups_read") != clock.today() and daily.unread_followups(conn):
            if request.app.state.jobs.start("The Auditor reads the new follow-ups", daily.read_followups, "Auditor"):
                db.note(conn, "followups_read", clock.today())
    sender.setup(conn)
    now = live.home(request.app.state.jobs, request.app.state.watch)  # first, so a change while the page is made shows a moment later
    mail, taught = sender.overview(conn), teach.state(me, len(_listed()))
    todo = today.todo(
        conn, me, mail=mail, setup=_setup_steps(me, mail["accounts"], connect.view(conn, look=False)), taught=taught, broken=broken,
        unread=_unread(conn).get("who", ""), never_problem=request.state.never_problem, busy=bool(request.app.state.jobs.label),
    )  # fmt: skip
    texts, more, rest = _texts_for_home(conn, me)
    sends = mail["running"] or bool(mail["waiting"] and db.note(conn, "sending_on")) and not (mail["stopped"] or mail["problem"])  # or it starts now
    others, word = today.others(mail)
    return _show(request, conn, "today.html", "Home", todo=todo, now=now, numbers=today.numbers(conn), texts=texts, more=more, rest=rest, sends=sends, others=others, word=word, rounds=daily.works(), problems=len(live.problems(conn)), week=today.week(conn), ad=db.note(conn, AD_CLOSED) != clock.today(),
                 before=today.before_yes(me, mail) if any(x["mail"] and not x["mail"]["stop"] for x in texts) else [])  # fmt: skip


def _texts_for_home(conn: sqlite3.Connection, me: profile.Profile) -> tuple[list[dict[str, Any]], int, str]:
    """At most three texts, how many more wait, and the page with those. The oldest come first, so a new one never takes away what you read. A text that cannot get
    a yes comes last. One message with your yes stands on top, because you still have to send it."""
    emails = sorted(_drafts(conn, "d.status='ready' AND d.kind<>'reply' ORDER BY d.id LIMIT 30"), key=lambda d: bool(d["stop"]))
    asked = messages.asked(conn)
    mine = messages.listed(conn, me, "m.status='approved'", now=asked)[:1]
    to_read = sorted(messages.listed(conn, me, "m.status='ready'", now=asked), key=lambda t: (bool(t["stop"]), t["id"]))
    rows = [{"mail": None, "text": t} for t in mine] + [{"mail": d, "text": None} for d in emails] + [{"mail": None, "text": t} for t in to_read]
    n = messages.counts(conn)["waiting"] + db.scalar(conn, "SELECT count(*) FROM drafts WHERE status='ready' AND kind<>'reply'")
    shown = rows[: today.SHOWN]
    left = "/writer" if len(emails) > sum(bool(r["mail"]) for r in shown) else "/writer?show=messages"
    return shown, max(0, n - len(shown)), left


def home_now(request: Request) -> HTMLResponse:
    """The line "Happening now" on Home. The page asks for it every few seconds, so it only reads, like live_now."""
    state = request.app.state
    return HTMLResponse(state.templates.get_template("_now.html").render(now=live.home(state.jobs, state.watch)))


# Live. The page is a normal page. The small address below it is asked every 2 seconds, so it skips what the other pages do first: it
# compares no brand with the do-not-contact list, it opens no Keychain, and it writes nothing. The gate still stands in front of it.


@pages.get("/live")
def live_page(request: Request, conn: Conn):
    return _show(request, conn, "live.html", "Live", live=live.view(request.app.state.jobs, request.app.state.watch), problems=live.problems(conn))


def live_now(request: Request) -> HTMLResponse:
    state = request.app.state
    return HTMLResponse(state.templates.get_template("_live.html").render(live=live.view(state.jobs, state.watch)))


@pages.get("/scout")
def scout_page(request: Request, conn: Conn, show: Word = "all", q: Word = ""):
    found = [dict(b) for b in db.rows(conn, "SELECT * FROM brands ORDER BY name COLLATE NOCASE")]
    counts = {"all": len(found)} | {s: sum(b["status"] == s for b in found) for s in ("new", "good", "no", "stopped")}
    of_today = {b["id"] for b in found if b["created_at"][:10] == clock.today()}
    counts |= {"today": len(of_today), "close": len(close := near.waiting(conn)), "asks": len(open_asks := asks.waiting(conn))}
    show = show if show in counts else "all"
    word = q.strip().casefold()
    rows = [b for b in found if (show in ("all", b["status"]) or show == "today" and b["id"] in of_today or show == "close" and b["id"] in close or show == "asks" and b["id"] in open_asks) and word in f"{b['name']} {b['domain']} {b['category']} {b['city']}".casefold()]
    me, _ = _me()
    for b in rows:
        points, b["now"] = finder.moment(conn, b) if b["status"] in ("new", "good") else (0, [])
        b["points"] = points
    rows.sort(key=lambda b: -b["points"])  # a reason to write now comes first, and the others stay in the order of their names
    for b in rows[:200]:
        b["open"], b["size"] = scout.standing(conn, b, me), size.view(conn, b["id"], me)
        _results(conn, b)
    return _show(request, conn, "scout.html", "Brands", rows=rows[:200], more=max(0, len(rows) - 200), counts=counts, show=show, q=q,
                 left=finder.left(conn, me), aside=search.left_out(conn))


def _results(conn: sqlite3.Connection, b: dict[str, Any]) -> None:
    """What the list says about one brand: how it was found, what an AI thinks of the fit, and the first facts with their pages."""
    b["found"], b["opinion"] = search.of_brand(conn, b["id"]), scout.opinion(b["scout_say"])
    b["facts"] = db.rows(conn, "SELECT kind, text, source FROM facts WHERE brand_id=? AND active=1 AND kind NOT IN ('email','person') ORDER BY kind='title', id LIMIT 2", b["id"]) if b["status"] == "new" else []


@pages.get("/brands/{brand_id}")
def brand_page(request: Request, conn: Conn, brand_id: int, heard: Annotated[int, Query(alias="call", ge=0, le=2**63 - 1)] = 0):
    """`heard` is a finished call with this brand. Then the person of that call stands in the form, and only your button saves it."""
    b = dict(_brand(conn, brand_id))
    told = db.rows(conn, "SELECT * FROM facts WHERE brand_id=? AND active=1 ORDER BY id", brand_id)
    b["dead"] = sender.dead(conn, brand_id) if b["status"] == "stopped" else []
    return _show(
        request, conn, "brand.html", b["name"], b=b, heard=after.contact(conn, heard, brand_id) if heard else {}, open=scout.standing(conn, b), found=search.of_brand(conn, brand_id), drafts=_drafts(conn, "d.brand_id=? ORDER BY d.id DESC", brand_id),
        facts=[f for f in told if f["kind"] not in ("email", "person")], asides=[f for f in told if f["kind"] == "email" and f["text"] != b["contact_email"].lower()],
        people=[f for f in told if f["kind"] == "person" and not f["text"].startswith(f"{b['contact_name']}, ")],
        replies=db.rows(conn, "SELECT * FROM replies WHERE brand_id=? ORDER BY id DESC", brand_id),
        **_message_view(conn, b), size=size.view(conn, brand_id, _me()[0]), today=clock.today(), shut=never.last(conn, b), close=_close(conn, b), soon=messages.too_soon(conn, brand_id, "email"),
        questions=asks.open_for(conn, brand_id) if b["status"] in ("new", "good") else [],
    )  # fmt: skip


def _close(conn: sqlite3.Connection, b: dict[str, Any]) -> dict[str, str]:
    """The name on your list that is almost the same. A list that cannot be read is said on top of the page."""
    with contextlib.suppress(ValueError):
        return near.question(conn, b) if b["status"] in ("new", "good") else {}
    return {}


def _message_view(conn: sqlite3.Connection, b: dict[str, Any]) -> dict[str, Any]:
    (me, _), now = _me(), messages.asked(conn)
    return {"texts": messages.listed(conn, me, "m.brand_id=?", b["id"], now=now), "places": messages.places(conn, b, me, now),
            "book": messages.book_line(conn, b, me, now)}  # fmt: skip


def _messages_page(request: Request, conn: sqlite3.Connection, tabs: dict[str, int]) -> HTMLResponse:
    """All messages, and the brands that can get one now."""
    (me, _), now = _me(), messages.asked(conn)
    groups = [(k, label, messages.listed(conn, me, "m.status=?", k, now=now)) for k, label in messages.SHOWS.items()]
    can = [dict(b) | {"places": messages.places(conn, b, me, now)} for b in messages.can_write(conn)]
    return _show(request, conn, "messages.html", "Messages", stopped=db.note(conn, messages.STOPPED), groups=groups, can=can, show="messages", shows=SHOWS, counts=tabs)


@pages.get("/brands/{brand_id}/page")
def one_page(request: Request, conn: Conn, brand_id: int):
    """One page to read or print before you answer. It is only for you."""
    b, (me, _) = _brand(conn, brand_id), _me()
    return _show(request, conn, "one_page.html", b["name"], b=b, p=onepage.make(conn, brand_id, me))


@pages.get("/writer")
def writer_page(request: Request, conn: Conn, show: Word = "ready"):
    where = {"ready": "d.status='ready' AND d.kind<>'reply'", "approved": "d.status='approved'", "sent": "d.status='sent'",
             "aside": "d.status IN ('parked','rejected')", "blocked": "d.status='blocked'"}  # fmt: skip
    counts = {k: db.scalar(conn, f"SELECT count(*) FROM drafts d WHERE {w}") for k, w in where.items()}
    counts["messages"] = messages.counts(conn)["waiting"]
    if show == "messages":
        return _messages_page(request, conn, counts)
    show = show if show in where else "ready"
    can = [b for b in db.rows(conn, "SELECT * FROM brands WHERE status='good' ORDER BY name COLLATE NOCASE")
           if not db.one(conn, "SELECT 1 FROM drafts WHERE brand_id=? AND kind='first' AND status IN ('ready','approved','sent','parked')", b["id"])
           and not db.wrote_back(conn, b["id"])]  # fmt: skip
    me, _ = _me()
    free = [b for b in can if not size.waits(conn, b["id"], me)]
    return _show(request, conn, "writer.html", "Messages", boxes=ownwords.BOXES, rows=_drafts(conn, f"{where[show]} ORDER BY d.id DESC LIMIT 100"), show=show,
                 shows=SHOWS, counts=counts, can=free, look=len(can) - len(free))  # fmt: skip


@pages.get("/sender")
def sender_page(request: Request, conn: Conn):
    rows = _drafts(conn, "d.status='ready' AND d.kind<>'reply' ORDER BY d.kind<>'followup', d.id")
    good = [d for d in rows if not d["stop"]]
    return _show(request, conn, "sender.html", "Sender", mail=sender.overview(conn), rows=good[:MOST_AT_ONCE], more=max(0, len(good) - MOST_AT_ONCE),
                 bad=len(rows) - len(good))  # fmt: skip


def _auditor(
    request: Request, conn: sqlite3.Connection, text: str = "", result: dict[str, Any] | None = None, kind: str = "email", subject: str = "",
    brand: str = "", read: dict[str, Any] | None = None,
) -> HTMLResponse:  # fmt: skip
    found = db.rows(conn, "SELECT r.*, b.name AS brand, b.status FROM replies r JOIN brands b ON b.id=r.brand_id ORDER BY r.id DESC LIMIT 50")
    answers = _drafts(conn, "d.kind='reply' AND d.status='ready' ORDER BY d.id DESC LIMIT 200")
    listed = []
    for r in found:
        flags = replies.flags(conn, r)
        listed.append({
            **dict(r), "flags": flags, "shut": replies.shut(flags), "refused": any(f["name"] in replies.REFUSED and f["shut"] for f in flags),
            "listed": never.last(conn, {"id": r["brand_id"], "status": r["status"]}),
            "answers": sorted((d for d in answers if d["reply_id"] == r["id"]), key=lambda d: d["id"]), "type": replies.your_type(conn, r),
        })  # fmt: skip
    shown = {r["id"] for r in found}
    return _show(
        request, conn, "auditor.html", "Auditor", text=text, result=result, kind=kind, subject=subject, kinds=anytext.KINDS, clean=anytext.CLEAN, types=replies.TYPES, channels=replies.CHANNELS, brand=brand, read=read,
        brands=db.rows(conn, "SELECT id, name FROM brands ORDER BY name COLLATE NOCASE"),
        replies=listed, loose=auditor.loose(conn), answers=[d for d in answers if d["reply_id"] not in shown],
    )  # fmt: skip


@pages.get("/auditor")
def auditor_page(request: Request, conn: Conn):
    return _auditor(request, conn)


@pages.get("/meet")
def meet_page(request: Request, conn: Conn, brand: Annotated[int | None, Query(ge=1)] = None, kind: Word = "", over: Annotated[int, Query(ge=0)] = 0):
    """The assistant that joins a call comes first, then the helper next to a call. The brief, the notes and the options stand below them.
    `over` is a finished call to make notes of."""
    me, _ = _me()
    assistant = request.app.state.joiner
    joiner.tidy(conn, assistant)
    brands = db.rows(conn, "SELECT id, name FROM brands WHERE status<>'stopped' ORDER BY name COLLATE NOCASE")
    if brand:
        _brand(conn, brand)
    now, done = call.open_call(conn), call.finished(conn)
    last = next((c for c in done if c["id"] == over), done[0] if done and not done[0]["noted"] and not now else None)
    kind = next((k for k in (kind, last["kind"] if last else "") if k in me.meet.types), me.meet.first)
    setup = joiner.setup_view(conn, me)
    summed = last or (done[0] if done and setup["last"] and not now else None)  # the notes of the assistant are saved already, but a summary is not there yet
    note = call.note(conn, last, me) if last else {"title": "", "text": meet.note_page(me, kind)}
    return _show(
        request, conn, "meet.html", "Meet", brands=brands, picked=brand, kind=kind, kinds=[(k, profile.MEETS[k]) for k in me.meet.types],
        brief=meet.brief(conn, brand, me, kind, call.earlier(conn, brand)) if brand else "", note=note, last=last, sum=after.view(conn, summed) if summed else None, earlier=call.earlier(conn, now["brand_id"]) if now else [], done=done, hours=meet.hours(me),
        live=call.view(conn, now, me, request.app.state.helper.busy) if now else None, unread=bool(_unread(conn)),
        join=joiner.view(conn, now["id"], assistant) if now else None, setup=setup, goes_to=call.goes_to(True),
        about=meet.brief(conn, now["brand_id"], me, now["kind"]) if now and now["brand_id"] else "", teach=after.to_teach(conn, summed["id"], me) if summed else [],
        answers=_drafts(conn, "d.kind='reply' AND d.status='ready' ORDER BY d.id DESC LIMIT 20"),
    )  # fmt: skip


def meet_now(request: Request, call_id: Annotated[int, Query(alias="call", ge=1)]) -> HTMLResponse:
    """The parts of an open call that renew themselves. The page asks every 2 seconds, so this only reads, like live_now."""
    state = request.app.state
    with live.reading() as conn:
        now = call.open_call(conn)
        view = call.view(conn, now, live.settings(), state.helper.busy) if now and now["id"] == call_id else None
        join = joiner.view(conn, call_id, state.joiner) if view else None
    return HTMLResponse(state.templates.get_template("_call.html").render(live=view, join=join, form_token=state.form_token, whole=True))


@early.get("/meet/options")
def meet_options(request: Request, conn: Conn):
    me, _ = _me()
    view = meet.options_view(me)
    return _show(request, conn, "meet_options.html", "Meet options", was=onboard.shown(_taught_too(view)), **view)


def _taught_too(view: dict[str, Any]) -> dict[str, str]:
    """The Meet options that a question on Ask your Brain can change too, and so an AI agent."""
    return {k: v for k, v in view["now"].items() if k == "booking_link" or k.startswith("minutes_")}


@pages.get("/setup")
def setup_page(request: Request, conn: Conn):
    (me, _), brain, accounts = _me(), connect.view(conn, look=False), sender.overview(conn)["accounts"]
    return _show(
        request, conn, "setup.html", "Settings", sharing=share.status(), terms=terms.accepted(conn), shared=share.SHARED, never_shared=share.NEVER, steps=_setup_steps(me, accounts, brain), example=profile.EXAMPLE, brain=brain, accounts=accounts,
        label=onboard.COMPANY, was=onboard.shown(onboard.company(me)),
        round=daily.view(conn), backups=backup.view(conn), never=_listed(), days=DAYS, folder=str(paths.home()), most_each=profile.MOST_EACH, ways=list(profile.SIZE_WAYS.items()), fits=size.limits(me),
    )  # fmt: skip


@pages.get("/checks")
def checks_page(request: Request, conn: Conn):
    return _show(request, conn, "checks.html", "Is everything all right?", checks=checks.run())


@pages.get("/do/check-text", include_in_schema=False)
def after_check():
    return RedirectResponse("/auditor", 302)


@pages.get("/do/answer", include_in_schema=False)
def after_answer():
    return RedirectResponse("/ask", 302)


def health(request: Request) -> JSONResponse:
    """Who answers here. `in_call` stands there only while the assistant is in a call, so the window can ask before it ends that call."""
    return JSONResponse({"app": NAME, "version": VERSION} | ({"in_call": True} if request.app.state.joiner.running else {}))


def busy(request: Request) -> JSONResponse:
    """What works now, and how many brands there are, so the list can grow while you look at it. It only reads."""
    label, brands = request.app.state.jobs.label, 0
    if label:
        with contextlib.suppress(sqlite3.Error), live.reading() as conn:
            brands = db.scalar(conn, "SELECT count(*) FROM brands")
    return JSONResponse({"working": label, "brands": brands})


# Actions: Settings -----------------------------------------------------------------------------------------------------


@doing.post("/motion")
def motion(request: Request, conn: Conn, on: Text = "") -> RedirectResponse:
    """Lets the pages move, or keeps them still. It changes only the look."""
    db.note(conn, "motion", "" if on == "yes" else "off")
    return back(request, "The pages move a little again." if on == "yes" else "The pages stand still now.")


@doing.post("/card/close", response_model=None)
def close_card(request: Request, conn: Conn) -> RedirectResponse | JSONResponse:
    """Puts the card about Perimystic on Home away until tomorrow. The day stands in the database, because the window of the Mac app forgets everything
    that a page remembers (localStorage) when it closes."""
    db.note(conn, AD_CLOSED, clock.today())
    return JSONResponse({"ok": True}) if "application/json" in request.headers.get("accept", "") else RedirectResponse("/", 303)


@doing.post("/profile")
def save_profile(
    request: Request, conn: Conn, brand_name: LongText = "", owner_name: LongText = "", website: LongText = "", sells: LongText = "",
    offer: LongText = "", target_client: LongText = "", skip_clients: LongText = "", voice: LongText = "", proof: LongText = "",
    rules_text: LongText = "", call_to_action: LongText = "", sign_off: LongText = "",
    price_words: LongText = "", banned_words: LongText = "", words_min: Text = "50", words_max: Text = "130", was: Text = "",
):  # fmt: skip
    """Only what you changed on the page is saved. So an answer that an AI agent saved while the page was open stays."""
    typed = {
        "brand_name": brand_name, "owner_name": owner_name, "website": website, "sells": sells, "offer": offer,
        "target_client": target_client, "skip_clients": skip_clients, "voice": voice,
        "proof": proof, "rules": rules_text, "call_to_action": call_to_action, "sign_off": sign_off, "price_words": price_words,
        "banned_words": banned_words, "words_min": words_min, "words_max": words_max,
    }  # fmt: skip
    typed, both = onboard.yours(typed, was, onboard.company(_me()[0]))

    def work() -> str | tuple[str, str]:
        if both:
            names = ", ".join(onboard.COMPANY[k] for k in both)
            raise ValueError(f"Changed while this page was open: {names}. So nothing was saved. Your own words still stand in the form. What is "
                             "saved now stands on the page Ask your Brain. To keep your words, save again.")  # fmt: skip
        for name, value in typed.items():
            onboard.fits(name, value)
        before, _ = _me()
        me = onboard.change(**typed | ({"website": onboard.site(website)} if "website" in typed else {}))
        onboard.changed(conn, before)
        if wrong := onboard.trouble(me):
            return f"Saved, but a simple email with these answers cannot get a yes. {wrong}", "bad"
        return f"Saved. Still open: {', '.join(me.missing())}." if me.missing() else f"Saved. The Brain now works for {me.brand_name}."

    return tried(request, work, keep=typed)


@doing.post("/sending")
def save_sending(
    request: Request, opens: Text = "", closes: Text = "", daily_total: Text = "", followups: Text = "",
    weekday: Annotated[list[str] | None, Form()] = None,
):  # fmt: skip
    def work() -> str:
        days = [x for x in re.split(r"[,\s]+", followups.strip()) if x]
        onboard.change(opens=opens, closes=closes, daily_total=daily_total, weekdays=weekday or [], followup_days=days)
        return "The sending rules are saved."

    return tried(request, work)


@doing.post("/daily")
def save_daily(request: Request, conn: Conn, work: Text = "", hour: Text = "", claude: Text = "", helper: Text = ""):
    """What the app may do each day by itself. Two switches: the daily round, and the helper that works while the app is closed."""

    def said() -> str:
        if helper and not work:
            raise ValueError("The helper only does the daily work. Tick Work every day by itself too.")
        daily.switch(conn, bool(work), hour, bool(claude))
        if bool(helper) != login.on(conn):
            login.switch(conn, bool(helper))
        if not work:
            return "Saved. The app looks for clients only when you press the button."
        return f"Saved. The next daily round is {daily.next_round(conn)}." + (" The helper also works while this window is closed." if helper else "")

    return tried(request, said)


@doing.post("/daily/stop")
def stop_daily(request: Request):
    """Ends only the daily round of today. The switch stays as it is."""

    def work() -> str:
        if not daily.works():
            raise ValueError("The daily round does not run now.")
        daily.halt()
        return "The daily round ends after the brand or text it works on now. What is done stays."

    return tried(request, work)


@doing.post("/backup")
def make_backup(request: Request, conn: Conn):
    def work() -> str:
        try:
            made = backup.make(conn)
        except (OSError, sqlite3.Error) as exc:
            log.exception("The backup did not work")
            raise ValueError("The backup did not work. See app.log in the logs folder.") from exc
        db.note(conn, "backup_day", clock.today())
        db.note(conn, "backup_bad", "")
        return f"The backup is made and checked: {made.name}."

    return tried(request, work)


@doing.post("/account")
def save_account(request: Request, address: Text = "", limit: Text = "10"):
    """A new account, or a new limit for one that is on the list."""

    def work() -> str:
        name = address.strip().lower()
        accounts = [asdict(a) for a in profile.load().accounts]
        known = next((a for a in accounts if a["address"] == name), None)
        if known:
            known["daily_limit"] = limit
        else:
            accounts.append({"address": name, "daily_limit": limit})
        onboard.change(accounts=accounts)
        return f"{name} is saved with at most {int(limit)} emails a day."

    return tried(request, work)


@doing.post("/account/remove")
def remove_account(request: Request, address: Text = ""):
    def work() -> str:
        onboard.change(accounts=[asdict(a) for a in profile.load().accounts if a.address != address])
        return f"{address} is off the list. Its app password stays in the Keychain. Remove it at Google when you do not need it any more."

    return tried(request, work)


@doing.post("/account/password")
def account_password(request: Request, address: Text = "", password: Text = ""):
    """The password goes from the form into the Keychain. It is never kept, logged or shown."""

    def work() -> str:
        sender.save_password(address, password)
        return f"The app password for {address} is saved in the Keychain. Now press Test."

    return tried(request, work)


@doing.post("/account/test")
def account_test(request: Request, conn: Conn, address: Text = ""):
    def work() -> str:
        done = sender.test_account(address, conn=conn)
        if not done["ok"]:
            raise ValueError(f"{address} does not work now. {done['say']}")
        return f"{address} works. {done['say']}"

    return tried(request, work)


def _service(name: str) -> dict[str, Any]:
    found = lanes.plan()["providers"].get(name)
    if not found:
        raise ValueError("This service is not on the list.")
    return found


@doing.post("/ai-key")
def ai_key(request: Request, name: Text = "", key: Text = "", account: Text = ""):
    def work() -> str:
        service, pick = _service(name), choice.load()
        n = keys.save(service, key, account)
        lanes.forget(name, n)
        said = f"{service['label']} key{f' {n}' if n > 1 else ''} saved in the Keychain. Now press Test."
        if pick.uses_keys:
            return said
        return f"{said} It is not used now, because " + (f"you picked {choice.WAYS[pick.way]} only." if pick.way else "the app cannot read what you picked.")

    return tried(request, work)


@doing.post("/ai-key/remove")
def ai_key_remove(request: Request, name: Text = "", n: Nth = 1):
    def work() -> str:
        service = _service(name)
        which = f" {n}" if len(keys.slots(service)) > 1 else ""
        keys.remove(service, n)
        lanes.forget(name, n)
        return f"The {service['label']} key{which} is gone from the Keychain. Delete it on the website of {service['label']} too."

    return tried(request, work)


@doing.post("/ai-test")
def ai_test(request: Request, name: Text = "", n: Nth = 1):
    def work() -> str:
        service = _service(name)
        if n not in (there := keys.slots(service)):
            raise ValueError(f"{service['label']} has no key {n}." if there else f"{service['label']} has no key yet.")
        done, called = lanes.test(name, n), f"{service['label']} key {n}" if len(there) > 1 else service["label"]
        if not done["ok"]:
            raise ValueError(f"{called}: {done['say']}")
        return f"{called} works."

    return tried(request, work)


@doing.post("/never")
def add_never(request: Request, conn: Conn, brand: Text = "", instagram: Text = "", domain: Text = "", email: Text = "", person: Text = "", reason: Text = ""):
    typed = {"brand": brand, "instagram": instagram, "domain": domain, "email": email, "person": person, "reason": reason}

    def work() -> str:
        n = onboard.add_never(conn, **typed)
        return f"Saved on the do-not-contact list. {n} waiting text{' was' if n == 1 else 's were'} stopped."

    return tried(request, work, keep=typed)


@doing.post("/never/nobody")
def nobody(request: Request, conn: Conn):
    """You say that the empty do-not-contact list is right. The page Ask Brain asks the same."""
    return tried(request, lambda: f"{teach.take(conn, 'contact', None)} You can add somebody at any time in Settings.")


@doing.post("/never/remove")
def never_remove(request: Request, brand: Text = "", instagram: Text = "", domain: Text = "", email: Text = "", person: Text = "", reason: Text = ""):
    def work() -> str:
        onboard.drop_never({"brand": brand, "instagram": instagram, "domain": domain, "email": email, "person": person, "reason": reason})
        return "Off the list. Brands and texts that were stopped stay stopped until you change them yourself."

    return tried(request, work)


# Actions: Scout --------------------------------------------------------------------------------------------------------


@doing.post("/brand")
def add_brand(
    request: Request, conn: Conn, name: Text = "", website: Text = "", instagram: Text = "", category: Text = "", city: Text = "",
    contact_name: Text = "", contact_role: Text = "", contact_email: Text = "", notes: Text = "",
):  # fmt: skip
    typed = {
        "name": name, "website": website, "instagram": instagram, "category": category, "city": city, "contact_name": contact_name,
        "contact_role": contact_role, "contact_email": contact_email, "notes": notes,
    }  # fmt: skip

    def work() -> str:
        scout.add_brand(conn, **typed)
        return f"{name.strip()} is on your list.{_read_on(request, conn)}"

    return tried(request, work, keep=typed)


def _read_on(request: Request, conn: sqlite3.Connection) -> str:
    """Brands that you just added get their first look at once. When the app is busy, the next round takes them."""
    if not finder.alone() or not finder.unread(conn):
        return ""
    jobs = request.app.state.jobs
    if jobs.start("Reading the websites of your new brands", lambda c: finder.read_new(c, jobs.tell), "Scout", parts=True):
        return " The app reads the website now." if len(finder.unread(conn)) == 1 else " The app reads the websites now."
    return " The app is busy now. It reads the website in its next round, or when you press Start finding clients."


@doing.post("/brands")
def paste_brands(request: Request, conn: Conn, text: LongText = ""):
    """Many names or websites, one on each line. The lines that were not added stay in the box, each with its reason."""
    try:
        done = finder.paste(conn, text)
    except ValueError as exc:
        return back(request, str(exc), kind="bad", to="/scout", kept={"form": "/do/brands", "text": text[:20_000]})
    n, bad, called = len(done["added"]), done["skipped"], done["guessed"]
    said = f"{n} brand{' is' if n == 1 else 's are'} new on your list." if n else "Nothing was added."
    if called:
        said += f" {'This name comes' if len(called) == 1 else 'These names come'} from the website: {', '.join(called[:8])}{' and more' if len(called) > 8 else ''}."
    said += _read_on(request, conn) if n else ""
    if not bad:
        return back(request, said, to="/scout")
    said += f" {len(bad)} line{' was' if len(bad) == 1 else 's were'} not added. You see why below."
    kept = {"form": "/do/brands", "text": "\n".join(x["text"] for x in bad)[:20_000], "skipped": bad}
    return back(request, said, kind="ok" if n else "bad", to="/scout", kept=kept)


@doing.post("/find")
def find(request: Request, conn: Conn):
    """Start finding clients: looks for new companies on the internet, reads their websites and writes to the good ones. It says no yes and sends nothing."""
    jobs, (me, broken) = request.app.state.jobs, _me()
    if broken or request.state.never_problem:
        return back(request, broken or request.state.never_problem, kind="bad", to="/")
    left = finder.left(conn, me)
    if not (left["read"] or left["write"] or left["search"]):
        return back(request, finder.NOTHING, kind="bad", to="/scout")
    if not jobs.label and daily.taken():
        return back(request, "The helper does the daily work right now, and this is the same work. Try again in some minutes.", kind="bad", to="/")
    here = "/scout" if urlsplit(request.headers.get("referer", "")).path == "/scout" else "/"
    if jobs.start("Looking for new clients", lambda c: finder.run(c, jobs.tell), "Scout", parts=True):
        return back(request, "The app looks for clients now. You see here what it does. You can go on with other things.", to=here)
    return back(request, f"The app is still busy: {live.doing(jobs.label)}. Try again in a moment.", kind="bad", to="/")


@doing.post("/import")
def import_brands(request: Request, conn: Conn, text: LongText = ""):
    def work() -> str:
        done = scout.import_csv(conn, text)
        said = f"{done['added']} brands added."
        if done["skipped"]:
            said += " Not added: " + " ".join(f"Line {s['line']} ({s['name'] or 'no name'}): {s['why']}" for s in done["skipped"][:8])
        return said + (_read_on(request, conn) if done["added"] else "")

    return tried(request, work, keep={"text": text[:20_000]})


@doing.post("/brands/{brand_id}/contact")
def contact(request: Request, conn: Conn, brand_id: int, contact_name: Text = "", contact_role: Text = "", contact_email: Text = ""):
    def work() -> str:
        b, mail = _brand(conn, brand_id), contact_email.strip()
        if mail and not profile.ADDRESS.fullmatch(mail):
            raise ValueError("This is not written like an email address.")
        # Taking data away is always allowed. Only something new is checked.
        new = any(v and v != b[k] for k, v in (("contact_name", contact_name.strip()), ("contact_role", contact_role.strip()), ("contact_email", mail)))
        if new and (who := exclusions.hit(dict(b) | {"contact_name": contact_name, "contact_email": mail}, mail)):
            raise ValueError(f"This is on your do-not-contact list ({who}). Nothing was saved.")
        if re.search(r"[\r\n<>]", contact_name):
            raise ValueError("The name must be one short line.")
        if mail and (who := scout.mail_of(conn, mail, brand_id)):
            raise ValueError(f"This email is already on your list for {who}. Nothing was saved.")
        if mail and mail != b["contact_email"] and (bad := mailcheck.look(conn, mail, now=True)):
            raise ValueError(f"{bad} Nothing was saved.")
        conn.execute("UPDATE brands SET contact_name=?, contact_role=?, contact_email=?, contact_source=? WHERE id=?",
                     (contact_name.strip(), contact_role.strip(), mail, b["contact_source"] if mail == b["contact_email"] else scout.YOU, brand_id))  # fmt: skip
        if new:
            db.note(conn, f"no_person:{brand_id}", "")
        n = approval.readdress(conn, brand_id, mail) if mail else 0
        said = f"Saved. {n} email{' that waits has' if n == 1 else 's that wait have'} the new address now. Read {'it' if n == 1 else 'them'} again and say yes." if n else "Saved."
        old = mail and approval.older(conn, brand_id, mail)
        return f"{said} A follow-up still has the old address. Say no to it, or save the old address again." if old else said

    return tried(request, work)


@doing.post("/brands/{brand_id}/person")
def use_person(request: Request, conn: Conn, brand_id: int, fact: Text = ""):
    def work() -> str:
        _brand(conn, brand_id)
        return f"{scout.use_person(conn, brand_id, int(fact) if fact.isdigit() else 0)} is saved as the person to write to."

    return tried(request, work)


def _spaced(said: str) -> str:
    return f" {said}" if said else ""


@doing.post("/brands/{brand_id}/forget")
def forget(request: Request, conn: Conn, brand_id: int):
    """Somebody asked you to delete what you know about them. Scout does it, or says in plain words why it cannot be done now."""
    _brand(conn, brand_id)

    def work() -> str:
        scout.forget_person(conn, brand_id)
        copy = " Usage was shared, so Perimystic has or may have a copy of the name and the contact. Ask Perimystic to delete that too."
        return "The name, role, email and LinkedIn name of this person are deleted, with their replies, the calls with this brand, the facts that name them, and the emails and " \
               "messages that did not leave. Emails that left stay. Of a message that had your yes or that you sent, at most the day stays. Look at the notes too." \
               + (copy if share.forget(brand_id) else "") + _spaced(backup.renew(conn))

    return tried(request, work)


@doing.post("/brands/{brand_id}/fact")
def fact(request: Request, conn: Conn, brand_id: int, text: Text = ""):
    _brand(conn, brand_id)
    return tried(request, lambda: "Saved." if scout.add_fact(conn, brand_id, text) else "Saved.", keep={"text": text})


@doing.post("/facts/{fact_id}/remove")
def fact_gone(request: Request, conn: Conn, fact_id: int):
    def work() -> str:
        scout.remove_fact(conn, fact_id)
        return "This fact is not used any more."

    return tried(request, work)


@doing.post("/brands/{brand_id}/decide")
def decide(request: Request, conn: Conn, brand_id: int, status: Text = ""):
    def work() -> str:
        name = _brand(conn, brand_id)["name"]
        scout.decide(conn, brand_id, status)
        return {"good": f"{name} is marked as a good fit.{_write_on(request, conn, brand_id)}", "no": f"{name} is not a fit.", "stopped": f"{name} is stopped and on your do-not-contact list. No email goes there."}.get(status, "Saved.")

    return tried(request, work)


@doing.post("/brands/{brand_id}/near")
def close_name(request: Request, conn: Conn, brand_id: int, candidate: LongText = "", same: Text = ""):
    """Your answer to: is this the same company as one on your do-not-contact list?"""
    def work() -> str:
        b = _brand(conn, brand_id)
        asked = near.question(conn, b)
        if not asked or asked["candidate"] != candidate or same not in ("yes", "no"):
            raise ValueError("Your list changed since you opened the page. Look again.")
        if same == "no":
            near.another(conn, brand_id, candidate)
            return f"Saved. {b['name']} is another company."
        never.shut_out(conn, brand_id, "same")
        return f"{b['name']} is on your do-not-contact list now. No email goes there."

    return tried(request, work)


@doing.post("/brands/{brand_id}/answer")
def answer_scout(request: Request, conn: Conn, brand_id: int, question: Text = "", yes: Text = ""):
    """Your answer to a question of Scout about this company. No command does this."""
    def work() -> str:
        if yes not in ("yes", "no"):
            raise ValueError("Press one of the two buttons.")
        said = asks.answer(conn, brand_id, int(question) if question.isdigit() else 0, yes == "yes")
        return said + (_read_on(request, conn) if yes == "yes" else "")

    return tried(request, work)


@doing.post("/brands/{brand_id}/soon")
def go_on(request: Request, conn: Conn, brand_id: int, channel: Text = ""):
    """Your own click: write to them now, also a few days after the last text."""
    def work() -> str:
        name = _brand(conn, brand_id)["name"]
        messages.go_on(conn, brand_id, channel)
        return f"Noted. You can go on with {name} now."

    return tried(request, work)


@doing.post("/messages/stop")
def stop_messages(request: Request, conn: Conn, on: Text = ""):
    def work() -> str:
        messages.stop_all(conn, on == "yes")
        return "All messages are stopped. Nothing is written and nothing can be copied." if on == "yes" else "Messages are open again."

    return tried(request, work)


@doing.post("/own-words")
def own_words(request: Request, conn: Conn, own_subject: LongText = "", own_email: LongText = "", own_followup: LongText = "", own_last: LongText = "",
              own_message: LongText = "", messages_per_day: Text = "", was: Text = ""):  # fmt: skip
    """Your own texts for the emails and the messages. Each one is tried with an invented shop before it is saved."""
    typed = {"own_subject": own_subject, "own_email": own_email, "own_followup": own_followup, "own_last": own_last, "own_message": own_message}
    typed = {k: v.replace("\r\n", "\n").strip() for k, v in typed.items()}

    def work() -> str:
        me = profile.load()
        if any(typed.values()) and (missing := me.missing()):
            raise ValueError(f"Set up is not finished: {', '.join(missing)}. Do that first.")
        if bad := [x for k, v in typed.items() if (x := ownwords.problem(k, v, me))]:
            raise ValueError(f"{' '.join(bad)} Nothing was saved.")
        onboard.change(**typed, messages_per_day=messages_per_day)
        n = sum(map(bool, typed.values()))
        return f"Saved. The app uses your {'own words' if n else 'answers'} for the next texts. Texts that wait now stay as they are."

    return tried(request, work, keep=typed | {"messages_per_day": messages_per_day})


@doing.post("/brands/{brand_id}/take-back")
def take_back(request: Request, conn: Conn, brand_id: int):
    """It was not a no. Only this button in the app takes a company off the list again. No command does."""
    def work() -> str:
        name = _brand(conn, brand_id)["name"]
        never.take_back(conn, brand_id)
        return f"{name} is off your do-not-contact list. Emails and messages that were stopped stay stopped."

    return tried(request, work)


def _write_on(request: Request, conn: sqlite3.Connection, brand_id: int) -> str:
    """A good fit gets its first email at once, for your yes or no. When something is missing, nothing starts."""
    me, broken = _me()
    if not finder.alone() or broken or me.missing() or brand_id not in {b["id"] for b in finder.good(conn, me)[0]}:
        return ""
    name = _brand(conn, brand_id)["name"]
    if request.app.state.jobs.start(f"Writer writes to {name}", lambda c: finder.write_one(c, brand_id), "Writer"):
        return " The app writes the first email now."
    return " The app is busy now. It writes the first email in its next round, or when you press Start finding clients."


def _job(request: Request, label: str, work: Callable[[sqlite3.Connection], str], who: str, brand: str = "") -> RedirectResponse:
    if request.app.state.jobs.start(label, work, who, brand=brand):
        return back(request, f"{label}. The page renews itself when it is done.")
    return back(request, f"The Brain is still busy: {request.app.state.jobs.label}. Try again in a moment.", kind="bad")


@doing.post("/brands/{brand_id}/look")
def look(request: Request, conn: Conn, brand_id: int):
    name = _brand(conn, brand_id)["name"]
    return _job(request, f"Scout reads the website of {name}", lambda c: f"{name}: {scout.look(c, brand_id)['say']}", "Scout", name)


# Actions: Writer and Auditor -------------------------------------------------------------------------------------------


@doing.post("/brands/{brand_id}/write")
def write(request: Request, conn: Conn, brand_id: int):
    b = _brand(conn, brand_id)
    if missing := scout.standing(conn, dict(b)):
        return back(request, " ".join(missing), kind="bad")

    def work(c: sqlite3.Connection) -> str:
        writer.write_first(c, brand_id)
        return f"A first email for {b['name']} waits for your yes or no."

    return _job(request, f"Writer writes to {b['name']}", work, "Writer", b["name"])


@doing.post("/drafts/{draft_id}/edit")
def edit(request: Request, conn: Conn, draft_id: int, subject: Text = "", body: LongText = ""):
    def work() -> str:
        if len(body) > onboard.MOST_EMAIL:
            raise ValueError(f"This is too long for an email. Use at most {onboard.MOST_EMAIL} letters.")
        approval.edit(conn, draft_id, subject, body)
        said = "Saved. The new text needs a new yes."
        if db.scalar(conn, "SELECT kind FROM drafts WHERE id=?", draft_id) == "reply":
            return said
        if request.app.state.jobs.start("The Auditor reads the new words", lambda c: _audit(c, draft_id), "Auditor"):
            return f"{said} The Auditor reads it now. Wait for it before your yes."
        return f"{said} The Brain is busy, so the Auditor has not read it. Press Ask the Auditor in a moment."

    return tried(request, work, keep={"id": draft_id, "subject": subject, "body": body})


@doing.post("/drafts/{draft_id}/move")
def move(request: Request, conn: Conn, draft_id: int, to: Text = ""):
    said = {"ready": "It waits for your yes again.", "parked": "Put aside.", "rejected": "You said no. It will not be sent."}

    def work() -> str:
        approval.move(conn, draft_id, to)
        return said[to]

    return tried(request, work)


def _audit(conn: sqlite3.Connection, draft_id: int) -> str:
    done = auditor.audit(conn, draft_id)
    if not done["ok"]:
        return "The Auditor found something. Open the text to see it."
    return "The Auditor found nothing wrong." if done["ai"] else "The Auditor found nothing wrong in the fixed rules. No AI read the text."


@doing.post("/drafts/{draft_id}/audit")
def audit(request: Request, conn: Conn, draft_id: int):
    return _job(request, "The Auditor reads the text", lambda c: _audit(c, draft_id), "Auditor")


@doing.post("/check-text")
def check_text(request: Request, conn: Conn, text: LongText = "", kind: Text = "email", subject: Text = "", brand: Text = "", ai: Text = ""):
    """With `ai` an AI reads a whole email too, next to the facts about the brand. The page waits for it, and nothing is saved."""
    text, kind = text.replace("\r\n", "\n").strip(), kind if kind in anytext.KINDS else "email"
    me, broken = _me()
    if len(text) + len(subject) > onboard.MOST_EMAIL:
        result = {"kind": kind, "stop": [f"This is too long to check. Use at most {onboard.MOST_EMAIL} letters."], "rows": []}
    elif not text:
        result = {"kind": kind, "stop": ["Paste a text first."], "rows": []}
    else:
        result = anytext.check(text, kind, me, subject=subject, broken=broken)
    read = None
    if ai and not result["stop"]:
        if kind != "email" or not _is_id(brand) or not db.one(conn, "SELECT 1 FROM brands WHERE id=?", int(brand)):
            result["stop"] = ["An AI can read only a whole email. Pick An email and the brand that it is for."]
        else:
            found = auditor.read_pasted(conn, int(brand), subject, text, me)
            bad = found and (found["unsupported"] or found["too_generic"] or found["broken_rules"] or found["injection_suspected"])
            read = {"ai": found, "found": bool(bad), "old": False, "same": False, "unread": False}
    return _auditor(request, conn, text, result, kind, subject, brand, read)


def _reply_of(request: Request, conn: sqlite3.Connection, brand: str, name: str, text: str, channel: str) -> str:
    """Saves a reply for its company, and all that follows from it. A reply that waited without a company comes here too."""
    if brand:
        _brand(conn, int(brand))
    to, before = int(brand) if brand else scout.add_brand(conn, name=name), db.scalar(conn, "SELECT count(*) FROM replies")
    n = auditor.add_reply(conn, to, text.replace("\r\n", "\n").strip(), channel)
    said = f"Saved. No more emails go to {'this brand' if brand else name.strip()} by themselves."
    listed = never.last(conn, _brand(conn, to))
    if listed and listed["reply"] == n:
        return f"Saved. {listed['say']}, so this brand is on your do-not-contact list now." + (" If this was not a no, take it back below." if listed["undo"] else "")
    if db.scalar(conn, "SELECT count(*) FROM replies") == before:
        said = "You saved this reply before, so it stands here one time. No more emails go to this brand by themselves."
    if n not in {r["id"] for r in agent.open_replies(conn)[0]} or _me()[0].missing() or approval.to_read(conn):
        return said  # the page says why there is no draft
    if request.app.state.jobs.start("Writer drafts answers", lambda c: _draft_answers(c, n), "Writer"):
        return f"{said} The app drafts an answer now. You read it, change it, and send it yourself."
    return f"{said} The app is busy, so press Draft an answer in a moment."


@doing.post("/reply")
def reply(request: Request, conn: Conn, brand: Text = "", text: LongText = "", name: Text = "", channel: Text = "email", unknown: Text = ""):
    """`name` is a company that is not on your list yet. It is added, so its reply has a place. With `unknown` the reply waits without a company."""

    def work() -> str | tuple[str, str]:
        if unknown and (brand or name.strip()):
            raise ValueError("You picked a company, and you also said that you do not know it. Do only one of the two.")
        if not unknown and not _is_id(brand) and (brand or not name.strip()) or not text.strip():
            raise ValueError("Paste what they wrote first." if unknown else "Pick the brand and paste what they wrote.")
        if channel not in replies.CHANNELS:
            raise ValueError("Pick where they answered.")
        return _keep_loose(conn, text, channel) if unknown else _reply_of(request, conn, brand, name, text, channel)

    return tried(request, work, keep={"brand": brand, "text": text, "name": name, "channel": channel, "unknown": unknown})


def _keep_loose(conn: sqlite3.Connection, text: str, channel: str) -> str | tuple[str, str]:
    said = "Saved without a company." if auditor.add_loose(conn, text, channel)[1] else \
           "The same words wait here already, so they stand here one time. Did another company write them too? Then choose the company of the first one, and paste them again."
    if no := auditor.refusal(conn, text):
        return f"{said} {no['why']} Nothing is stopped yet. Choose the company below now.", "bad"
    return f"{said} Nothing is stopped yet. Choose the company below as soon as you know it."


@doing.post("/loose/{loose_id}/give")
def give_loose(request: Request, conn: Conn, loose_id: int, brand: Text = "", name: Text = ""):
    """You know now which company wrote it. From here on it is a reply like every other one."""

    def work() -> str:
        r = auditor.loose_one(conn, loose_id)
        if not _is_id(brand) and (brand or not name.strip()):
            raise ValueError("Pick the company, or write its name. Nothing is stopped yet.")
        said = _reply_of(request, conn, brand, name, r["text"], r["channel"])
        auditor.drop_loose(conn, loose_id)  # only now, so no trouble in between loses it
        return said

    return tried(request, work, keep={"brand": brand, "name": name})


@doing.post("/loose/{loose_id}/delete")
def delete_loose(request: Request, conn: Conn, loose_id: int):
    def work() -> str:
        auditor.loose_one(conn, loose_id)
        auditor.drop_loose(conn, loose_id)
        return f"The reply is deleted. It stopped nothing.{_spaced(backup.renew(conn))}"

    return tried(request, work)


def _draft_answers(conn: sqlite3.Connection, reply_id: int) -> str:
    try:
        n = len(writer.draft_options(conn, reply_id))
    except writer.NoDraft as no:  # nothing is broken, so it is no problem of the Writer
        return str(no)
    return "An answer is drafted. Read it, change it, and send it yourself." if n == 1 else f"{n} answers are drafted. Pick one, change it, and send it yourself."


@doing.post("/replies/{reply_id}/answer")
def answer_reply(request: Request, conn: Conn, reply_id: int):
    return _job(request, "Writer drafts answers", lambda c: _draft_answers(c, reply_id), "Writer")


@doing.post("/replies/{reply_id}/done")
def reply_done(request: Request, conn: Conn, reply_id: int, go: Text = "yes"):
    """You answered it yourself, or it needs no answer. A new message of the same brand is open again by itself."""

    def work() -> str:
        if not conn.execute("UPDATE replies SET done_at=? WHERE id=?", (clock.iso() if go == "yes" else "", reply_id)).rowcount:
            raise ValueError("This reply is gone.")
        return "Good. This reply does not wait any more." if go == "yes" else "This reply waits for you again."

    return tried(request, work)


@doing.post("/replies/{reply_id}/type")
def reply_type(request: Request, conn: Conn, reply_id: int, kind: Text = ""):
    """The app sorted a reply wrong. You say what it is. No command of an AI agent does this."""
    return tried(request, lambda: auditor.settle(conn, reply_id, kind))


@doing.post("/problems/{step_id}/hide")
def hide_problem(request: Request, conn: Conn, step_id: int):
    def work() -> str:
        live.hide(conn, step_id)
        return "Hidden."

    return tried(request, work)


# Actions: messages, size and followers -----------------------------------------------------------------------------------


@doing.post("/brands/{brand_id}/names")
def save_names(request: Request, conn: Conn, brand_id: int, instagram: Text = "", linkedin: Text = ""):
    """The names that you need to find the person yourself. The app opens none of them."""
    _brand(conn, brand_id)

    def work() -> str:
        messages.save_names(conn, brand_id, instagram, linkedin)
        return "Saved. A message for an old name needs a new yes."

    return tried(request, work, keep={"instagram": instagram, "linkedin": linkedin})


@doing.post("/brands/{brand_id}/message")
def write_message(request: Request, conn: Conn, brand_id: int, channel: Text = "", again: Text = ""):
    b = _brand(conn, brand_id)
    try:
        messages.ready_to_write(conn, brand_id, channel, bool(again))
    except ValueError as exc:
        return back(request, str(exc), kind="bad")

    def work(c: sqlite3.Connection) -> str:
        messages.write(c, brand_id, channel, again=bool(again))
        return f"A message for {b['name']} on {messages.CHANNELS[channel]} waits for your yes or no."

    return _job(request, f"Writer writes a message to {b['name']}", work, "Writer", b["name"])


@doing.post("/messages/{message_id}/edit")
def edit_message(request: Request, conn: Conn, message_id: int, body: LongText = ""):
    def work() -> str:
        messages.edit(conn, message_id, body)
        return "Saved. The new text needs a new yes."

    return tried(request, work, keep={"message": message_id, "words": body[:20_000]})


@doing.post("/messages/{message_id}/move")
def move_message(request: Request, conn: Conn, message_id: int, to: Text = ""):
    def work() -> str:
        messages.move(conn, message_id, to)
        return {"ready": "It waits for your yes again.", "rejected": "You said no."}[to]

    return tried(request, work)


@doing.post("/messages/{message_id}/yes")
def yes_message(request: Request, conn: Conn, message_id: int, mark: Text = ""):
    """A yes for the exact message that stood on the page. Nothing is sent by it."""

    def work() -> str:
        messages.approve(conn, message_id, mark)
        return "You said yes to this exact text. Now copy it and send it yourself. Then press I sent it myself."

    return tried(request, work)


@doing.post("/messages/{message_id}/sent")
def sent_message(request: Request, conn: Conn, message_id: int, mark: Text = ""):
    def work() -> str:
        messages.sent(conn, message_id, mark)
        return "Noted. This brand gets no second message here, unless you start one."

    return tried(request, work)


@doing.post("/brands/{brand_id}/size")
def save_size(request: Request, conn: Conn, brand_id: int, evidence: Text = "", amount: Text = "", currency: Text = "", source: Text = ""):
    _brand(conn, brand_id)

    def work() -> str:
        size.by_hand(conn, brand_id, evidence=evidence, amount=amount, money=currency, source=source)
        return "The yearly revenue is saved."

    return tried(request, work, keep={"evidence": evidence, "amount": amount, "currency": currency, "source": source})


@doing.post("/brands/{brand_id}/size/remove")
def size_gone(request: Request, conn: Conn, brand_id: int):
    def work() -> str:
        size.remove(conn, brand_id)
        return "Deleted. Scout does not bring this sentence back."

    return tried(request, work)


@doing.post("/brands/{brand_id}/size/looked")
def size_looked(request: Request, conn: Conn, brand_id: int, mark: Text = ""):
    _brand(conn, brand_id)

    def work() -> str:
        size.look_done(conn, brand_id, mark)
        return "Good. The size does not stop the Writer for this brand any more. When the size or your range changes, the app asks you again."

    return tried(request, work)


@doing.post("/brands/{brand_id}/followers")
def save_followers(request: Request, conn: Conn, brand_id: int, number: Text = "", where: Text = "", day: Text = ""):
    _brand(conn, brand_id)

    def work() -> str:
        size.save_followers(conn, brand_id, number, where, day)
        return "The followers are saved."

    return tried(request, work, keep={"number": number, "where": where, "day": day})


@doing.post("/brands/{brand_id}/followers/remove")
def followers_gone(request: Request, conn: Conn, brand_id: int):
    def work() -> str:
        size.remove_followers(conn, brand_id)
        return "The followers are deleted."

    return tried(request, work)


@doing.post("/size-range")
def save_range(
    request: Request, smallest: Text = "", biggest: Text = "", currency: Text = "", small: Text = "tell", big: Text = "tell", unknown: Text = "tell",
    look_first: Text = "",
):  # fmt: skip
    """The size that fits you. All brands are judged again, because no result is ever saved."""

    def work() -> str:
        (low, one), (high, two) = (size.typed("" if x.strip() == "0" else x) for x in (smallest, biggest))
        named = currency.strip() or one or two
        if any(x and x != size.currency(named) for x in (one, two)):
            raise ValueError("Use the same currency for both numbers.")
        me = onboard.change(size_min=low, size_max=high, size_currency=named, size_small=small, size_big=big, size_unknown=unknown, look_first=bool(look_first))
        said = f"Saved. A yearly revenue of {size.limits(me)} fits you now. All brands were judged again." if size.limits(me) else "Saved. The size of a brand is not checked."
        return f"{said} The Writer waits until you wrote down the Instagram followers." if me.look_first else said

    return tried(request, work, keep={"smallest": smallest, "biggest": biggest, "currency": currency, "small": small, "big": big, "unknown": unknown,
                                      "look_first": look_first})  # fmt: skip


# Actions: Sender -------------------------------------------------------------------------------------------------------


@doing.post("/approve")
def approve(request: Request, conn: Conn, item: Annotated[list[str] | None, Form()] = None, start: Text = "", others: Text = ""):
    """A yes for the exact texts that stood on the page, and for nothing else. With `start` the Sender starts too, like with Yes, send on Home.
    `others` is how many emails with a yes the page named next to the ticked ones. When that is not right any more, nothing starts."""
    if not item or len(item) > MOST_AT_ONCE:
        return back(request, f"Pick 1 to {MOST_AT_ONCE} emails.", kind="bad")
    good, refused = set(), []
    for one in dict.fromkeys(item):
        found = re.fullmatch(r"(\d{1,15}):([0-9a-f]{64})(?::([0-9a-f]{16}))?", one)
        try:
            if not found:
                raise ValueError("The page did not say which text you read.")
            if start == "yes" and _news(conn, int(found[1]), found[3] or ""):  # this press sends too, so it asks the same as Yes, send on Home
                raise ValueError("The check found something since you opened the page. Read it first.")
            approval.approve(conn, int(found[1]), found[2])
            good.add(int(found[1]))
        except (ValueError, sqlite3.IntegrityError) as exc:
            refused.append(str(exc))
    said, kind = f"You said yes to {len(good)} email{'' if len(good) == 1 else 's'}.", "ok" if good else "bad"
    if refused:
        said += f" {len(refused)} did not get a yes: {' '.join(dict.fromkeys(refused))}"
    if good and sender.running():
        said += " The Sender takes it from here."
    elif good and start == "yes":
        more, kind = _start_after_yes(request, conn, good, others)
        said += f" {more}"
    elif good:
        db.note(conn, "sending_on", "")  # the Sender rests, so also a restart of the app does not send this by itself
        said += " Nothing leaves until you press Start sending."
    return back(request, said, kind=kind)


def _news(conn: sqlite3.Connection, draft_id: int, check: str) -> bool:
    """Did the check find something in this email that did not stand on the page yet? `check` is its mark from the page."""
    d = next(iter(_drafts(conn, "d.id=? AND d.status='ready'", draft_id)), None)
    return bool(d and d["check"] != check and (d["found"] or d["bad"]))


def _start_after_yes(request: Request, conn: sqlite3.Connection, yes: set[int], others: str, where: str = "") -> tuple[str, str]:
    """Starts the Sender after your yes to the emails `yes`: (what the page says, ok or warn). When it cannot start, the yes stays and it says why.
    `others` is the number of other emails with a yes that the page named, or "none" when it named no number."""
    waits, press = "It cannot go out yet, so it waits." if len(yes) == 1 else "They cannot go out yet, so they wait.", f"press Start sending{where}."
    if why := sender.missing(conn):  # first, because then nothing can start and the number of other emails says nothing
        db.note(conn, "sending_on", "")  # so a restart of the app does not send it by itself
        return f"{waits} {why} When that is right, {press}", "warn"
    now = sum(d["id"] not in yes for d in sender.waiting(conn))
    if others != str(now) and not (others == "none" and not now):
        db.note(conn, "sending_on", "")
        many = f"{now} other email{'' if now == 1 else 's'} with your yes {'waits' if now == 1 else 'wait'} too" if now else "No other email with your yes waits any more"
        return f"But nothing was started, because the page was old. {many}. Press Start sending to go on.", "warn"
    try:
        started = _start_sending(request, conn)
    except ValueError as exc:
        db.note(conn, "sending_on", "")  # so a restart of the app does not send it by itself
        return f"{waits} {exc} When that is right, {press}", "warn"
    if not started and not sender.running():
        return f"But sending did not start. {press[0].upper()}{press[1:]}", "warn"
    return f"Sending has started. {live.next_one(conn, _me()[0])}", "ok"


@doing.post("/yes")
def yes_send(request: Request, conn: Conn, item: Text = "", others: Text = "", check: Text = ""):
    """Yes, send on Home. The yes counts for the exact text on the page. Then the Sender starts, like with Start sending, if nothing stops it.
    `check` names what the check had said when the page was made. When it found something since then, you have to read that first.
    `others` is how many emails with a yes the page named. When that is not right any more, nothing starts, because you did not know it."""

    def work() -> tuple[str, str]:
        found = re.fullmatch(r"(\d{1,15}):([0-9a-f]{64})", item)
        if not found:
            raise ValueError("The page did not say which text you read.")
        if _news(conn, int(found[1]), check):
            raise ValueError("The check found something since you opened the page, so nothing was sent. Read it below first.")
        approval.approve(conn, int(found[1]), found[2])
        said = "You said yes to this email."
        if sender.running():
            stopped = approval.paused(conn)
            return (f"{said} But email is stopped now, so it waits. {stopped}", "warn") if stopped else (f"{said} The app sends already. {live.next_one(conn, _me()[0])}", "ok")
        more, kind = _start_after_yes(request, conn, {int(found[1])}, others, " on Home")
        return f"{said} {more}", kind

    return tried(request, work)


def _start_sending(request: Request, conn: sqlite3.Connection) -> bool:
    started = sender.start(conn)
    if started:
        request.app.state.watch.started()
    if started or sender.running():
        db.note(conn, "sending_on", clock.today())  # so it goes on after a restart of the Mac, also on a later day. The Sender clears it when all is out
    return started


@doing.post("/sender/start")
def sender_start(request: Request, conn: Conn):
    def work() -> str:
        started = _start_sending(request, conn)
        return "The Sender has started. It goes on by itself, also when you go to another page." if started else "The Sender already works, or no email waits."

    return tried(request, work)


@doing.post("/sender/stop")
def sender_stop(request: Request, conn: Conn):
    def work() -> str:
        approval.pause(conn, "You pressed stop.")
        db.note(conn, "sending_on", "")
        return "All email is stopped until you open it again."

    return tried(request, work)


@doing.post("/sender/resume")
def sender_resume(request: Request, conn: Conn, others: Text = ""):
    """Opens email again after a stop. When emails with your yes wait and the page named how many, sending goes on with the same press."""

    def work() -> str | tuple[str, str]:
        approval.resume(conn)
        db.note(conn, "sending_on", "")
        db.step(conn, "Sender", "Email is open again, because you said so.")
        n, said = len(sender.waiting(conn)), "Email is open again."
        if not n or others != str(n):  # you did not read this number, so nothing starts by itself
            return f"{said} Press Start sending when you are ready."
        try:
            _start_sending(request, conn)
        except ValueError as exc:
            return f"{said} But sending cannot start yet. {exc}", "warn"
        return f"{said} Sending goes on with {n} email{'' if n == 1 else 's'}. {live.next_one(conn, _me()[0])}".strip()

    return tried(request, work)


# Actions: notes --------------------------------------------------------------------------------------------------------


@doing.post("/note")
def note(request: Request, title: Text = "", text: LongText = "", private: Text = ""):
    def work() -> str:
        memory.keep(title, text, bool(private))
        return "The note is saved. The Brain knows it now."

    return tried(request, work, keep={"title": title, "text": text, "private": bool(private)})


# Actions: calls ---------------------------------------------------------------------------------------------------------


def _pressed(request: Request, work: Callable[[], str], keep: dict[str, Any] | None = None) -> RedirectResponse | JSONResponse:
    """A button in a call. The script of the page asks for a short answer, so the page stays open. Without it the page opens again."""
    if "application/json" not in request.headers.get("accept", ""):
        return tried(request, work, keep=keep, to="/meet")
    try:
        return JSONResponse({"ok": True, "say": work()})
    except ValueError as exc:
        return JSONResponse({"ok": False, "say": str(exc)})
    except sqlite3.IntegrityError as exc:
        log.warning("The database refused: %s", exc)
        return JSONResponse({"ok": False, "say": "The database refused this change, so nothing was saved."})


CallId = Annotated[int, Form(alias="call", ge=1, le=2**63 - 1)]


def _joined(conn: sqlite3.Connection, call_id: int) -> bool:
    return bool(db.one(conn, "SELECT 1 FROM joins WHERE call_id=?", call_id))


@doing.post("/meet/start")
def start_call(request: Request, conn: Conn, brand: Text = "", link: Text = "", kind: Text = ""):
    def work() -> str:
        if brand and not brand.isdigit():
            raise ValueError("Pick the brand from the list.")
        call.start(conn, int(brand) if brand else None, link, kind)
        db.step(conn, "Meet", "Started the live call helper.")
        return "The call helper is open."

    return tried(request, work, keep={"start": "1", "with": brand, "link": link, "kind": kind}, to="/meet")


@doing.post("/meet/join")
def join_call(request: Request, conn: Conn, brand: Text = "", link: Text = "", talks: Text = "itself", extra: LongText = ""):
    """Sends the assistant into one call. Only this button does it."""

    def work() -> str:
        if brand and not brand.isdigit():
            raise ValueError("Pick the brand from the list.")
        request.app.state.joiner.start(conn, int(brand) if brand else None, link, talks, extra)
        db.step(conn, "Meet", "Started the live call assistant.")
        return "The assistant is on its way. Let it in when Google Meet asks."

    return tried(request, work, keep={"join": "1", "with": brand, "link": link, "talks": talks, "extra": extra[:20_000]}, to="/meet")


@doing.post("/meet/try")
def try_assistant(request: Request, conn: Conn, line: LongText = ""):
    """What the assistant would say to one line of a client. Nothing is said and nothing is saved."""
    try:
        with request.app.state.watch.thinking():
            told = joiner.rehearse(conn, line, profile.load())
    except ValueError as exc:
        told = {"line": line[:2000], "wrong": str(exc)}
    done = back(request, told.get("wrong") or "This is only a try. Nothing was said and nothing was saved.", kind="bad" if "wrong" in told else "ok", to="/meet", kept={"form": "/do/meet/try", "tried": told})
    done.headers["location"] += "#try-it"
    return done


@doing.post("/meet/later")
def teach_later(request: Request, conn: Conn, call_id: CallId):
    """Home stops speaking about the open questions of this call and of older ones."""
    return tried(request, lambda: after.not_now(conn, call_id), to="/")


@doing.post("/meet/switch")
def switch_call(request: Request, conn: Conn, call_id: CallId, go: Text = ""):
    """The switches of a call with the assistant in it. No AI and no page is needed for them to work."""
    it = request.app.state.joiner

    def work() -> str:
        if not it.has(call_id):
            joiner.tidy(conn, it)
            raise ValueError("The assistant is not in this call any more. Open Meet again.")
        if go in joiner.MODES:
            it.set_talks(conn, go)
            return f"{joiner.MODES[go]}. This counts from now on."
        if go in ("mute", "talk"):
            it.mute(conn, go == "mute")
            return "It is muted. It still writes down what is said." if go == "mute" else "It can talk again."
        if go == "over":
            it.take_over(conn)
            return "You speak now. The assistant is muted."
        if go == "quiet":
            it.quiet()
            return "It stopped talking."
        if go == "leave":
            it.leave()
            return "It leaves the call now."
        raise ValueError("Press one of the buttons.")

    return _pressed(request, work)


@doing.post("/meet/speak")
def speak_for_me(request: Request, conn: Conn, call_id: CallId, text: LongText = ""):
    """Your own typed words. The assistant says exactly these."""

    def work() -> str:
        if not request.app.state.joiner.has(call_id):
            raise ValueError("The assistant is not in this call any more. Open Meet again.")
        request.app.state.joiner.say_typed(conn, text)
        return "It says your words now."

    return _pressed(request, work, {"typed": text[:20_000]})


@doing.post("/meet/parts")
def get_parts(request: Request):
    jobs = request.app.state.jobs
    if request.app.state.joiner.running:
        return back(request, "The assistant is in a call now. Get the parts after it.", kind="bad", to="/meet")
    if jobs.start("Getting the parts for the call assistant", lambda _: joiner.set_up(lambda said: jobs.tell(said, "Meet")), "Meet", parts=True):
        return back(request, "The parts come now. This takes a few minutes. You can go on with other things.", to="/meet")
    return back(request, f"The app is still busy: {live.doing(jobs.label)}. Try again in a moment.", kind="bad", to="/meet")


@doing.post("/meet/signin")
def sign_in(request: Request, conn: Conn, go: Text = ""):
    """Its Google account. You type the password in Chrome, on the page of Google. The app only opens that window."""

    def work() -> str:
        if request.app.state.joiner.running:
            raise ValueError("The assistant is in a call now. Do this after it.")
        if go not in ("open", "done", "out"):
            raise ValueError("Press one of the buttons.")
        return {"open": joiner.sign_in, "done": joiner.signed_in, "out": joiner.sign_out}[go](conn)

    return tried(request, work, to="/meet")


@doing.post("/meet/told")
def call_told(request: Request, conn: Conn, call_id: CallId, go: Text = "yes"):
    def work() -> str:
        if _joined(conn, call_id):
            raise ValueError("The assistant says this itself. When somebody does not want it, press Leave the call.")
        call.told(conn, call_id, go == "yes")
        return "Good. They know it now." if go == "yes" else "Noted. This Mac may not listen now. When somebody says no, end the helper too."

    return _pressed(request, work)


@doing.post("/meet/line")
def call_line(request: Request, conn: Conn, call_id: CallId, who: Text = "them", text: LongText = ""):
    """What somebody said. The suggestion of this Mac is there at once, and an AI is asked next to it."""

    def work() -> str:
        if who != "note" and _joined(conn, call_id):
            raise ValueError("The assistant writes down the lines of this call itself. You can only add a note.")
        call.add(conn, call_id, who, text)
        request.app.state.helper.wake()
        return ""

    return _pressed(request, work, {"line": text[:20_000], "who": who})


@doing.post("/meet/say/{say_id}")
def call_say(request: Request, conn: Conn, say_id: int, go: Text = "", mark: Text = "", body: LongText = ""):
    """Your decision about one suggestion. Only when the assistant is in this call, it says these exact words after your yes."""
    it = request.app.state.joiner

    def work() -> str:
        if go == "edit" or go == "yes" and call.changed(conn, say_id, body):  # new words are saved first, and then they need their own yes
            call.edit(conn, say_id, body, mark)
            return "Your new words are saved. Read them, then say yes to them."
        if go == "yes" and it.has(int(db.scalar(conn, "SELECT call_id FROM call_says WHERE id=?", say_id) or 0)):
            it.say_yes(conn, say_id, mark)
            return "It says these exact words now."
        if go == "yes":
            call.approve(conn, say_id, mark)
            return "You said yes to these exact words. Now say them yourself, or copy them."
        if go == "said":
            call.said(conn, say_id, mark)
            return "Noted in the lines of this call."
        call.move(conn, say_id, {"no": "rejected", "back": "ready"}.get(go, ""))
        return "Put away." if go == "no" else "It waits for your yes again."

    return _pressed(request, work, {"say": say_id, "words": body[:20_000]})


@doing.post("/meet/end")
def end_call(request: Request, conn: Conn, call_id: CallId):
    it = request.app.state.joiner

    def work() -> str:
        if it.has(call_id):  # it ends the call and saves the notes as soon as it is out
            it.leave()
            return "The assistant leaves the call now. Its notes are saved by themselves."
        call.end(conn, call_id)
        db.step(conn, "Meet", "A call is over. Its notes wait for you.")
        return "The call helper is closed. Your notes stand below. Read them, change them and save them."

    done = tried(request, work, to="/meet")
    if not call.open_call(conn):  # straight to the notes
        done.headers["location"] += "#notes"
    return done


@doing.post("/meet/summary")
def sum_up_call(request: Request, conn: Conn, call_id: CallId):
    """Your click sends the lines of one finished call to the AI that you connected. Nothing does this by itself."""
    if why := after.why_not(conn, call_id) or ("" if after.goes_to() else after.NO_AI):
        return back(request, why, kind="bad", to="/meet")
    done = _job(request, "An AI writes the summary of your call", lambda c: after.sum_up(c, call_id), "Meet")
    done.headers["location"] = f"/meet?over={call_id}&{urlsplit(done.headers['location']).query.rpartition('&')[2]}#summary"
    return done


@doing.post("/meet/delete")
def delete_call(request: Request, conn: Conn, call_id: CallId):
    def work() -> str:
        too = " The note that was saved by itself is deleted too." if call.delete(conn, call_id) else ""
        return f"The call is deleted, with every line and suggestion.{too} A note that you saved or changed yourself stays in your notes folder.{_spaced(backup.renew(conn))}"

    return tried(request, work, to="/meet")


@doing.post("/meet/options")
def save_meet_options(request: Request, typed: Typed):
    now, page = _taught_too(meet.options_view(_me()[0])), typed.pop("was", "")
    mine, both = onboard.yours({k: typed.get(k, "") for k in now}, page, now)
    typed |= {k: v for k, v in now.items() if k not in mine}  # what you did not touch stays as it is now

    def work() -> str:
        if both:
            raise ValueError("The length of a call or your booking link was changed while this page was open, so nothing was saved. Your own "
                             "words still stand here. To keep them, save again.")  # fmt: skip
        onboard.change(meet=meet.from_form(typed))
        return "Your Meet options are saved. The brief, the notes and new drafts use them from now on."

    return tried(request, work, keep=typed)


@doing.post("/meet/note")
def meet_note(request: Request, conn: Conn, title: Text = "", text: LongText = "", private: Text = "", brand: Text = "", of_call: Text = ""):
    """Notes after a call. With a brand and your tick in Meet options, the Writer makes a thank-you draft. Only you can send it."""

    def work() -> str:
        me = profile.load()
        if brand and not brand.isdigit():
            raise ValueError("Pick the brand from the list.")
        if meet.untouched(text, me):
            raise ValueError("Write something under the headings first.")
        if brand:
            _brand(conn, int(brand))
        memory.keep(title, text, bool(private))
        if of_call.isdigit():
            call.noted(conn, int(of_call))
        db.step(conn, "Meet", "Saved your notes about a call.")
        said = "The note is saved. The Brain knows it now."
        if not brand or not me.meet.followup:
            return said
        try:
            writer.after_call(conn, int(brand))
        except ValueError as exc:
            return f"{said} No thank-you draft was made. {exc}"
        return f"{said} A thank-you draft waits below. Read it, change it, and send it yourself."

    return tried(request, work, keep={"title": title, "text": text, "brand": brand, "private": private, "of_call": of_call})


@doing.post("/answer")
def answer(request: Request, conn: Conn, q: Text = ""):
    q = q.strip()[:300]
    if not q:
        return back(request, "Write a question first.", kind="bad", to="/ask")
    found, said, problem = lookup.find(q), None, ""
    try:
        with request.app.state.watch.thinking():
            said = memory.answer(q, found)
        if said:
            db.step(conn, "Ask", "Wrote a short answer from your notes and your answers.")
        problem = "" if said else "There is no short answer. What was found does not say enough, or your question is private and stays on this Mac. Read what stands below."
    except lanes.LanesOff:
        problem = "No AI model is ready now. What stands below comes from this Mac and still works."
    return _ask(request, conn, q, said, problem, found)


# Wiring ----------------------------------------------------------------------------------------------------------------


def _error(request: Request, status: int, words: str) -> HTMLResponse:
    return HTMLResponse(request.app.state.templates.get_template("error.html").render(title="This did not work", words=words), status)


def create_app(window: str = "") -> FastAPI:
    """`window` is the secret of our own window. With it, no other program gets a page or presses a button."""
    app = FastAPI(title="Perimystic Sales SQ", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(Gate, window=window)
    app.add_exception_handler(WebError, lambda r, e: _error(r, e.status_code, str(e.detail)))
    app.add_exception_handler(RequestValidationError, lambda r, e: _error(r, 422, "The page sent something that is not right. Go back and try again."))
    app.add_exception_handler(TermsFirst, lambda r, e: RedirectResponse("/welcome/terms", 303))
    app.add_exception_handler(FirstSetup, lambda r, e: RedirectResponse("/welcome", 303))
    env = Environment(loader=FileSystemLoader(HERE / "templates"), autoescape=True, undefined=StrictUndefined, trim_blocks=True, lstrip_blocks=True)
    env.globals |= {"nav": NAV, "tools": TOOLS, "hints": today.HINTS, "does": today.DOES, "version": VERSION}
    env.globals |= {"status_words": {"new": "New", "good": "Good fit", "no": "Not a fit", "stopped": "Stopped"}}
    env.filters["when"] = lambda v: str(v or "")[:16].replace("T", " ")
    env.filters["plain"] = today.plain
    env.filters["link"] = lambda v: str(v) if re.match(r"https?://[^\s\"<>]+$", str(v or "")) else ""
    app.state.templates, app.state.messages, app.state.jobs, app.state.sample = env, Messages(), Jobs(), None
    app.state.watch, app.state.helper = live.Watch(), call.Helper()
    app.state.joiner = joiner.Joiner(app.state.helper.wake)
    app.state.form_token = secrets.token_urlsafe(32)
    app.mount("/look", Look(directory=HERE / "static"), name="look")
    app.add_api_route("/health", health, methods=["GET"])
    app.add_api_route("/busy", busy, methods=["GET"])
    app.add_api_route("/live/now", live_now, methods=["GET"])
    app.add_api_route("/home/now", home_now, methods=["GET"])
    app.add_api_route("/meet/now", meet_now, methods=["GET"])
    app.include_router(door)
    app.include_router(first)
    app.include_router(early)
    app.include_router(pages)
    app.include_router(doing)
    return app


def _answers(port: int) -> bool:
    """Does the app run already?"""
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", port)) == 0


def serve() -> int:
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    db.first_run()
    port = int(os.environ.get("BRAIN_PORT") or PORT)
    conn = db.connect()
    try:
        if db.note(conn, "sending_on"):  # you started the sending and it is not done yet, so it goes on after a restart of the Mac
            try:
                sender.go_on(conn)
            except Exception:  # the app opens anyway, and Live says that the Sender does not work
                log.exception("The Sender could not go on")
        if not _answers(port):  # a second start while the app runs must not end its call
            joiner.recover(conn)  # a call that was open when the app closed
        try:
            login.repair(conn)
        except Exception:
            log.exception("The helper could not be put right")
    finally:
        conn.close()
    print(f"Perimystic Sales SQ is ready at http://127.0.0.1:{port}", flush=True)
    courier = share.Courier()  # it does nothing while sharing is off
    courier.start()
    web = create_app(window_key())
    each_day = daily.Daily(web.state.jobs, lambda: web.state.joiner.running)
    each_day.start()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))  # quitting ends the server with this signal, and then the lines below "finally" must run too
    try:
        uvicorn.run(web, host="127.0.0.1", port=port, log_level="warning", access_log=False, server_header=False)
    finally:
        web.state.joiner.close()  # it never stays in a call without the app
        each_day.stop()
        courier.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(serve())
