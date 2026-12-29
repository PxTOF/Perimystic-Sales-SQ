"""The time of this Mac. Everything asks here, so a test can set the clock."""

from __future__ import annotations

from datetime import datetime


def now() -> datetime:
    return datetime.now().astimezone()


def today() -> str:
    return now().date().isoformat()


def epoch() -> int:
    return int(now().timestamp())


def before(at: str, other: str) -> bool:
    """Is the first of these two times older? Never when one of them is empty."""
    return bool(at and other) and datetime.fromisoformat(at) < datetime.fromisoformat(other)


def days_since(at: str) -> int:
    """Whole days from this time until now."""
    return (now() - datetime.fromisoformat(at)).days


def iso(at: int | None = None) -> str:
    return (now() if at is None else datetime.fromtimestamp(at).astimezone()).isoformat(timespec="seconds")
