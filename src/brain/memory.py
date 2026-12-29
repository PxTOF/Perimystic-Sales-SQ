"""What the Brain knows from your notes: plain files in the knowledge folder. The search works on this Mac, without internet. A file
whose name starts with "private-" is found here too, but it never goes to an AI. The page Ask your Brain also finds your answers about your company, and it takes new ones."""

from __future__ import annotations

import contextlib
import hashlib
import re
import sqlite3
import unicodedata
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

import httpx

from . import alike, answers, clock, exclusions, lanes, onboard, paths, profile, rules, teach

MOST_BYTES = 1_000_000  # for one file
PIECE = 900  # letters in one piece
MOST_ASKED = 300  # letters of one question
# The hints and examples of the starter notes are not about you, so they are never learned.
_HINT = re.compile(r"^[^\S\n]*>[^\S\n]*(?:tip|example):.*$", re.I | re.M)
_SMALL = frozenset(
    "a an and are as at be but by can did do does for from had has have how i in is it its me my of on or our she that the their them they"
    " this to was we were what when where which who why will with you your".split()
)
SCHEMA = """
CREATE VIRTUAL TABLE IF NOT EXISTS pieces USING fts5(title, text, file UNINDEXED, private UNINDEXED, tokenize='porter unicode61');
CREATE TABLE IF NOT EXISTS learned (one INTEGER PRIMARY KEY CHECK (one=1), print TEXT NOT NULL, files INTEGER NOT NULL);
"""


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


@contextlib.contextmanager
def _opened() -> Iterator[sqlite3.Connection]:
    file = paths.home() / "memory.db"
    file.parent.mkdir(parents=True, exist_ok=True)
    try:
        conn = _open(file)
    except sqlite3.OperationalError:
        raise  # busy or no room: the file itself is good
    except sqlite3.DatabaseError:  # it only holds a copy of the notes, so it can be made again
        file.unlink()
        conn = _open(file)
    try:
        yield conn
    finally:
        conn.close()


def _private(name: Path, real: Path) -> bool:
    return any(p.lower().startswith("private-") for p in (*name.parts, *real.parts))


def _files() -> list[tuple[str, Path, bool]]:
    """(name, real file, private). A link that leads out of the folder is left out."""
    base, out = paths.knowledge(), []
    if not base.is_dir():
        return out
    root = base.resolve()
    for path in sorted(base.rglob("*")):
        name = path.relative_to(base)
        if path.suffix.lower() not in (".md", ".txt") or any(p.startswith(".") for p in name.parts):
            continue
        try:
            real = path.resolve(strict=True)
            if real.is_relative_to(root) and real.is_file() and real.stat().st_size <= MOST_BYTES:
                out.append((str(name), real, _private(name, real.relative_to(root))))
        except (OSError, RuntimeError):  # a broken link, or one that goes in a circle
            continue
    return out


def _cut(text: str) -> Iterator[str]:
    """Pieces of whole paragraphs. A very long paragraph is cut between two words."""
    held = ""
    for part in re.split(r"\n\s*\n", text):
        part = part.strip()
        while len(part) > PIECE:
            at = max(part.rfind(" ", 0, PIECE), part.rfind("\n", 0, PIECE))
            at = at if at > PIECE // 2 else PIECE
            if held:
                yield held
                held = ""
            yield part[:at].strip()
            part = part[at:].strip()
        if held and len(held) + len(part) > PIECE:
            yield held
            held = ""
        held = f"{held}\n\n{part}" if held and part else held or part
    if held:
        yield held


def _pieces(name: str, text: str) -> Iterator[tuple[str, str]]:
    """(title, text) for each heading. A heading with nothing under it says nothing."""
    text = _HINT.sub("", text.replace("\r\n", "\n"))
    top = Path(name).stem.replace("-", " ").replace("_", " ")
    for block in re.split(r"(?m)^(?=#{1,6} )", text):
        head = re.match(r"#{1,6} +(.*)", block)
        body = block[head.end() :] if head else block
        if head and head[0].startswith("# ") and head[1].strip():
            top = head[1].strip()
        title = head[1].strip() if head and head[1].strip() else top
        title = title if title == top else f"{top}: {title}"
        for piece in _cut(body):
            yield title[:200], piece


def _read(real: Path) -> str:
    try:
        return real.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return ""


