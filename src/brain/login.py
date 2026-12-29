"""The helper that works while the app is closed. It is off until you switch it on in Settings.

macOS starts it after your login and then every half hour. Each time it looks if something is due: the backup, the daily round, or emails with
your yes that still wait after you started the sending. Then it ends again. It opens no window and no port. While the app is open it does nothing,
because the app does the work itself."""

from __future__ import annotations

import contextlib
import hashlib
import os
import plistlib
import sqlite3
import subprocess
from pathlib import Path
from typing import Any

from . import clock, db, paths

NAME = "com.perimystic.sales-sq.helper"
EVERY = 1800  # seconds
LATE = 300  # seconds. After its start it should have been here once
GUARDED = ("Documents", "Desktop", "Downloads")  # folders of which macOS keeps programs without a window away


def folder() -> Path:
    return Path.home() / "Library" / "LaunchAgents"


def _launchctl(*words: str) -> int:
    """The only place that talks to macOS about it. Tests put something else here."""
    try:
        return subprocess.run(["/bin/launchctl", *words], capture_output=True, timeout=20, check=False).returncode
    except (OSError, subprocess.TimeoutExpired):  # no answer is a no
        return 1


def label() -> str:
    """A second data folder gets a helper of its own."""
    home = paths.home().absolute()
    return NAME if home == Path.home() / "Perimystic-Sales-SQ-Data" else f"{NAME}-{hashlib.sha256(str(home).encode()).hexdigest()[:8]}"


def file() -> Path:
    return folder() / f"{label()}.plist"


def _seen() -> int:
    """When the helper was here last. ./sales-sq daily writes it down each time, also when it has nothing to do because the app is open."""
    with contextlib.suppress(OSError):
        return int((paths.home() / "helper.seen").stat().st_mtime)
    return 0


def _plan() -> bytes:
    log = str(paths.logs().absolute() / "helper.log")
    return plistlib.dumps({
        "Label": label(), "ProgramArguments": ["/bin/bash", str(paths.ROOT / "sales-sq"), "daily"], "RunAtLoad": True, "StartInterval": EVERY,
        "EnvironmentVariables": {"BRAIN_HOME": str(paths.home().absolute())}, "StandardOutPath": log, "StandardErrorPath": log,
        "ProcessType": "Background", "LowPriorityIO": True, "Nice": 10, "Umask": 0o077,
    })  # fmt: skip


def on(conn: sqlite3.Connection) -> bool:
    return db.note(conn, "helper_on") == "yes"


def switch(conn: sqlite3.Connection, yes: bool) -> None:
    """Only the button in Settings comes here, and the app itself when its folder was moved. A ValueError says why it did not work."""
    where = f"gui/{os.getuid()}"
    _launchctl("bootout", f"{where}/{label()}")  # the old one first. When there is none, this says so and that is fine
    if not yes:
        db.note(conn, "helper_on", "no")
        file().unlink(missing_ok=True)
        return
    paths.logs().mkdir(parents=True, exist_ok=True)
    folder().mkdir(parents=True, exist_ok=True)
    part = file().with_suffix(".partial")
    part.write_bytes(_plan())
    os.replace(part, file())
    db.note(conn, "helper_on", "yes")  # first, because it runs at once and looks if it may
    db.note(conn, "helper_since", str(clock.epoch()))
    if _launchctl("bootstrap", where, str(file())):
        db.note(conn, "helper_on", "no")
        file().unlink(missing_ok=True)
        raise ValueError("macOS did not take the helper, so it stays off. Restart the Mac and try again.")


def repair(conn: sqlite3.Connection) -> None:
    """When the app opens: you moved the app folder, or an update changed the helper. A helper that is off stays off."""
    if on(conn) and (not file().is_file() or file().read_bytes() != _plan()):
        with contextlib.suppress(ValueError):  # Settings shows that it is off now
            switch(conn, True)


def problem(conn: sqlite3.Connection) -> str:
    """Why the helper does not work although it is on, or an empty string."""
    if not on(conn):
        return ""
    if not file().is_file():
        return "The helper is gone from this Mac. Switch it off and on again."
    since = int(db.note(conn, "helper_since") or 0)
    if _seen() >= since or clock.epoch() - since < LATE:
        return ""
    return "The helper never started. " + (
        f"The app folder is in {name}, and macOS keeps such programs out of there. Move the app folder to your home folder, and run Install.command there."
        if (name := _guarded()) else "Switch it off and on again.")  # fmt: skip


def _guarded() -> str:
    with contextlib.suppress(ValueError):
        first = (paths.ROOT.relative_to(Path.home()).parts or ("",))[0]
        return first if first in GUARDED else ""
    return ""


def view(conn: sqlite3.Connection) -> dict[str, Any]:
    seen = _seen()
    return {"on": on(conn), "problem": problem(conn), "seen": clock.iso(seen) if seen else ""}
