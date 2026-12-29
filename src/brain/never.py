"""Somebody said no, or you pressed Never contact. Then the company stands on your do-not-contact list, with all its names. Only you take it back,
in the app, and only when it was no request to stop."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from . import approval, clock, db, exclusions, onboard

HARD = ("stop", "delete")  # they asked for it, so there is no way back
SAYS = {
    "stop": "They asked you to stop writing", "maybe": "Their answer may be a request to stop", "delete": "They asked you to delete their data", "no": "They said no", "you": "You pressed Never contact",
    "same": "You said that it is the same company as one on this list",
}  # fmt: skip


def _row(b: Any, why: str) -> dict[str, str]:
    """All names of this company in one line. A website that many shops share is left out. The person stands there only when they asked you to
    stop, because another company may have somebody with the same name."""
    site = exclusions.domain(b["website"] or b["domain"] or "")
    name = " ".join(b["contact_name"].split())
    row = {"brand": b["name"], "instagram": exclusions.handle(b["instagram"] or ""), "domain": "" if not site or exclusions._shared(site) else site,
           "email": exclusions._address(b["contact_email"] or ""), "person": name if why in HARD and len(name.split()) > 1 else ""}  # fmt: skip
    return {k: v for k, v in row.items() if v} | {"reason": f"{SAYS[why]}, {clock.today()}"}


def shut_out(conn: sqlite3.Connection, brand_id: int, why: str, reply_id: int = 0, was: tuple[str, str] | None = None) -> None:
    """Puts the company on your list and stops everything that waits for it. What was there before is remembered, so that you can take it back.
    `was` is its place and its words from before, when the caller stopped it already. A list that cannot be changed is raised, and the company is
    stopped in any case."""
    b = db.one(conn, "SELECT * FROM brands WHERE id=?", brand_id)
    before = {r["id"]: [r["status"], r["scout_say"]] for r in db.rows(conn, "SELECT id, status, scout_say FROM brands")}
    before[brand_id] = list(was or before[brand_id])
    known = _noted(conn, brand_id)
    if before[brand_id][0] == "stopped" and known:  # it was shut out before. The first memory counts, but a request to stop is stronger
        if why in HARD:
            db.note(conn, f"shut:{brand_id}", json.dumps(known | {"why": why, "reply": reply_id}))
        return
    conn.execute("UPDATE brands SET status='stopped' WHERE id=?", (brand_id,))
    row, added = _row(b, why), None
    with onboard._LOCK:
        if exclusions.same_key(row) not in {exclusions.same_key(r) for r in exclusions.read()}:
            exclusions.add(**row)
            added = exclusions.read()[-1]
    exclusions.sync(conn)
    now = {r["id"]: r["status"] for r in db.rows(conn, "SELECT id, status FROM brands")}
    old_places = {str(n): old for n, old in before.items() if old[0] != "stopped" and now.get(n) == "stopped"}
    db.note(conn, f"shut:{brand_id}", json.dumps({"row": added, "was": old_places, "why": why, "reply": reply_id}, ensure_ascii=False))


def _noted(conn: sqlite3.Connection, brand_id: int) -> dict[str, Any]:
    try:
        return dict(json.loads(db.note(conn, f"shut:{brand_id}") or "{}"))
    except (ValueError, TypeError):
        return {}


def last(conn: sqlite3.Connection, b: Any) -> dict[str, Any]:
    """{"why", "say", "undo", "reply"} when this company was put on the list here, or nothing. `undo` says if you may take it back."""
    if b["status"] != "stopped" or not (found := _noted(conn, b["id"])):
        return {}
    return {"why": found["why"], "say": SAYS.get(found["why"], ""), "undo": found["why"] not in HARD and bool(found.get("was")), "reply": found.get("reply") or 0}


def take_back(conn: sqlite3.Connection, brand_id: int) -> None:
    """It was no no. Exactly the line that came from here leaves the list, and the company gets its old place back. Texts that were stopped stay stopped."""
    b = db.one(conn, "SELECT * FROM brands WHERE id=?", brand_id)
    if not b or not (now := last(conn, b)):
        raise ValueError("There is nothing to take back here.")
    if not now["undo"]:
        raise ValueError("They asked you to stop. This stays.")
    found = _noted(conn, brand_id)
    if found["row"]:
        onboard.drop_never(found["row"])
    listed = exclusions.read()
    with approval._together(conn):
        for n, (status, say) in found["was"].items():
            one = db.one(conn, "SELECT * FROM brands WHERE id=? AND status='stopped'", int(n))
            if one and not exclusions.hit_person(conn, dict(one), listed):  # another line may still name it
                conn.execute("UPDATE brands SET status=?, scout_say=? WHERE id=?", (status, say, int(n)))
        conn.execute("DELETE FROM note WHERE key=?", (f"shut:{brand_id}",))
    if db.scalar(conn, "SELECT status FROM brands WHERE id=?", brand_id) == "stopped":
        raise ValueError("Another line of your do-not-contact list still names this company, so it stays stopped. You find the list in Settings.")
