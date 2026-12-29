"""Who does the thinking: your free AI keys, Claude on this Mac, or Muse. You pick it on the page Connect your brain.

It has its own small file, connect.json, so an older version can still read your answers in settings.json. No key, no password and no
sign-in is ever in here."""

from __future__ import annotations

import fcntl
import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from . import clock, paths

WAYS = {"keys": "Free AI keys", "claude": "Claude", "muse": "Muse"}
JOBS = {"smart": "Smart work", "fast": "Simple work"}  # the two kinds of work in lanes.json
MODELS = {"haiku": "Haiku, quick and light", "sonnet": "Sonnet, good for most work", "opus": "Opus, the strongest. It uses up your plan the fastest"}


@dataclass
class Choice:
    way: str = "keys"  # a key of WAYS. Empty: the file cannot be read, so no AI is asked at all
    keys_too: bool = False  # may the free keys work too, next to Claude or Muse?
    first: dict[str, str] = field(default_factory=lambda: dict.fromkeys(JOBS, ""))  # the free service that is asked first. Empty: our order
    models: dict[str, str] = field(default_factory=lambda: {"smart": "sonnet", "fast": "haiku"})  # of Claude
    at: str = ""  # when you picked it. Empty: never

    @property
    def agent(self) -> bool:
        """May an AI agent work here with the commands? Only after you picked Claude or Muse in the app."""
        return self.way in ("claude", "muse")

    @property
    def uses_keys(self) -> bool:
        return self.way == "keys" or self.agent and self.keys_too


def file() -> Path:
    return paths.home() / "connect.json"


def _make(data: dict[str, Any]) -> Choice:
    new, way = Choice(), data.get("way")
    if not isinstance(way, str) or way not in WAYS:  # a file that names no way is damaged too
        raise ValueError("Pick free AI keys, Claude or Muse.")
    new.way, new.keys_too, new.at = way, data.get("keys_too") is True, str(data.get("at") or "")[:40]
    first, models = data.get("first") or {}, data.get("models") or {}
    for job in JOBS:
        new.first[job] = str(first.get(job) or "")[:40]
        if (model := str(models.get(job, new.models[job]))) not in MODELS:
            raise ValueError("Pick a Claude model from the list.")
        new.models[job] = model
    return new


def load() -> Choice:
    """What you picked. Without a file it is the way from before: the free keys that you saved. A file that cannot be read never
    counts as a yes to any AI."""
    try:
        return _make(json.loads(file().read_text(encoding="utf-8")))
    except FileNotFoundError:
        return Choice()
    except (OSError, ValueError, AttributeError, TypeError, RecursionError):
        return Choice(way="")


@contextmanager
def _alone() -> Iterator[None]:
    """One change at a time, also when an agent and the app work side by side."""
    file().parent.mkdir(parents=True, exist_ok=True)
    with (paths.home() / ".connect.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def save(**new: Any) -> Choice:
    """Changes some of it and leaves the rest. Only a button in the app calls this. No command for an agent does.
    After a damaged file you first have to pick a way again, so no AI is ever asked because of a guess."""
    with _alone():
        base = asdict(load())
        for name in ("first", "models"):
            base[name] |= new.pop(name, {})
        done = _make(base | new)
        if "way" in new:
            done.at = clock.iso()
        part = file().with_name(f".connect.{os.getpid()}.part")
        part.write_text(json.dumps(asdict(done), indent=2) + "\n", encoding="utf-8")
        part.chmod(0o600)
        os.replace(part, file())
    return done
