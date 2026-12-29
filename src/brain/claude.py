"""Claude Code on this Mac. For one small text task the app starts your own Claude Code, gives it the words and reads the answer.

You install it and you sign in to it, in its own window. The app never asks for your password and never reads your sign-in. Claude gets no
tools here: it cannot open a file, run a command or go online for this app. It only gets words and gives words back."""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import IO, Any

from . import paths

INSTALL = "curl -fsSL https://claude.ai/install.sh | bash"  # the way that Anthropic recommends
SIGN_IN = "claude auth login"
UPDATE = "claude update"
FRESH = "~/.local/bin/claude"  # where INSTALL puts it. Terminal does not always find it there by its name alone
# An app that the Mac opens does not get the PATH of your Terminal, so the usual places are searched too.
PLACES = (
    FRESH, "~/.claude/local/claude", "/opt/homebrew/bin/claude", "/usr/local/bin/claude", "~/.local/node*/bin/claude",
    "~/.nvm/versions/node/*/bin/claude", "~/.volta/bin/claude", "~/.bun/bin/claude", "~/.npm-global/bin/claude", "~/.npm-packages/bin/claude",
    "~/Library/pnpm/claude", "~/.asdf/shims/claude", "~/.local/share/mise/shims/claude", "~/.local/share/fnm/node-versions/*/installation/bin/claude",
)  # fmt: skip
SYSTEM_PATH = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
MOST_BYTES = 4_000_000
# No tools, no servers, no settings, no memory and no saved session: only these words go in, and only words come out.
FLAGS = ("--tools", "", "--disallowedTools", "mcp__*", "--strict-mcp-config", "--setting-sources", "", "--disable-slash-commands",
         "--no-session-persistence", "--output-format", "json")  # fmt: skip


class Off(Exception):
    """Claude gave no answer. `why` is one of the keys of WHY. Nothing that Claude Code said is repeated, because it can hold your account."""

    def __init__(self, why: str, back: str = "") -> None:
        super().__init__(WHY[why])
        self.why, self.back = why, back  # back: when a full plan opens again, like 3pm


WHY = {
    "missing": "Claude Code is not on this Mac",
    "signed out": "Claude Code is not signed in",
    "limit": "the limit of your Claude plan is reached",
    "credit": "your Claude account has no credit left",
    "model": "this Claude model is not in your plan",
    "old": "this Claude Code is too old",
    "busy": "Claude is busy now",
    "slow": "too slow",
    "waits": "Claude still works on something else",
    "odd": "Claude Code did not give an answer",
}


def find() -> Path | None:
    """The claude program, or nothing. Nothing is started here."""
    if (known := shutil.which("claude")) and os.path.isabs(known):
        return Path(known)
    version = lambda one: [int(n) for n in re.findall(r"\d+", str(one))]  # as numbers, because as words 9 would come after 20
    for place in PLACES:
        at = Path(place).expanduser()
        root = Path(at.anchor)
        for one in sorted(root.glob(str(at.relative_to(root))), key=version, reverse=True):  # the newest first
            if one.is_file() and os.access(one, os.X_OK):
                return one
    return None


def _env(program: Path) -> dict[str, str]:
    """Only what Claude Code needs to find your sign-in. A paid API key that lies around in the environment is never passed on."""
    kept = {k: os.environ[k] for k in ("HOME", "USER", "LOGNAME", "LANG", "TMPDIR", "CLAUDE_CONFIG_DIR") if os.environ.get(k)}
    return kept | {"PATH": f"{program.parent}:{SYSTEM_PATH}", "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1"}


def _run(words: list[str], *, given: str = "", cwd: Path | None = None, seconds: float) -> tuple[int, str, str]:
    """(exit code, answer, complaint). When it takes too long or talks without an end, the program and everything it started is ended."""
    program, until = find(), time.monotonic() + seconds
    if not program:
        raise Off("missing")
    try:
        # Files that have no name, and no pipes: so a huge answer does not fill the memory, and nobody waits for a child that goes on alone.
        with tempfile.TemporaryFile() as into, tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
            into.write(given.encode())
            into.seek(0)
            running = subprocess.Popen(
                [str(program), *words], stdin=into, stdout=out, stderr=err, cwd=cwd or "/", env=_env(program), start_new_session=True
            )
            try:
                code = _wait(running, until, lambda: os.fstat(out.fileno()).st_size + os.fstat(err.fileno()).st_size)
            except BaseException:
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.killpg(running.pid, signal.SIGKILL)
                running.wait()
                raise
            return code, _read(out), _read(err)[:2000]
    except OSError:
        raise Off("odd") from None


def _wait(running: subprocess.Popen[bytes], until: float, size: Callable[[], int]) -> int:
    while True:
        try:
            return running.wait(timeout=0.2)
        except subprocess.TimeoutExpired:
            if size() > MOST_BYTES:
                raise Off("odd") from None
            if time.monotonic() > until:
                raise Off("slow") from None


