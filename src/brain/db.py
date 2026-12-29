"""The one small database on this Mac. The database itself refuses a send without a yes, and a change of a text after the yes."""

from __future__ import annotations

import contextlib
import logging
import os
import shutil
import sqlite3
import zlib
from collections.abc import Callable
from contextvars import ContextVar
from typing import Any

from . import clock, paths

log = logging.getLogger("brain.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS brands (id INTEGER PRIMARY KEY, name TEXT NOT NULL, website TEXT NOT NULL DEFAULT '',
  domain TEXT NOT NULL DEFAULT '', instagram TEXT NOT NULL DEFAULT '', category TEXT NOT NULL DEFAULT '', city TEXT NOT NULL DEFAULT '',
  contact_name TEXT NOT NULL DEFAULT '', contact_role TEXT NOT NULL DEFAULT '', contact_email TEXT NOT NULL DEFAULT '',
  notes TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'new' CHECK (status IN ('new','good','no','stopped')),
  scouted_at TEXT, scout_say TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL);
CREATE UNIQUE INDEX IF NOT EXISTS one_domain ON brands(domain) WHERE domain<>'';
CREATE TABLE IF NOT EXISTS facts (id INTEGER PRIMARY KEY, brand_id INTEGER NOT NULL REFERENCES brands(id) ON DELETE CASCADE,
  kind TEXT NOT NULL, text TEXT NOT NULL, source TEXT NOT NULL, created_at TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
  UNIQUE (brand_id, text));
CREATE TABLE IF NOT EXISTS drafts (id INTEGER PRIMARY KEY, brand_id INTEGER NOT NULL REFERENCES brands(id),
  kind TEXT NOT NULL CHECK (kind IN ('first','followup','reply')), parent_id INTEGER REFERENCES drafts(id),
  to_email TEXT NOT NULL DEFAULT '', subject TEXT NOT NULL, body TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'ready' CHECK (status IN ('ready','approved','sent','parked','rejected','blocked')),
  approved_mark TEXT, approved_at TEXT, send_on TEXT NOT NULL DEFAULT '', sent_at TEXT, sent_via TEXT NOT NULL DEFAULT '',
  why TEXT NOT NULL DEFAULT '', made_by TEXT NOT NULL DEFAULT 'you', audit_json TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,
  CHECK (kind<>'reply' OR status NOT IN ('approved','sent')),
  CHECK (status NOT IN ('approved') OR (approved_mark IS NOT NULL AND approved_at IS NOT NULL)));
CREATE TRIGGER IF NOT EXISTS locked_text BEFORE UPDATE OF subject, body, to_email, brand_id, kind, parent_id ON drafts
  WHEN old.status IN ('approved','sent') BEGIN SELECT RAISE(ABORT, 'This text is locked. Take back the yes first.'); END;
CREATE TRIGGER IF NOT EXISTS yes_only_from_ready BEFORE UPDATE OF status ON drafts
  WHEN new.status='approved' AND old.status<>'ready' BEGIN SELECT RAISE(ABORT, 'Only a text that waits for a yes can get one.'); END;
CREATE TRIGGER IF NOT EXISTS no_born_yes BEFORE INSERT ON drafts
  WHEN new.status IN ('approved','sent') BEGIN SELECT RAISE(ABORT, 'A new text never starts with a yes.'); END;
CREATE TRIGGER IF NOT EXISTS sent_needs_yes BEFORE UPDATE OF status ON drafts
  WHEN new.status='sent' AND old.status<>'approved' BEGIN SELECT RAISE(ABORT, 'Only a text with a yes can be sent.'); END;
CREATE TRIGGER IF NOT EXISTS sent_stays BEFORE UPDATE OF status ON drafts
  WHEN old.status='sent' AND new.status<>'sent' BEGIN SELECT RAISE(ABORT, 'This email was already sent.'); END;