def learn() -> dict[str, int]:
    """Reads the notes again when one of them changed."""
    found = _files()
    looks = []
    for name, real, private in found:
        try:
            at = real.stat()
            looks.append((name, str(real), private, at.st_mtime_ns, at.st_size, at.st_ino))
        except OSError:
            looks.append((name, "", private, 0, 0, 0))
    mark = hashlib.sha256(repr(looks).encode("utf-8", "replace")).hexdigest()
    with _opened() as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            old = conn.execute("SELECT * FROM learned").fetchone()
            files = old["files"] if old else 0
            if not old or old["print"] != mark:
                conn.execute("DELETE FROM pieces")
                files = 0
                for name, real, private in found:
                    rows = [(title, piece, name, int(private)) for title, piece in _pieces(name, _read(real))]
                    conn.executemany("INSERT INTO pieces(title, text, file, private) VALUES (?,?,?,?)", rows)
                    files += bool(rows)
                conn.execute("INSERT OR REPLACE INTO learned VALUES (1,?,?)", (mark, files))
            chunks = conn.execute("SELECT count(*) FROM pieces").fetchone()[0]
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        conn.execute("COMMIT")
    return {"files": files, "chunks": chunks}


def left_out() -> list[tuple[str, str]]:
    """(name, why) for each note in your folder that the search does not know, so no file is left out without a word."""
    with _opened() as conn:
        known = {r["file"] for r in conn.execute("SELECT DISTINCT file FROM pieces")}
    out, fits = [], {name: real for name, real, _ in _files()}
    for path in sorted(paths.knowledge().rglob("*")) if paths.knowledge().is_dir() else ():
        name = str(path.relative_to(paths.knowledge()))
        if name in known or path.suffix.lower() not in (".md", ".txt") or any(p.startswith(".") for p in Path(name).parts) or path.is_dir():
            continue
        if name not in fits:
            out.append((name, "It is too long, or it is only a link to another folder."))
        else:
            out.append((name, "There is nothing in it but the tips." if _read(fits[name]).strip() else "It is empty, or its letters cannot be read. Save it as plain text, UTF-8."))
    return out


def wipe() -> None:
    """After a note was deleted: learns the notes again, and leaves no old word in the file of the search."""
    learn()
    with _opened() as conn, contextlib.suppress(sqlite3.OperationalError):  # busy: then the old words go with the next note that is deleted
        conn.execute("INSERT INTO pieces(pieces) VALUES ('optimize')")
        conn.execute("VACUUM")


def keep(title: str, text: str, private: bool = False) -> str:
    """Saves one note as a file of its own and gives back the name of the file. It never writes over a file that is there."""
    head, words = " ".join(title.split())[:80], text.replace("\r\n", "\n").strip()
    if not head or not words:
        raise ValueError("Give the note a name and some text.")
    note = f"# {head}\n\n{words}\n".encode("utf-8", "replace")
    if len(note) > MOST_BYTES:  # the search would leave it out
        raise ValueError("This note is too long. Cut it in two.")
    slug = re.sub(r"[^a-z0-9]+", "-", head.lower()).strip("-")[:50] or "note"
    base, n = f"{'private-' if private else ''}note-{clock.today()}-{slug}", 1
    paths.knowledge().mkdir(parents=True, exist_ok=True)
    while True:
        path = paths.knowledge() / f"{base}{f'-{n}' if n > 1 else ''}.md"
        try:
            file = path.open("xb")  # also when another program saves a note with this name right now, only one of the two gets the file
            break
        except FileExistsError:
            n += 1
    try:
        with file:
            file.write(note)
    except OSError:  # no room on the disk
        path.unlink()
        raise
    with contextlib.suppress(sqlite3.Error):  # the note is safe, and the next search learns it
        learn()
    return path.name


_SIGNS = re.compile(r"[?!.,;:\"'`\u00a1\u00bf\u00ab\u00bb\u2018-\u201f\u2026\u0964]+")  # they end a sentence or stand around words


def _same(ask: str) -> str:
    """Two questions are the same when only the signs of a sentence and the big letters differ. The signs of C++ and C# count."""
    return " ".join(_SIGNS.sub(" ", unicodedata.normalize("NFC", ask.casefold())).split())


def _split(line: str) -> tuple[str, str]:
    ask, _, reply = line.partition("=")
    return ask.strip(), reply.strip()


def _asked(ask: str) -> str:
    """One question as it stands in the list. The first = ends the question there, so it holds none itself."""
    if not re.search(r"\w", ask):
        raise ValueError("Write the question first.")
    ask = " ".join(ask.replace("=", " is ").split())
    if len(ask) > MOST_ASKED:
        raise ValueError(f"The question is too long. Use at most {MOST_ASKED} letters.")
    return ask


