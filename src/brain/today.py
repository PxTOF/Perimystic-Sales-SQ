"""What Home shows: four numbers, the one next step, everything else that waits for you, and plain words without the names of the helpers.
It only reads."""

from __future__ import annotations

import re
import sqlite3
from datetime import timedelta
from typing import Any

from . import after, agent, approval, asks, clock, db, exclusions, finder, messages, near, profile, scout, sender

HINTS = {"/": "what to do next", "/scout": "your list of brands", "/writer": "read them, say yes or no", "/ask": "your answers and notes"}
DOES = {  # one plain line for each helper on Live
    "Scout": "Keeps your list of companies, reads their websites, and helps you see who fits.",
    "Writer": "Writes first emails, follow-ups, and messages for Instagram and LinkedIn.",
    "Sender": "After your yes it sends the emails by itself, slowly. You start it one time.",
    "Auditor": "Checks each text. Paste a reply there, and the emails to that company stop.",
    "Meet": "Joins your Google Meet call as an AI assistant, or suggests what you can say.",
    "Ask your Brain": "Answers questions about your company. You tell it what it does not know.",
}
FIND = "Start finding clients"
SHOWN = 3  # texts on Home
ENOUGH = 25  # emails. With fewer, a share would only be luck


# Plain words -----------------------------------------------------------------------------------------------------------

_PHRASES = (  # words of the other pages that name a helper as a place, or that would sound odd with "the app"
    ("The Sender has a problem", "Sending has a problem"), ("The Sender was started, but it does not work any more", "Sending was started, but it stopped"),
    ("The Sender has started", "Sending has started"), ("The Sender already works", "Sending already runs"), ("The Sender ended", "Sending ended"),
    ("The Sender stopped by itself", "Sending stopped by itself"), ("At its next start the Sender looks", "At the next start the app looks"),
    ("Open Sender and press Start sending", "Press Start sending"), ("Press Ask the Auditor in a moment", "Open it in Messages and let the app check it in a moment"),
    ("Press Ask the Auditor in Messages to read it again", "Open it in Messages to let the app read it again"),
    ("Set up is not finished", "The setup is not finished"), ("on the Set up page", "in Settings"), ("from Set up", "from Settings"), ("in Set up", "in Settings"),
)  # fmt: skip
_DOES = ("already|can|cannot|compares|does|drafts|ended|found|goes|has|holds|is|keeps|looks|makes|may|needs|never|read|reads|rests|sends|starts|still|stopped|takes"
         "|tries|uses|waits|was|worked|works|would|writes|wrote")  # fmt: skip
_HELPER = re.compile(rf"(^|[.!?] )?\b(?:[Tt]he )?(?:Scout|Writer|Sender|Auditor)\b(?= (?:{_DOES})\b)")


def plain(text: Any) -> str:
    """The same words without the names of the helpers. The name of a company stays as it is, so a helper counts
    only before a word that says what it does."""
    text = str(text or "")
    for old, new in _PHRASES:
        text = text.replace(old, new)
    return _HELPER.sub(lambda m: f"{m[1] or ''}The app" if m[1] is not None else "the app", text)


def _many(n: int, one: str, more: str = "") -> str:
    return f"{n} {one if n == 1 else more or f'{one}s'}"


# The four numbers ------------------------------------------------------------------------------------------------------