CREATE TABLE IF NOT EXISTS replies (id INTEGER PRIMARY KEY, brand_id INTEGER NOT NULL REFERENCES brands(id), text TEXT NOT NULL,
  created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS answer_of (draft_id INTEGER PRIMARY KEY REFERENCES drafts(id) ON DELETE CASCADE,
  reply_id INTEGER NOT NULL REFERENCES replies(id) ON DELETE CASCADE, idea TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS steps (id INTEGER PRIMARY KEY, who TEXT NOT NULL, state TEXT NOT NULL, say TEXT NOT NULL,
  brand TEXT NOT NULL DEFAULT '', at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS note (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

# Your yes to the Terms and Conditions: which version, when, a fingerprint of the words, and if it switched sharing on (see terms.py).
SCHEMA += """
CREATE TABLE IF NOT EXISTS accepted (version TEXT PRIMARY KEY, at TEXT NOT NULL, words TEXT NOT NULL, sharing INTEGER NOT NULL);
"""

# Messages for Instagram and LinkedIn that you copy and send yourself. They have their own table, so the Sender can never send one.
SCHEMA += """
CREATE TABLE IF NOT EXISTS messages (id INTEGER PRIMARY KEY, brand_id INTEGER NOT NULL REFERENCES brands(id),
  channel TEXT NOT NULL CHECK (channel IN ('instagram','linkedin')), to_name TEXT NOT NULL DEFAULT '', body TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'ready' CHECK (status IN ('ready','approved','sent','rejected','blocked')),
  approved_mark TEXT, approved_at TEXT, sent_at TEXT, why TEXT NOT NULL DEFAULT '', made_by TEXT NOT NULL DEFAULT 'you',
  fact_ids TEXT NOT NULL DEFAULT '[]', created_at TEXT NOT NULL,
  CHECK (status<>'approved' OR (approved_mark IS NOT NULL AND approved_at IS NOT NULL)));
CREATE TRIGGER IF NOT EXISTS message_no_born_yes BEFORE INSERT ON messages
  WHEN new.status IN ('approved','sent') BEGIN SELECT RAISE(ABORT, 'A new text never starts with a yes.'); END;
CREATE TRIGGER IF NOT EXISTS message_yes_only_from_ready BEFORE UPDATE OF status ON messages
  WHEN new.status='approved' AND old.status<>'ready' BEGIN SELECT RAISE(ABORT, 'Only a text that waits for a yes can get one.'); END;
CREATE TRIGGER IF NOT EXISTS message_no_born_mark BEFORE INSERT ON messages
  WHEN new.approved_mark IS NOT NULL BEGIN SELECT RAISE(ABORT, 'A new text never starts with a yes.'); END;
CREATE TRIGGER IF NOT EXISTS message_mark_only_with_yes BEFORE UPDATE OF approved_mark ON messages
  WHEN new.approved_mark IS NOT NULL AND new.approved_mark IS NOT old.approved_mark AND new.status<>'approved'
  AND NOT (old.approved_mark IS NOT NULL AND new.body='') BEGIN SELECT RAISE(ABORT, 'Only a yes can leave this mark.'); END;
CREATE TRIGGER IF NOT EXISTS message_locked_words BEFORE UPDATE OF body, to_name, brand_id, channel ON messages
  WHEN (old.status IN ('approved','sent') OR old.approved_mark IS NOT NULL) AND NOT (old.status IN ('sent','blocked') AND new.body='' AND new.to_name=''
  AND new.brand_id=old.brand_id AND new.channel=old.channel) BEGIN SELECT RAISE(ABORT, 'This text is locked. Take back the yes first.'); END;
CREATE TRIGGER IF NOT EXISTS message_sent_after_yes BEFORE UPDATE OF status ON messages
  WHEN new.status='sent' AND old.status NOT IN ('approved','sent') AND NOT (old.status='blocked' AND old.approved_mark IS NOT NULL)
  BEGIN SELECT RAISE(ABORT, 'Only a text with a yes can be sent.'); END;
CREATE TRIGGER IF NOT EXISTS message_sent_stays BEFORE UPDATE OF status ON messages
  WHEN old.status='sent' AND new.status<>'sent' BEGIN SELECT RAISE(ABORT, 'This message was already sent.'); END;
CREATE TABLE IF NOT EXISTS linkedin (brand_id INTEGER PRIMARY KEY REFERENCES brands(id) ON DELETE CASCADE, name TEXT NOT NULL, at TEXT NOT NULL);
"""
# Two of these were changed. The new ones above have other names and come first, so an older data file gets them too and is never without one.
SCHEMA += """
DROP TRIGGER IF EXISTS message_locked_text;
DROP TRIGGER IF EXISTS message_sent_needs_yes;
"""

# How big a brand is. The result is never saved, because you can change your range at any time.
SCHEMA += """
CREATE TABLE IF NOT EXISTS sizes (brand_id INTEGER PRIMARY KEY REFERENCES brands(id) ON DELETE CASCADE, evidence TEXT NOT NULL,
  amount INTEGER NOT NULL CHECK (amount>0), currency TEXT NOT NULL DEFAULT '', source TEXT NOT NULL, at TEXT NOT NULL,
  by_hand INTEGER NOT NULL DEFAULT 0, active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS size_looks (brand_id INTEGER PRIMARY KEY REFERENCES brands(id) ON DELETE CASCADE, mark TEXT NOT NULL, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS followers (brand_id INTEGER PRIMARY KEY REFERENCES brands(id) ON DELETE CASCADE, number INTEGER NOT NULL CHECK (number>=0),
  source TEXT NOT NULL, day TEXT NOT NULL);
"""

# The live call helper. A suggestion for a call has the same lock as a message: no yes at birth, and no new words after the yes.
SCHEMA += """
CREATE TABLE IF NOT EXISTS calls (id INTEGER PRIMARY KEY, brand_id INTEGER REFERENCES brands(id) ON DELETE CASCADE, link TEXT NOT NULL DEFAULT '',
  kind TEXT NOT NULL, told_at TEXT, started_at TEXT NOT NULL, ended_at TEXT, noted INTEGER NOT NULL DEFAULT 0);
CREATE UNIQUE INDEX IF NOT EXISTS one_open_call ON calls((ended_at IS NULL)) WHERE ended_at IS NULL;
CREATE TABLE IF NOT EXISTS call_lines (id INTEGER PRIMARY KEY, call_id INTEGER NOT NULL REFERENCES calls(id) ON DELETE CASCADE,
  who TEXT NOT NULL CHECK (who IN ('them','me','heard','note')), name TEXT NOT NULL DEFAULT '', text TEXT NOT NULL, yours TEXT NOT NULL DEFAULT '[]',
  ai TEXT NOT NULL DEFAULT 'no' CHECK (ai IN ('no','open','asked')), at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS lines_of_call ON call_lines(call_id);
CREATE TABLE IF NOT EXISTS call_says (id INTEGER PRIMARY KEY, call_id INTEGER NOT NULL REFERENCES calls(id) ON DELETE CASCADE,
  line_id INTEGER NOT NULL REFERENCES call_lines(id) ON DELETE CASCADE, body TEXT NOT NULL, made_by TEXT NOT NULL, known INTEGER NOT NULL DEFAULT 0,
  source TEXT NOT NULL DEFAULT '', source_to TEXT NOT NULL DEFAULT '', why TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'ready' CHECK (status IN ('ready','approved','said','rejected')), approved_mark TEXT, approved_at TEXT, created_at TEXT NOT NULL,
  CHECK (status NOT IN ('approved','said') OR (approved_mark IS NOT NULL AND approved_at IS NOT NULL)));
CREATE INDEX IF NOT EXISTS says_of_line ON call_says(line_id);
CREATE TRIGGER IF NOT EXISTS say_no_born_yes BEFORE INSERT ON call_says
  WHEN new.status<>'ready' OR new.approved_mark IS NOT NULL BEGIN SELECT RAISE(ABORT, 'A new text never starts with a yes.'); END;
CREATE TRIGGER IF NOT EXISTS say_yes_only_from_ready BEFORE UPDATE OF status ON call_says
  WHEN new.status='approved' AND old.status NOT IN ('ready','approved') BEGIN SELECT RAISE(ABORT, 'Only a text that waits for a yes can get one.'); END;
CREATE TRIGGER IF NOT EXISTS say_mark_only_with_yes BEFORE UPDATE OF approved_mark ON call_says
  WHEN new.approved_mark IS NOT NULL AND new.approved_mark IS NOT old.approved_mark AND NOT (old.status='ready' AND new.status='approved')
  BEGIN SELECT RAISE(ABORT, 'Only a yes can leave this mark.'); END;
CREATE TRIGGER IF NOT EXISTS say_locked_words BEFORE UPDATE OF body, call_id, line_id ON call_says
  WHEN old.status IN ('approved','said') OR old.approved_mark IS NOT NULL OR new.status IN ('approved','said')
  BEGIN SELECT RAISE(ABORT, 'This text is locked. Take back the yes first.'); END;
CREATE TRIGGER IF NOT EXISTS say_said_after_yes BEFORE UPDATE OF status ON call_says
  WHEN new.status='said' AND old.status NOT IN ('approved','said') BEGIN SELECT RAISE(ABORT, 'Only a text with a yes can be marked as said.'); END;
CREATE TRIGGER IF NOT EXISTS say_said_stays BEFORE UPDATE OF status ON call_says
  WHEN old.status='said' AND new.status<>'said' BEGIN SELECT RAISE(ABORT, 'You said this already.'); END;
"""

# The assistant that joins a call: how each of these calls went, and each text that it spoke, wanted to speak or was not allowed to speak.
SCHEMA += """
CREATE TABLE IF NOT EXISTS joins (call_id INTEGER PRIMARY KEY REFERENCES calls(id) ON DELETE CASCADE, state TEXT NOT NULL, why TEXT NOT NULL DEFAULT '',
  talks TEXT NOT NULL CHECK (talks IN ('itself','first','never')), muted INTEGER NOT NULL DEFAULT 0, intro_at TEXT, left_at TEXT,
  note TEXT NOT NULL DEFAULT '', note_mark TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS spoken (id INTEGER PRIMARY KEY, call_id INTEGER NOT NULL REFERENCES calls(id) ON DELETE CASCADE,
  line_id INTEGER REFERENCES call_lines(id) ON DELETE CASCADE, kind TEXT NOT NULL, body TEXT NOT NULL,
  basis TEXT NOT NULL CHECK (basis IN ('fixed','saved','yes')), source TEXT NOT NULL DEFAULT '', source_to TEXT NOT NULL DEFAULT '',
  state TEXT NOT NULL DEFAULT 'queued' CHECK (state IN ('queued','said','cut','refused')), at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS spoken_in_call ON spoken(call_id);
"""

# What a search on the internet found: each website one time, and what became of it. And which searches were asked, so none is asked again too soon.
SCHEMA += """
CREATE TABLE IF NOT EXISTS leads (domain TEXT PRIMARY KEY, name TEXT NOT NULL, website TEXT NOT NULL, city TEXT NOT NULL DEFAULT '',
  kind TEXT NOT NULL DEFAULT '', via TEXT NOT NULL DEFAULT '', source TEXT NOT NULL DEFAULT '', at TEXT NOT NULL,
  state TEXT NOT NULL DEFAULT 'waits' CHECK (state IN ('waits','added','left')), why TEXT NOT NULL DEFAULT '',
  brand_id INTEGER REFERENCES brands(id) ON DELETE SET NULL);
CREATE INDEX IF NOT EXISTS lead_of_brand ON leads(brand_id);
CREATE TABLE IF NOT EXISTS searches (key TEXT PRIMARY KEY, found INTEGER NOT NULL, at TEXT NOT NULL);
"""

# What an AI wrote about a finished call after your click, checked against the lines. `text` is the draft that you read and copy.
SCHEMA += """
CREATE TABLE IF NOT EXISTS call_sums (call_id INTEGER PRIMARY KEY REFERENCES calls(id) ON DELETE CASCADE, body TEXT NOT NULL, text TEXT NOT NULL,
  made_by TEXT NOT NULL, at TEXT NOT NULL);
"""

# Other wordings of your common questions, each one saved by you. `ask` is the question without its signs, as memory._same writes it.
SCHEMA += """
CREATE TABLE IF NOT EXISTS answer_ways (ask TEXT NOT NULL, way TEXT NOT NULL, at TEXT NOT NULL, PRIMARY KEY (ask, way));
"""

# Answers that an AI found in a text that you pasted. Each one waits for your Save or your No, and then it is deleted here.
SCHEMA += """
CREATE TABLE IF NOT EXISTS teach_ideas (id INTEGER PRIMARY KEY, box TEXT NOT NULL, text TEXT NOT NULL, quote TEXT NOT NULL, at TEXT NOT NULL);
"""


# Which domains take email. Only the domain is kept, no address.
SCHEMA += """
CREATE TABLE IF NOT EXISTS mail_domains (domain TEXT PRIMARY KEY, ok INTEGER NOT NULL, at TEXT NOT NULL);
"""


# What you answered to a small question about one company, so nobody asks it again. For example: is it the same as one on your do-not-contact list?
SCHEMA += """
CREATE TABLE IF NOT EXISTS asks (id INTEGER PRIMARY KEY, brand_id INTEGER NOT NULL REFERENCES brands(id) ON DELETE CASCADE, kind TEXT NOT NULL,
  candidate TEXT NOT NULL, answer TEXT NOT NULL CHECK (answer IN ('yes','no')), at TEXT NOT NULL, UNIQUE (brand_id, kind, candidate));
"""


# Small questions about one company that wait for you. Your answers stand in asks.
SCHEMA += """
CREATE TABLE IF NOT EXISTS doubts (id INTEGER PRIMARY KEY, brand_id INTEGER NOT NULL REFERENCES brands(id) ON DELETE CASCADE, kind TEXT NOT NULL,
  candidate TEXT NOT NULL, context TEXT NOT NULL DEFAULT '', source TEXT NOT NULL DEFAULT '', at TEXT NOT NULL, UNIQUE (brand_id, kind, candidate));
"""


# Addresses from which an email came back. The company said nothing, so it can still get a message or an email to another address.
SCHEMA += """
CREATE TABLE IF NOT EXISTS bad_emails (mailbox TEXT PRIMARY KEY, why TEXT NOT NULL DEFAULT '', at TEXT NOT NULL);
"""


# Websites that asked the app to wait. Until then it does not knock there again.
SCHEMA += """
CREATE TABLE IF NOT EXISTS site_rest (domain TEXT PRIMARY KEY, until TEXT NOT NULL, status INTEGER NOT NULL);
"""


# What somebody wrote back while you do not know their company yet. It stops nothing. When you choose the company, it moves to replies and is deleted here.
SCHEMA += """
CREATE TABLE IF NOT EXISTS loose_replies (id INTEGER PRIMARY KEY, text TEXT NOT NULL, channel TEXT NOT NULL, at TEXT NOT NULL);
"""


# Columns that came later: (table, column, how it is made). A database of an older version gets them when the app opens. Nothing is lost.
LATER: list[tuple[str, str, str]] = [
    ("brands", "look_tries", "INTEGER NOT NULL DEFAULT 0"),  # how often its website was down when Scout came, one time after the other
    ("brands", "next_try", "TEXT NOT NULL DEFAULT ''"),  # not before this time. Empty: at once
    ("brands", "contact_source", "TEXT NOT NULL DEFAULT ''"),  # the page where Scout found the address, or "you"
    ("brands", "contact_found_at", "TEXT NOT NULL DEFAULT ''"),
    ("facts", "quote", "TEXT NOT NULL DEFAULT ''"),  # the words of the page: the proof of the fact, or what stands around a name
    ("facts", "how", "TEXT NOT NULL DEFAULT ''"),  # code or ai: who read it on the website. Only such a fact is taken back when the page changes
    ("facts", "day", "TEXT NOT NULL DEFAULT ''"),  # the day of a piece of news, as the page or the shop says it
    ("facts", "gone_at", "TEXT NOT NULL DEFAULT ''"),  # when the website did not say it any more. A fact that you removed has none
    ("brands", "instagram_source", "TEXT NOT NULL DEFAULT ''"),  # the page where Scout found the Instagram name
    ("drafts", "fact_ids", "TEXT NOT NULL DEFAULT '[]'"),  # the facts that stand behind this email
    ("messages", "audit_json", "TEXT NOT NULL DEFAULT ''"),  # what the Auditor found in this message
    ("replies", "done_at", "TEXT NOT NULL DEFAULT ''"),  # when you said that you answered it
    ("replies", "channel", "TEXT NOT NULL DEFAULT 'email'"),  # where they answered
]


# It changes with every new table or column, so a new version of the app knows that the database is from an older one.
FORM = zlib.crc32(repr((SCHEMA, LATER)).encode()) & 0x7FFFFFFF


def _keep_old(conn: sqlite3.Connection) -> None:
    """A new version of the app is about to change this database. First it keeps a copy as it was, the newest 2. Without room for it the app opens anyway,
    because a new version only adds something."""
    if not one(conn, "SELECT 1 FROM sqlite_master LIMIT 1"):
        return
    folder = paths.home() / "backups"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        folder.chmod(0o700)
        if shutil.disk_usage(folder).free < 3 * paths.database().stat().st_size:
            raise OSError("There is not enough free space.")
        file = folder / f"before-update-{clock.now():%Y%m%d-%H%M%S}.db"
        os.close(os.open(file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        with contextlib.closing(sqlite3.connect(file)) as copy:
            conn.backup(copy)
            copy.execute("PRAGMA journal_mode=DELETE")
        for old in sorted(folder.glob("before-update-*.db"), reverse=True)[2:]:
            old.unlink(missing_ok=True)
    except FileExistsError:  # another part of the app makes the same copy in this second
        pass
    except (OSError, sqlite3.Error):
        log.exception("There is no copy of the database from before the update")


def _add_later(conn: sqlite3.Connection) -> None:
    for table, column, kind in LATER:
        if column in {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}:
            continue
        try:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
        except sqlite3.OperationalError as exc:  # another part of the app made it in the same moment
            if "duplicate column" not in str(exc):
                raise


def connect() -> sqlite3.Connection:
    file = paths.database()
    file.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(file, timeout=20, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA journal_mode=WAL")
    new = scalar(conn, "PRAGMA user_version") != FORM
    if new:
        _keep_old(conn)
    conn.executescript(SCHEMA)
    _add_later(conn)
    if new:
        conn.execute(f"PRAGMA user_version={FORM}")
    file.chmod(0o600)
    return conn


def one(conn: sqlite3.Connection, sql: str, *args: Any) -> sqlite3.Row | None:
    return conn.execute(sql, args).fetchone()


def rows(conn: sqlite3.Connection, sql: str, *args: Any) -> list[sqlite3.Row]:
    return conn.execute(sql, args).fetchall()


def scalar(conn: sqlite3.Connection, sql: str, *args: Any) -> Any:
    row = conn.execute(sql, args).fetchone()
    return row[0] if row else None


def note(conn: sqlite3.Connection, key: str, value: str | None = None) -> str:
    """Reads one small remembered value, or saves it."""
    if value is None:
        return scalar(conn, "SELECT value FROM note WHERE key=?", key) or ""
    conn.execute("INSERT OR REPLACE INTO note VALUES (?,?)", (key, value))
    return value


def wrote_back(conn: sqlite3.Connection, brand_id: int) -> bool:
    """Did somebody of this brand answer? When their words were deleted, a note without any words still knows it."""
    return bool(one(conn, "SELECT 1 FROM replies WHERE brand_id=?", brand_id) or note(conn, f"wrote_back:{brand_id}"))


def step(conn: sqlite3.Connection, who: str, say: str, state: str = "done", brand: str = "") -> None:
    """One line for the Today page. state is done, found or stuck. The list keeps the newest 3000."""
    conn.execute("INSERT INTO steps(who,state,say,brand,at) VALUES (?,?,?,?,?)", (who, state, say[:400], brand, clock.iso()))
    conn.execute("DELETE FROM steps WHERE id <= (SELECT max(id) FROM steps) - 3000")


# Long work says here what it does now: a label and the helper. Only the slow work of the app listens, for the page Live.
tell: ContextVar[Callable[[str, str], None]] = ContextVar("tell", default=lambda label, who: None)


def first_run() -> None:
    """Makes the private folder with empty starter files. It never writes over a file that is there."""
    base = paths.home()
    for folder in (base, paths.knowledge(), paths.logs()):
        folder.mkdir(parents=True, exist_ok=True)
    base.chmod(0o700)
    # With a database or settings this is no first run. A list that is gone then was lost, and an empty one would open the gate for everybody.
    if not any(file.exists() for file in (paths.exclusions(), paths.database(), paths.settings(), base / "connect.json")):
        paths.exclusions().write_text("brand,instagram,domain,email,person,reason\n", encoding="utf-8")
    if not any(paths.knowledge().iterdir()):
        for file in sorted((paths.starter() / "knowledge").glob("*.md")):
            shutil.copyfile(file, paths.knowledge() / file.name)
    connect().close()
