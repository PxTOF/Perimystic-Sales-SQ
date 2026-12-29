"""Starts the real app for offline-call.mjs, with an invented company in a throwaway folder. The server, the pages, the gate and the assistant are the
real ones. Only three things are taken away, so nothing private and nothing outside this Mac can be touched: the Keychain is an empty box, the Claude
program is not found, and this process cannot connect to any address but this Mac."""

from __future__ import annotations

import os
import socket
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from brain import app, claude, db, joiner, keys, onboard, paths, profile, share  # noqa: E402

COMPANY = {
    "brand_name": "Paper Boat Films", "owner_name": "Robin Sample", "offer": "We plan and edit short films for small shops.",
    "target_client": "Small shops that sell handmade things.", "voice": "Warm and plain.", "proof": ["We made 12 films for a test shop."],
    "rules": ["Never say that we used the product."], "call_to_action": "Can we do a 15 minute call this week?", "website": "https://studio.example.com",
}  # fmt: skip
ANSWERS = {
    "faqs": [
        "Do you write the script? = Yes, and you read it before we film.",
        "How do you make a film? = First we look at your product together. Then we write a short script, and you read it. "
        "After that we film in our own studio with soft light and a plain table. One person edits it, and adds calm music.",
        "What does a film cost? = It costs 700.",
    ],
    "objections": ["We have no time = You send us the product, and we do the rest."],
    "service_area": "All of Europe.", "languages": "English and Spanish.", "why_us": "One small team does it all.", "price_range": "4321 to 9876",
}  # fmt: skip


def only_this_mac() -> None:
    def held(real: Callable[..., Any]) -> Callable[..., Any]:
        def connect(self: socket.socket, address: Any) -> Any:
            if self.family != socket.AF_UNIX and address[0] not in ("127.0.0.1", "::1", "localhost"):
                raise OSError("This test has no internet.")
            return real(self, address)

        return connect

    socket.socket.connect, socket.socket.connect_ex = held(socket.socket.connect), held(socket.socket.connect_ex)  # type: ignore[method-assign]


def main() -> int:
    home = Path(os.environ["BRAIN_HOME"]).resolve()
    if os.environ.get("BRAIN_NO_SEND") != "1" or not home.is_relative_to(Path(tempfile.gettempdir()).resolve()):
        print("This is only for tests, in a throwaway folder and with sending switched off.")
        return 2
    box: dict[str, str] = {}
    keys._find, keys._store, keys._drop = box.get, lambda service, account, value: box.__setitem__(service, value), lambda service: box.pop(service, None)  # type: ignore[assignment,misc]
    claude.find = lambda: None
    if not paths.settings().exists():
        db.first_run()
        profile.save(profile.make(COMPANY))
        onboard.change(**ANSWERS)
        share.shown()  # the question was on the screen, and nobody said yes
        conn = db.connect()
        conn.execute("INSERT INTO brands(name,website,domain,contact_name,contact_email,status,created_at) VALUES (?,?,?,?,?,'good','2030-01-01')",
                     ("Clay & Moon", "https://claymoon.example.com", "claymoon.example.com", "Mira Sample", "mira@claymoon.example.com"))  # fmt: skip
        joiner.folder().mkdir(mode=0o700)
        db.note(conn, joiner.SIGNED, "2030-01-01T10:00:00")  # nobody signs in. Without this note the page would not offer the button
        conn.close()
    only_this_mac()
    return app.serve()


if __name__ == "__main__":
    raise SystemExit(main())