def known(q: str, me: profile.Profile) -> str:
    """Your answer to exactly this common question, or an empty string."""
    want = _same(q.replace("=", " is "))
    return next((reply for ask, reply in map(_split, me.faqs) if reply and want and _same(ask) == want), "")


def add_answer(conn: sqlite3.Connection, ask: str, reply: str, seen: str = "") -> str:
    """Puts "question = answer" into your common questions, with the same checks and the same lock as on the page of that question. `seen`
    is the mark of the answer that the page showed, so no answer is lost without a word. Raises teach.OnlyForYou when an AI may not know it."""
    ask, reply = _asked(ask), " ".join(reply.split())
    if not re.search(r"\w", reply):
        raise ValueError("Write the answer first.")
    line = f"{ask} = {reply}"
    if len(line) > onboard.MOST_LETTERS:
        raise ValueError(f"Your answer is too long. Use at most {onboard.MOST_LETTERS - len(ask) - 3} letters.")
    with onboard._LOCK:
        me = profile.load()
        lines, old = list(me.faqs), known(ask, me)
        if old == reply:
            return "Your Brain knows this answer already. Nothing changed."
        if old and seen != mark(old):
            raise ValueError(f'There is an answer to this question already: "{old}". Your new words still stand below. To put them in its place, save again.')
        at = next((n for n, x in enumerate(lines) if _same(_split(x)[0]) == _same(ask)), len(lines))
        lines[at : at + 1] = [line]
        if len(lines) > onboard.MOST_LINES:
            raise ValueError(f"Your list of common questions is full. It holds {onboard.MOST_LINES}. Take one off the list first.")
        teach.take(conn, "faqs", {"faqs": "\n".join(lines)})
    said = "Saved. The Writer, Meet and this page can use this answer from now on."
    return f'{said} It takes the place of the old one: "{old}".' if old else said


def mark(reply: str) -> str:
    """The mark of an answer for the form of the page."""
    return onboard.shown({"answer": reply}) if reply else ""


def add_private(conn: sqlite3.Connection, ask: str, reply: str, seen: str = "") -> str:
    """The same as a private note. The search of this page finds it, and no AI ever gets it. An answer to this question that an AI may read
    is taken away, but only when the page showed it."""
    ask = " ".join(ask.split())
    if not re.search(r"\w", ask):
        raise ValueError("Write the question first.")
    if not re.search(r"\w", reply):
        raise ValueError("Write the answer first.")
    said = "Saved as a private note. It stays on this Mac, and no AI ever sees it."
    with onboard._LOCK:
        me = profile.load()
        old, want = known(ask, me), _same(ask.replace("=", " is "))
        if old and seen != mark(old):
            raise ValueError(f'There is an answer to this question already, and an AI may read it: "{old}". Your new words still stand below. To take the old answer away and keep the new words only for you, save again.')
        keep(ask, reply if len(ask) <= 80 else f"{ask}\n\n{reply}", private=True)  # first, so no word is lost
        if not old:
            return said
        teach.take(conn, "faqs", {"faqs": "\n".join(x for x in me.faqs if _same(_split(x)[0]) != want)})
    return f'{said} The old answer is taken out of your common questions: "{old}". An AI may have read it before.'


def words(q: str) -> list[str]:
    """The words of a question that say something. A question of only small words keeps them all."""
    some = [w for w in dict.fromkeys(re.findall(r"\w+", (q or "").casefold())) if w.strip("_")]
    return ([w for w in some if w not in _SMALL] or some)[:30]


def query(some: Iterable[str]) -> str:
    """Only plain words in quote marks reach the search, so no sign in a question is taken for a command."""
    return " OR ".join(f'"{w}"' for w in some)


def _with_answers(conn: sqlite3.Connection) -> None:
    """Your answers of right now stand next to the notes for this one search. They are taken back after it, so the file never keeps them."""
    rows = [(a["title"], part, a["file"], int(a["private"])) for a in answers.pieces() for part in _cut(a["text"])]
    conn.executemany("INSERT INTO pieces(title, text, file, private) VALUES (?,?,?,?)", rows)


