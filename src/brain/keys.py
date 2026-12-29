"""The keys and Gmail app passwords. They live in the macOS Keychain only. A key is never put in a file, a log, a page or a command line."""

from __future__ import annotations

import re
import subprocess
from typing import Any

SECURITY = "/usr/bin/security"
PREFIX = "perimystic-sales-sq-"  # every name in the Keychain starts with this
MOST = 3  # keys for one AI service
_KEY = re.compile(r"[A-Za-z0-9._:/+=\-]{8,512}")  # so no key can break out of the line that saves it
_ACCOUNT_ID = re.compile(r"[0-9a-f]{32}")


class KeyRefused(ValueError):
    """Its words are shown on the page, so they never repeat what was pasted."""


def _find(service: str) -> str | None:
    try:
        done = subprocess.run(
            [SECURITY, "find-generic-password", "-s", service, "-w"], capture_output=True, text=True, timeout=15, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None
    value = done.stdout.strip()
    return value if done.returncode == 0 and value else None


def _store(service: str, account: str, value: str) -> None:
    # The command goes through stdin, so the key never shows in the list of running programs.
    line = f'add-generic-password -U -a "{account}" -s "{service}" -w "{value}"\n'
    try:
        subprocess.run([SECURITY, "-i"], input=line, capture_output=True, text=True, timeout=30, check=False)
    except (OSError, subprocess.SubprocessError):
        raise KeyRefused("The Keychain did not answer. Unlock the Mac and try again.") from None
    if _find(service) != value:
        raise KeyRefused("The Keychain did not save the key. Unlock the Mac and try again.")


def _drop(service: str) -> None:
    try:
        subprocess.run([SECURITY, "delete-generic-password", "-s", service], capture_output=True, text=True, timeout=30, check=False)
    except (OSError, subprocess.SubprocessError):
        raise KeyRefused("The Keychain did not answer. Unlock the Mac and try again.") from None
    if _find(service):
        raise KeyRefused("The Keychain did not remove the key. Unlock the Mac and try again.")


def _name(provider: dict[str, Any], n: int, what: str = "service") -> str:
    """The first key keeps the name from before there could be more."""
    return provider[what] if n < 2 else f"{provider[what]}-{n}"


def get(provider: dict[str, Any], n: int = 1) -> str | None:
    value = _find(_name(provider, n))
    return value if value and _KEY.fullmatch(value) else None


def account_id(provider: dict[str, Any], n: int = 1) -> str | None:
    value = _find(_name(provider, n, "id_service")) if provider.get("id_service") else None
    return value if value and _ACCOUNT_ID.fullmatch(value) else None


def slots(provider: dict[str, Any]) -> list[int]:
    """The numbers of the keys that are saved and complete, like [1, 2]."""
    return [n for n in range(1, MOST + 1) if get(provider, n) and (not provider.get("id_service") or account_id(provider, n))]


def saved(provider: dict[str, Any]) -> bool:
    return bool(slots(provider))


def save(provider: dict[str, Any], key: str, account: str = "") -> int:
    """Saves one more key of this service and gives back its number. Everything is checked first, so a wrong account ID does not leave
    half of it saved. Without a key, the account ID of the only key is changed."""
    if provider.get("paste") is False:
        raise KeyRefused(f"The {provider['label']} key is made by its own app.")
    key, needs_id = key.strip(), bool(provider.get("id_service"))
    account = account.strip().lower() if needs_id else ""
    if not key and not account:
        raise KeyRefused("Paste the key first.")
    if key and not _KEY.fullmatch(key):
        raise KeyRefused("This does not look like a key. Copy it again, without spaces or quote marks.")
    if account and not _ACCOUNT_ID.fullmatch(account):
        raise KeyRefused("The account ID has 32 letters and numbers. Copy it again.")
    there = {n: k for n in range(1, MOST + 1) if (k := get(provider, n))}
    whole = [n for n in there if not needs_id or account_id(provider, n)]  # a key that lost its account ID is on no page, so it keeps no place
    if not key:
        if len(there) != 1:
            raise KeyRefused("Paste the key too.")
        n = next(iter(there))
    elif n := next((n for n, k in there.items() if k == key), 0):
        if n in whole and (not account or account == account_id(provider, n)):
            raise KeyRefused("This key is saved already.")
    elif not (n := next((n for n in range(1, MOST + 1) if n not in whole), 0)):
        raise KeyRefused(f"{MOST} keys are the most for one service. Remove one first.")
    if needs_id:
        # A second key of the same account needs no second look for the ID.
        account = account or next((x for k in whole if (x := account_id(provider, k))), "")
        if not account:
            raise KeyRefused("Paste the account ID too.")
        _store(_name(provider, n, "id_service"), provider["account"], account)
    if key and there.get(n) != key:
        _store(_name(provider, n), provider["account"], key)
    return n


def remove(provider: dict[str, Any], n: int = 1) -> None:
    for what in ("service", "id_service"):
        if provider.get(what):
            _drop(_name(provider, n, what))