def numbers(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Each with a plain label, what it counts, and the page with the list. A day is the day of this Mac, from midnight on."""
    day, count = clock.today(), lambda sql, *args: int(db.scalar(conn, sql, *args) or 0)
    emails = count("SELECT count(*) FROM drafts WHERE status='ready' AND kind<>'reply'")
    texts = count("SELECT count(*) FROM messages WHERE status='ready'")
    by_hand = count("SELECT count(*) FROM messages WHERE status='sent'")
    of_today = lambda table, at, where="1": count(f"SELECT count(*) FROM {table} WHERE {where} AND substr({at},1,10)=?", day)
    return [
        {"label": "Brands found today", "n": of_today("brands", "created_at"), "note": "New on your list since midnight.", "to": "/scout?show=today"},
        {"label": "Messages ready", "n": emails + texts, "note": "They wait for your yes or no.", "to": "/writer?show=messages" if texts and not emails else "/writer"},
        {"label": "Sent", "n": count("SELECT count(*) FROM drafts WHERE status='sent'"), "to": "/writer?show=sent",
         "note": f"Emails in all. Today: {of_today('drafts', 'sent_at', where='status=\'sent\'')}."
                 + (f" You sent {_many(by_hand, 'message')} by hand too." if by_hand else "")},
        {"label": "Replies", "n": count("SELECT count(*) FROM replies"), "note": f"In all. Today: {of_today('replies', 'created_at')}.", "to": "/auditor"},
    ]  # fmt: skip


def week(conn: sqlite3.Connection) -> dict[str, Any]:
    """{"lines", "worked"}: the last seven days next to the seven before them, and what got replies. Counts only, so it is no proof of anything."""
    has_mail = db.one(conn, "SELECT 1 FROM sqlite_master WHERE name='mail'")
    now = clock.now()
    days = [(now - timedelta(days=n)).strftime("%Y-%m-%d") for n in (6, 13)]

    def both(label: str, table: str, at: str, where: str = "1") -> dict[str, Any]:
        n = lambda since, until: int(db.scalar(conn, f"SELECT count(*) FROM {table} WHERE {where} AND substr({at},1,10)>=? AND substr({at},1,10)<?", since, until) or 0)
        return {"label": label, "n": n(days[0], "9999"), "before": n(days[1], days[0])}

    lines = [
        both("Websites read", "brands", "scouted_at", "scouted_at<>''"), both("First emails written", "drafts", "created_at", "kind='first'"),
        both("Emails with your yes", "drafts", "approved_at", "approved_at<>''"), both("Emails sent", "drafts", "sent_at", "status='sent'"),
        both("Messages that you sent", "messages", "sent_at", "status='sent'"), both("Replies", "replies", "created_at"),
    ]  # fmt: skip
    if has_mail:
        lines.insert(4, both("Emails that came back", "mail", "day", "state='bounced'"))
    worked = []
    for way, table, where in (("Emails", "drafts", "t.kind='first' AND t.status='sent'"), ("Messages", "messages", "t.status='sent'")):
        for r in db.rows(
            conn, "SELECT made_by, count(*) AS sent, sum(back) AS back FROM (SELECT t.made_by, EXISTS (SELECT 1 FROM replies r WHERE r.brand_id=t.brand_id"
            f" AND r.created_at>=t.sent_at) AS back FROM {table} t WHERE {where}) GROUP BY made_by ORDER BY sent DESC LIMIT 8",
        ):  # fmt: skip
            share = f"{round(100 * r['back'] / r['sent'])} of 100" if r["sent"] >= ENOUGH else ""
            worked.append({"way": f"{way} by {r['made_by'] or 'you'}", "sent": r["sent"], "back": r["back"], "share": share})
    return {"lines": lines, "worked": worked, "any": any(x["n"] or x["before"] for x in lines)}


# What waits for you ----------------------------------------------------------------------------------------------------


def _step(say: str, why: str, do: str, to: str, *, press: str = "", ask: str = "", look: str = "Look at them first") -> dict[str, str]:
    """`do` is the name of the button and `to` its page. With `press` the button does it at once, after the question `ask`."""
    return {"say": say, "why": why, "do": do, "to": to, "press": press, "ask": ask, "look": look}


def todo(conn: sqlite3.Connection, me: profile.Profile, *, mail: dict[str, Any], setup: list[dict[str, Any]], taught: dict[str, Any], unread: str,
         never_problem: str, broken: str, busy: bool = False) -> list[dict[str, str]]:  # fmt: skip
    """All that waits for you, the most important first. Trouble comes first, then people who wait, then new work, then the settings.
    `busy` is true while the app does slow work, so nothing can start then."""
    count = lambda sql: int(db.scalar(conn, sql) or 0)
    out, texts, gaps = [], messages.counts(conn), me.missing()
    if mail["stopped"]:
        out.append(_step("Email is stopped", f"{plain(mail['stopped'])} No email goes out until you open email again.", "See why, and open it again", "/sender"))
    if never_problem:
        out.append(_step("Repair your do-not-contact list", "The app cannot read it, so no email goes out.", "See where the list is", "/setup#never"))
    if broken:
        out.append(_step("Repair your settings", "The app cannot read them, so nothing can be written or sent.", "Open Settings", "/setup"))
    if unread:
        out.append(_step(f"Read the answers that {unread.replace('An AI', 'an AI')} wrote", "Until then no email gets a yes.", "Read the answers", "/ask"))
    if gaps and not broken:
        first = next((r["name"] for r in taught["missing"] if r["needed"]), "")
        out.append(_step("Tell the app about your company", f"It cannot write before it knows: {', '.join(gaps)}.", "Answer what is missing",
                         f"/ask/questions/{first}" if first else "/setup#company"))  # fmt: skip
    if n := count("SELECT count(*) FROM loose_replies"):
        out.append(_step(f"Say which company wrote {_many(n, 'reply', 'replies')}", "Nothing is stopped for this company before you choose it.",
                         "Choose the company", "/auditor#loose"))  # fmt: skip
    if n := len(agent.open_replies(conn)[0]):
        out.append(_step(f"Answer {_many(n, 'reply', 'replies')}", "Somebody wrote back. The app can draft an answer. You change it and send it yourself.",
                         f"Answer the {'reply' if n == 1 else 'replies'}", "/auditor"))  # fmt: skip
    if not broken and not never_problem and not gaps and approval.nobody_said(me, exclusions.read()) and count("SELECT count(*) FROM drafts WHERE status IN ('ready','approved')"):
        out.append(_step("Say who you never write to", "Your list is empty. Name your clients and others who may get no email, or say that there is nobody. Until then no email gets a yes.",
                         "There is nobody", "/ask/questions/contact", press="/do/never/nobody", look="Add somebody"))  # fmt: skip
    if n := len(agent.drafted_replies(conn)):
        out.append(_step(f"Send the drafted answer{'' if n == 1 else 's'} to {_many(n, 'reply', 'replies')}", "Pick one, change it, copy it and send it yourself. Then press I answered this.",
                         f"Read the drafted answer{'' if n == 1 else 's'}", "/auditor"))  # fmt: skip
    if n := count("SELECT count(*) FROM drafts WHERE status='ready' AND kind<>'reply'"):
        out.append(_step(f"Read {_many(n, 'email')} and say yes or no", "No email goes out without your yes.", f"Read the email{'' if n == 1 else 's'}", "/#texts"))
    if n := texts["ready"]:
        out.append(_step(f"Read {_many(n, 'message')} and say yes or no", "For Instagram or LinkedIn. You send them yourself.",
                         f"Read the message{'' if n == 1 else 's'}", "/writer?show=messages"))  # fmt: skip
    if n := len(near.waiting(conn)):
        out.append(_step(f"Say if {_many(n, 'brand')} {'is' if n == 1 else 'are'} on your do-not-contact list", "The name is almost the same as one on your list. The app writes nothing before you answer.",
                         "Look at the brands", "/scout?show=close"))  # fmt: skip
    if n := len(asks.waiting(conn)):
        out.append(_step(f"Answer a question about {_many(n, 'brand')}", "Scout saw something on a website that only you can judge.", "Look at the questions", "/scout?show=asks"))
    if not mail["running"] and not mail["stopped"]:
        out += _rests(mail)
    work = finder.left(conn, me)
    find = _step(FIND, f"{_work(work)} You say who fits, and you read everything before it goes out.", FIND, "/scout", press="/do/find")
    may, n = not busy and not broken and not never_problem, count("SELECT count(*) FROM brands WHERE status='new' AND (website='' OR coalesce(scouted_at,'')<>'')")
    # A search for more companies is always possible. It comes first only while the list is empty. Else all that waits for you comes before it.
    first = bool(work["read"] or work["write"] or work["search"] and not count("SELECT count(*) FROM brands"))
    if may and first:
        out.append(find)
    if n:
        out.append(_step("Say if the new brand fits" if n == 1 else f"Say which of {n} new brands fit", "The app writes only to a brand that you call a good fit.",
                         f"Look at the new brand{'' if n == 1 else 's'}", "/scout?show=new"))  # fmt: skip
    if n := texts["approved"]:
        out.append(_step(f"Copy {_many(n, 'message')} and send by hand", "The app never sends a message on Instagram or LinkedIn.",
                         f"Copy the message{'' if n == 1 else 's'}", "/writer?show=messages"))  # fmt: skip
    if short := len(finder.good(conn, me)[1]):
        out.append(_step(f"Add what is missing for {_many(short, 'good brand')}", "The app needs the email of a person and one fact.",
                         "Open the good brands", "/scout?show=good"))  # fmt: skip
    held = scout.held_back(conn, me)
    if n := held["instagram"]:
        out.append(_step(f"Look at Instagram by hand for {_many(n, 'brand')}", "Write down the followers. The app writes only after that.",
                         "Open the good brands", "/scout?show=good"))  # fmt: skip
    if n := held["size"]:
        out.append(_step(f"Look at the size of {_many(n, 'brand')}", "The app writes only after that.", "Open the good brands", "/scout?show=good"))
    names = {"/connect": "Connect your brain", "/setup#gmail": "Connect Gmail"}
    out += [_step(s["label"], plain(s["why"]), names[s["to"]], s["to"]) for s in setup if not s["ok"] and s["to"] in names]
    if taught["next"] and not gaps and not broken:
        out.append(_step(f"Answer the next question about your company, {taught['done']} of {taught['total']} are done", taught["missing"][0]["why"],
                         "Answer the next question", f"/ask/questions/{taught['next']}"))  # fmt: skip
    if not broken and not gaps and (asked := after.open_for_you(conn, me))[0]:
        out.append(_step(f"Tell your Brain {_many(asked[0], 'answer')} from your last calls", "They asked something, and the app had no answer from you.",
                         "Look at the questions", f"/meet?over={asked[1]}#teach"))  # fmt: skip
    if may and not first and work["search"]:
        out.append(find)
    if not gaps and not broken and not db.note(conn, "daily_on"):  # one time. A no counts too
        out.append(_step("Choose if the app may work every day by itself", "Once a day it looks for clients and writes drafts. You still read everything first.",
                         "Choose", "/setup#daily"))  # fmt: skip
    return out


def _work(work: dict[str, Any]) -> str:
    parts = ["searches the internet for new companies" if work["search"] else "", f"reads the website{'' if work['read'] == 1 else 's'} of {_many(work['read'], 'new brand')}" if work["read"] else "",
             f"writes the first email to {_many(work['write'], 'good brand')}" if work["write"] else ""]  # fmt: skip
    return f"The app {finder.listed(p for p in parts if p)}."


def _rests(mail: dict[str, Any]) -> list[dict[str, str]]:
    """The emails with your yes, while nothing is being sent."""
    out, held = [], mail["counts"]["held"]
    if go := mail["ready"]:  # some of the held ones are not in `waiting` any more
        say = f"{_many(go, 'email')} with your yes {'waits' if go == 1 else 'wait'}"
        if not mail["problem"]:
            out.append(_step(say, "Press Start sending. Then the app sends them by itself, slowly.", "Start sending", "/sender", press="/do/sender/start",
                             ask=f"Send the {_many(go, 'email')} with your yes, slowly?"))  # fmt: skip
        elif sender.switched_off() or any(a["test"] and a["test"]["ok"] for a in mail["accounts"]):
            out.append(_step(say, plain(mail["problem"]), "See what is wrong", "/sender"))
        else:
            out.append(_step(say, f"It cannot go out yet. {plain(mail['problem'])}", "Connect Gmail", "/setup#gmail"))
    if held:
        out.append(_step(f"The app holds back {_many(held, 'email')}", "It says there why.", "See why", "/sender"))
    return out


# Before you say yes ----------------------------------------------------------------------------------------------------


def others(mail: dict[str, Any]) -> tuple[int, str]:
    """How many emails with your yes would go out too when a yes on Home starts the sending, and what the form remembers of it: the number
    that stood on the page, or "none" when the page named no number, because nothing would start."""
    clear = not (mail["running"] or mail["stopped"] or mail["problem"])
    return (mail["waiting"], str(mail["waiting"])) if clear else (0, "none")


def before_yes(me: profile.Profile, mail: dict[str, Any]) -> list[dict[str, str]]:
    """What really happens after a yes on Home, when it is not only "it goes out now". Each line with a link, or without one."""
    out, (more, _) = [], others(mail)
    if mail["stopped"]:
        out.append({"say": "Email is stopped now. You can say yes, but the email waits until you open email again.", "do": "See why", "to": "/sender"})
    elif mail["problem"] and not mail["running"]:
        out.append({"say": f"You can say yes, but the email cannot go out yet. {plain(mail['problem'])}", "do": "Open Gmail in Settings", "to": "/setup#gmail"})
    elif not sender.is_open(me):
        out.append({"say": f"Emails go out from {me.opens}:00 to {me.closes}:00, {sender.days_text(me.weekdays)}. After your yes the email waits for that time.",
                    "do": "", "to": ""})  # fmt: skip
    if more:
        out.append({"say": f"{_many(more, 'other email')} with your yes {'waits' if more == 1 else 'wait'} too. When you press Yes, send, "
                           f"{'it goes' if more == 1 else 'they go'} out as well.", "do": "See which", "to": "/writer?show=approved"})  # fmt: skip
    return out


def seen(conn: sqlite3.Connection) -> list[Any]:
    """Everything on Home that can change while the page is open. When it is different later, the page is old."""
    texts = [(d["id"], approval.mark(d), bool(d["audit_json"]), d["why"]) for d in db.rows(conn, "SELECT * FROM drafts WHERE status='ready' AND kind<>'reply'")]
    return [clock.today(), [x["n"] for x in numbers(conn)], [x["note"] for x in numbers(conn)], texts,
            [tuple(r) for r in db.rows(conn, "SELECT id, status, body FROM messages WHERE status IN ('ready','approved')")],
            [tuple(r) for r in db.rows(conn, "SELECT status, count(*), sum(coalesce(scouted_at,'')<>'') FROM brands GROUP BY status")],
            [tuple(r) for r in db.rows(conn, "SELECT max(id), count(*), sum(done_at<>'') FROM replies UNION ALL SELECT max(id), count(*), 0 FROM drafts WHERE kind='reply'")], db.scalar(conn, "SELECT count(*) FROM loose_replies"),
            db.scalar(conn, "SELECT count(*) FROM drafts WHERE status='approved'"), approval.paused(conn), db.note(conn, approval.AGENT_WROTE),
            db.scalar(conn, "SELECT max(id) FROM calls WHERE ended_at IS NOT NULL"), db.note(conn, after.LATER)]  # fmt: skip