def _found(row: sqlite3.Row) -> dict[str, Any]:
    """`to` is the page where you can change it. It is empty for a note."""
    out = dict(row) | {"private": bool(row["private"]), "to": ""}
    if row["file"].startswith(answers.MARK):
        out |= {"title": f"Your answer: {row['title']}", "file": "", "to": f"/ask/questions/{row['file'].removeprefix(answers.MARK)}"}
    return out


def find(q: str, limit: int = 8, wide: bool = False) -> list[dict[str, Any]]:
    """The best pieces of your notes and your answers: {id, title, text, file, private, to}. With `wide`, pieces that only have another word for
    the same thing come after them. Only the page Ask your Brain searches wide, because there you read everything yourself."""
    if not (some := words(q)) or limit < 1:
        return []
    more = [w for w in dict.fromkeys(x for word in some for x in alike.also(word)) if w not in some] if wide else []
    learn()
    with _opened() as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            _with_answers(conn)
            rows: list[sqlite3.Row] = []
            for part in filter(None, (some, more)):  # bm25 cannot weigh single words, so your own words get a search of their own
                known = {r["id"] for r in rows}
                rows += [r for r in conn.execute(
                    "SELECT rowid AS id, title, text, file, private FROM pieces WHERE pieces MATCH ? ORDER BY bm25(pieces, 3.0, 1.0), rowid LIMIT ?",
                    (query(part), limit)) if r["id"] not in known]  # fmt: skip
        finally:
            conn.execute("ROLLBACK")
    return [_found(r) for r in rows[:limit]]


def _stays_here(q: str, found: list[dict[str, Any]]) -> bool:
    """Is the question private too? Yes when something private fits best, when the best answer has a private part, when the question
    names somebody from your do-not-contact list, and when it holds a number of your price range. What cannot be read counts as a yes."""
    best = found[0]
    if best["private"] or not best.get("brand") and any(f["private"] and f["to"] and f["to"] == best["to"] for f in found):
        return True
    try:
        return bool(exclusions.named_in(q) or _sums(q) & _sums(profile.load().price_range))
    except ValueError:
        return True


_sums = teach.sums


def may_leave(found: Iterable[dict[str, Any]]) -> Iterator[dict[str, Any]]:
    """The pieces that an AI may see: not private, and without a name from your do-not-contact list. None when the list cannot be read."""
    try:
        listed = exclusions.read()
    except ValueError:
        return
    yield from (f for f in found if not f["private"] and not exclusions.named_in(f"{f['title']}\n{f['text']}", listed))


def for_ai(q: str, found: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What goes along with the question. When it is empty, no AI is asked, and not even the question leaves this Mac."""
    return [] if not found or _stays_here(q, found) else list(may_leave(found))


def answer(q: str, found: list[dict[str, Any]], *, http: httpx.BaseTransport | None = None) -> list[dict[str, Any]]:
    """Short sentences from an AI, each with the notes it rests on. A sentence without a real note is dropped. Raises lanes.LanesOff."""
    if not (given := {f["id"]: f for f in for_ai(q, found)}):
        return []
    me = profile.load()
    # A number in brackets inside a note must not look like the start of another note.
    plain = lambda text: re.sub(r"\[(\d+)\]", r"(\1)", lanes.masked(" ".join(text.split())))
    said = lanes.ask("ask_brain", "ask_brain.v1", {
        "owner_name": me.owner_name or "the owner", "brand_name": me.brand_name or "a small company", "question": lanes.masked(" ".join(q.split()))[:300],
        "notes": "\n".join(f"[{i}] {plain(f['title'])}: {plain(f['text'])}" for i, f in given.items()),
    }, http=http)  # fmt: skip
    if lanes.orders(said):
        return []
    out: list[dict[str, Any]] = []
    claims = said.get("claims")
    for c in claims[:8] if isinstance(claims, list) else []:
        if not isinstance(c, dict) or not isinstance(c.get("text"), str) or not isinstance(c.get("chunk_ids"), list):
            continue
        ids = list(dict.fromkeys(i for i in c["chunk_ids"] if type(i) is int and i in given))
        text = re.sub(r"\s*[\u2012-\u2015]+\s*", ", ", " ".join(c["text"].split()))[:600]
        if not text or not ids or len(ids) != len(set(map(str, c["chunk_ids"]))):
            continue
        if rules.numbers(text) - rules.numbers("\n".join(f"{given[i]['title']}\n{given[i]['text']}" for i in ids)):
            continue  # a number that stands in none of its notes
        out.append({"text": text, "chunk_ids": ids, "from": [given[i] for i in ids]})
    return out
