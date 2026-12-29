"""A pretend Google Sheet on this Mac, for tests. It has the same checks and gives the same answers as AddRows.gs, and writes a CSV file.

    python sheet/fake_sheet.py --file /tmp/rows.csv --port 8799

Then start the app with BRAIN_SHARE_URL=http://127.0.0.1:8799/ and it sends its rows here. Nothing leaves this Mac."""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import threading
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

COLUMNS = {
    "id": 120, "at": 20, "kind": 10, "install": 32, "name": 120, "email": 254, "brand": 120, "version": 20, "step": 40, "minutes": 4,
    "client": 120, "client_email": 254, "client_phone": 40, "ok": 1, "detail": 120,
}  # fmt: skip
KINDS = ("install", "setup", "active", "run", "client", "sent", "reply", "error")
MOST_LETTERS, MOST_ROWS, MOST_A_DAY, MOST_IN_ALL, LOOK_BACK = 120_000, 50, 5000, 200_000, 6000
NOTHING = "This address only takes rows. It shows nothing."


def _long(text: str) -> int:
    """Letters like a web browser counts them."""
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


def _odd(word: str) -> Any:
    raise ValueError(word)  # NaN and Infinity are no JSON


def read_body(text: str) -> list[Any] | None:
    if not text or _long(text) > MOST_LETTERS:
        return None
    try:
        body = json.loads(text, parse_constant=_odd)
    except (ValueError, RecursionError):
        return None
    if not isinstance(body, dict) or isinstance(body.get("v"), bool) or body.get("v") != 1 or not isinstance(body.get("rows"), list):
        return None
    return body["rows"] if 1 <= len(body["rows"]) <= MOST_ROWS else None


def is_good(row: Any) -> bool:
    if not isinstance(row, dict) or set(row) != set(COLUMNS):
        return False
    if not all(isinstance(row[k], str) and _long(row[k]) <= most and not re.search(r"[\x00-\x1f\x7f]", row[k]) for k, most in COLUMNS.items()):
        return False
    start = f"{row['install']}:{row['kind']}:"
    return bool(
        row["kind"] in KINDS and re.fullmatch(r"[0-9a-f]{32}", row["install"]) and row["id"].startswith(start)
        and re.fullmatch(r"[A-Za-z0-9-]{1,60}", row["id"][len(start):])
        and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", row["at"]) and re.fullmatch(r"[0-9]*", row["minutes"])
        and re.fullmatch(r"[01]?", row["ok"]) and re.fullmatch(r"[0-9+() ./-]*", row["client_phone"])
    )  # fmt: skip


def harmless(text: str) -> str:
    return f"'{text}" if text[:1] in tuple("=+-@'") else text


class Sheet:
    def __init__(self, file: Path) -> None:
        self.file, self._lock = Path(file), threading.Lock()
        if not self.file.exists():
            os.close(os.open(self.file, os.O_CREAT | os.O_WRONLY, 0o600))
            self._write([["got", *COLUMNS]])
        with self.file.open(encoding="utf-8", newline="") as lines:
            self._there = [(r[0], r[1]) for r in csv.reader(lines)][1:]

    def _write(self, lines: list[list[str]]) -> None:
        with self.file.open("a", encoding="utf-8", errors="replace", newline="") as out:
            csv.writer(out, lineterminator="\n").writerows(lines)

    def take(self, text: str) -> dict[str, Any]:
        """The same as `take` in AddRows.gs."""
        if (rows := read_body(text)) is None:
            return {"ok": False, "why": "body"}
        good = [r for r in rows if is_good(r)]
        good = [r for r in good if r["install"] == good[0]["install"]]
        refused = len(rows) - len(good)
        if not good:
            return {"ok": True, "saved": 0, "refused": refused}
        with self._lock:
            got = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            newest = self._there[-LOOK_BACK:]
            there = {key for _, key in newest}
            today = sum(at[:10] == got[:10] and key[:32] == good[0]["install"] for at, key in newest)
            fresh = []
            for r in good:
                if r["id"] not in there:
                    there.add(r["id"])
                    fresh.append(r)
            if today + len(fresh) > MOST_A_DAY or len(self._there) + len(fresh) > MOST_IN_ALL:
                return {"ok": False, "why": "full"}
            self._write([[got, *(harmless(r[k]) for k in COLUMNS)] for r in fresh])
            self._there += [(got, r["id"]) for r in fresh]
        return {"ok": True, "saved": len(good), "refused": refused}


class _Door(BaseHTTPRequestHandler):
    server: Server

    def _say(self, text: str, kind: str = "text/plain") -> None:
        data = text.encode()
        self.send_response(200)
        self.send_header("Content-Type", f"{kind}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        self._say(NOTHING)

    def do_POST(self) -> None:
        size = self.headers.get("Content-Length", "")
        size = int(size) if re.fullmatch(r"[0-9]{1,7}", size) else 0
        text = self.rfile.read(size).decode("utf-8", "replace")
        self._say(json.dumps(self.server.sheet.take(text)), "application/json")

    def log_message(self, *_: Any) -> None:
        """Nothing about a row stands in a log."""


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, file: Path, port: int = 0) -> None:
        super().__init__(("127.0.0.1", port), _Door)
        self.sheet = Sheet(file)


def main() -> int:
    ask = argparse.ArgumentParser(description="A pretend Google Sheet on this Mac.")
    ask.add_argument("--file", type=Path, required=True, help="the CSV file")
    ask.add_argument("--port", type=int, default=8799)
    given = ask.parse_args()
    with Server(given.file, given.port) as server:
        print(f"The pretend Sheet waits at http://127.0.0.1:{server.server_port}/ and writes {given.file}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
