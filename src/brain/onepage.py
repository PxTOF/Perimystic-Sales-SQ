"""One page about one brand, to read before you answer. Code puts it together from what is saved. No AI writes a word of it, and it goes
to nobody. Your price range and the lines of the do-not-contact list never stand on it."""

from __future__ import annotations

import sqlite3
from typing import Any

from . import db, messages, profile, replies

_WENT = {
    "proven": "Found in Sent.", "bounced": "It came back.", "unproven": "It may have left. Look into Sent.", "trying": "It is on its way.",
    "accepted": "Gmail took it. It is not proven yet.",
}  # fmt: skip


def _sent(conn: sqlite3.Connection, brand_id: int) -> list[dict[str, Any]]:
    """What went out, or may have gone out, the oldest first."""
    known = db.one(conn, "SELECT 1 FROM sqlite_master WHERE name='mail'")
    log = {m["draft_id"]: m for m in db.rows(conn, "SELECT * FROM mail WHERE state<>'refused' ORDER BY id")} if known else {}
    out = []
    for d in db.rows(conn, "SELECT * FROM drafts WHERE brand_id=? AND kind<>'reply' ORDER BY id", brand_id):
        m = log.get(d["id"])
        if d["status"] == "sent" or m:
            out.append({"at": d["sent_at"] or m["at"], "to": d["to_email"], "subject": d["subject"], "body": d["body"], "say": _WENT.get(m["state"], "") if m else ""})
    for t in db.rows(conn, "SELECT * FROM messages WHERE brand_id=? AND status='sent' ORDER BY id", brand_id):
        where = messages.CHANNELS[t["channel"]]
        out.append({"at": t["sent_at"], "to": t["to_name"], "subject": f"Message on {where}", "body": t["body"], "say": "You said that you sent it yourself."})
    for t in db.rows(conn, "SELECT * FROM messages WHERE brand_id=? AND status IN ('approved','blocked') AND approved_mark IS NOT NULL ORDER BY id", brand_id):
        where = messages.CHANNELS[t["channel"]]
        out.append({"at": t["approved_at"], "to": t["to_name"], "subject": f"You said yes to a message on {where}", "body": t["body"],
                    "say": "The app does not know if you sent it."})  # fmt: skip
    return sorted(out, key=lambda x: x["at"])


def _open(b: sqlite3.Row, facts: list[Any], back: bool, asks: list[dict[str, Any]], flags: list[dict[str, Any]], me: profile.Profile) -> list[str]:
    out = [f'No saved answer fits: "{a["ask"]}"' for a in asks if not a["fits"]]
    out += [f"{f['why']} {f['do']}" for f in flags if f["name"] in replies.YOURS]
    out += [] if b["contact_name"] else ["The name of the person is not known."]
    out += [] if facts else ["There is no fact about this brand yet."]
    out += [] if back else ["They did not write back yet."]
    return out + ([] if me.proof else ["You saved no proof. Do not invent any."])


def make(conn: sqlite3.Connection, brand_id: int, me: profile.Profile) -> dict[str, Any]:
    """Everything that one_page.html shows. A ValueError when the brand is gone."""
    b = db.one(conn, "SELECT * FROM brands WHERE id=?", brand_id)
    if not b:
        raise ValueError("This brand is gone.")
    facts = db.rows(conn, "SELECT kind, text, source FROM facts WHERE brand_id=? AND active=1 AND kind NOT IN ('email','person') ORDER BY id", brand_id)
    wrote = db.rows(conn, "SELECT * FROM replies WHERE brand_id=? ORDER BY id", brand_id)
    sent = replies.sent_texts(conn, brand_id)
    flags = replies.flags(conn, wrote[-1]) if wrote else replies.barred(b)
    asks, fits, back = [], [], db.wrote_back(conn, brand_id)
    for r in wrote:
        for ask in replies.asks(r["text"], sent):
            found = replies.fitting(ask, me)
            asks.append({"ask": ask, "fits": bool(found)})
            fits += [x for x in found if x not in fits]
        fits += [x for x in replies.fitting(replies.theirs(r["text"], sent), me) if x not in fits]
    who = [
        ("What they do", b["category"]), ("Place", b["city"]), ("Website", b["website"]), ("Instagram", b["instagram"]),
        ("Person", ", ".join(x for x in (b["contact_name"], b["contact_role"]) if x)), ("Email", b["contact_email"]),
    ]  # fmt: skip
    return {
        "name": b["name"], "who": [(k, v) for k, v in who if v], "facts": facts, "sent": _sent(conn, brand_id), "wrote": wrote, "asks": asks,
        "offer": me.offer, "why_us": me.why_us, "proof": me.proof, "fits": fits, "open": _open(b, facts, back, asks, flags, me), "back": back,
        "yours": [*profile.ALWAYS_YOURS, *me.approval_rules], "flags": flags, "notes": bool(b["notes"].strip()),
    }  # fmt: skip