def _read(file: IO[bytes]) -> str:
    file.seek(0)
    said = file.read(MOST_BYTES + 1)
    if len(said) > MOST_BYTES:
        raise Off("odd")
    return said.decode("utf-8", "replace")


def _object(text: str) -> dict[str, Any]:
    try:
        found = json.loads(text)
    except (ValueError, RecursionError):
        return {}
    if isinstance(found, list) and found:  # Claude Code can be set to tell every step. Then the answer is the last one
        found = found[-1]
    return found if isinstance(found, dict) else {}


# Is it there, and are you signed in? ------------------------------------------------------------------------------------


def status() -> dict[str, Any]:
    """{"state", "plan", "pays"}. state is missing, out, in or odd. Your name, address and company are in the answer of Claude Code, and
    they are thrown away right here."""
    out: dict[str, Any] = {"state": "missing", "plan": "", "pays": False}
    if not find():
        return out
    try:
        _, said, _ = _run(["auth", "status"], seconds=15)
    except Off:
        return out | {"state": "odd"}
    found = _object(said)
    if not isinstance(found.get("loggedIn"), bool):
        return out | {"state": "odd"}
    if not found["loggedIn"]:
        return out | {"state": "out"}
    plan = found.get("subscriptionType")
    plan = plan.title() if isinstance(plan, str) and re.fullmatch(r"[A-Za-z]{2,20}", plan) else ""
    return {"state": "in", "plan": plan, "pays": found.get("authMethod") != "claude.ai"}


# One small text task -----------------------------------------------------------------------------------------------------


@contextmanager
def _turn(until: float) -> Iterator[None]:
    """One Claude at a time, for the app and for the commands together. Each one takes some hundred MB of memory."""
    file = paths.home() / ".claude.lock"
    file.parent.mkdir(parents=True, exist_ok=True)
    with file.open("a") as lock:
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > until - 3:
                    raise Off("waits") from None
                time.sleep(0.2)
        yield


def _why(code: Any, said: str) -> Off:
    """Sorts a refusal into one of our own words. The words of Claude Code are read here and then dropped."""
    low = said.lower()
    if "credit balance" in low:  # an account that pays for each use
        return Off("credit")
    if code in (401, 403) or re.search(r"/login|\blog[- ]?in\b|logged in|\bsign[- ]?in\b|authenticat|oauth", low):
        return Off("signed out")
    if code == 404 or "selected model" in low:
        return Off("model")
    back = re.search(r"resets? (?:at |on )?((?:[A-Z][a-z]{2} \d{1,2},? (?:at )?)?\d{1,2}(?::\d\d)? ?(?i:[ap]m))\b", said)
    if back or re.search(r"\blimit\b", low) and "rate limit" not in low:
        return Off("limit", back[1] if back else "")
    if code == 429 or isinstance(code, int) and code >= 500 or re.search(r"overloaded|rate limit|connect|network|timed? ?out", low):
        return Off("busy")
    return Off("odd")


def ask(system: str, user: str, model: str, seconds: float) -> tuple[str, str]:
    """(answer, model). Both texts are data for Claude Code: it opens a file when it reads @ and a path, so no @ ever goes in."""
    until = time.monotonic() + seconds
    plain = lambda text: text.encode("utf-8", "replace").decode("utf-8").replace("@", "\uff20")
    try:
        with _turn(until), tempfile.TemporaryDirectory(prefix="sales-sq-", ignore_cleanup_errors=True) as folder:  # only you can open it
            empty, orders = Path(folder) / "empty", Path(folder) / "orders.txt"
            empty.mkdir()
            orders.write_text(plain(system), encoding="utf-8")  # not on the command line, where every program of this Mac could read it
            code, said, complaint = _run(
                ["-p", "--model", model, "--system-prompt-file", str(orders), *FLAGS], given=plain(user), cwd=empty, seconds=max(1.0, until - time.monotonic())
            )
    except OSError:  # no room on the disk, for example
        raise Off("odd") from None
    found = _object(said)
    if not found:
        raise Off("old") if re.search("unknown option|needs an update", complaint) else _why(None, complaint)
    text, refused = found.get("result"), found.get("is_error")
    if code or refused is not False:  # only the words of a clear no are from Claude Code. All others can be the text of the AI
        raise _why(found.get("api_error_status"), text if refused is True and isinstance(text, str) else "")
    if not isinstance(text, str) or not text.strip():
        raise Off("odd")
    used = found.get("modelUsage")
    names = [n for n in used if re.fullmatch(r"claude-[\w.\-]{1,60}", n)] if isinstance(used, dict) else []
    return text.replace("\uff20", "@"), next((n for n in names if model in n), names[0] if names else model)
