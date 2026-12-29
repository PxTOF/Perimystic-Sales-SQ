"""The outer gate. Every request passes here first: only this Mac, only our own window, only small requests, safe headers, and forms
only from our own pages."""

from __future__ import annotations

import hmac
import ipaddress
import logging
import os
import secrets
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import Form, HTTPException, Request
from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import HTTPConnection
from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from . import paths

log = logging.getLogger("brain.gate")
LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost"})
MOST_BYTES = 1_000_000
WINDOW = "sales_sq_window"  # the cookie that our own window brings along. macapp/main.swift uses the same name
NOT_OURS = (
    "Perimystic Sales SQ opens only in its own window. Open Perimystic Sales SQ.app in the app folder.\n"
    "Do you see this inside that window? Then type ./sales-sq stop in Terminal, in the app folder, and open the app again.\n"
    "If you see it one more time, double-click Install.command in the app folder. Your data stays."
)
SAFE_HEADERS = {
    "content-security-policy": (
        "default-src 'none'; style-src 'self'; script-src 'self'; img-src 'self'; font-src 'self'; connect-src 'self'; "
        "form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
    ),
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    "referrer-policy": "same-origin",
    "cross-origin-opener-policy": "same-origin",
    "cross-origin-resource-policy": "same-origin",
    "permissions-policy": "camera=(), geolocation=(), microphone=()",
    "cache-control": "no-store",
}


def _problem(scope: Scope) -> tuple[int, str] | None:
    headers = Headers(scope=scope)
    given = headers.getlist("host")
    host = given[0].strip().lower().rsplit(":", 1)[0] if len(given) == 1 else ""
    try:
        near = ipaddress.ip_address((scope.get("client") or ("",))[0]).is_loopback
    except ValueError:
        near = False
    if host not in LOCAL_HOSTS or not near or any(n.startswith("x-forwarded-") or n in ("forwarded", "via") for n in headers.keys()):
        return 403, "This app opens only on this Mac, at http://127.0.0.1."
    size = headers.get("content-length")
    if size is not None and (not size.isascii() or not size.isdigit()):
        return 400, "The content length is not valid."
    if size is not None and int(size) > MOST_BYTES:
        return 413, "This is too large."
    return None


def window_key() -> str:
    """A fresh secret for our own window, made at each start. It lies in your data folder. So an AI agent or another program that stays
    out of that folder cannot read a page or press a button, and your yes stays yours."""
    key, file = secrets.token_urlsafe(32), paths.home() / "window.key"
    file.parent.mkdir(parents=True, exist_ok=True)
    part = file.with_name(f".window.{os.getpid()}.part")
    part.unlink(missing_ok=True)
    with open(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as out:
        out.write(key + "\n")
    os.replace(part, file)
    return key


class Gate:
    def __init__(self, app: ASGIApp, window: str = "") -> None:
        self.app, self.window = app, window

    def _outside(self, scope: Scope) -> bool:
        """Does this come from somebody else than our own window? The launcher asks /health, and that page holds nothing private."""
        if not self.window or scope["path"] == "/health":
            return False
        return not hmac.compare_digest(HTTPConnection(scope).cookies.get(WINDOW, "").encode(), self.window.encode())

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        if scope["type"] != "http":
            await send({"type": "websocket.close", "code": 1008})
            return
        started = False

        async def safe_send(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                headers = MutableHeaders(scope=message)
                for name, value in SAFE_HEADERS.items():
                    headers.setdefault(name, value)
            await send(message)

        if problem := _problem(scope) or ((401, NOT_OURS) if self._outside(scope) else None):  # after a 401 the window reads the secret again
            await PlainTextResponse(problem[1] + "\n", problem[0])(scope, receive, safe_send)
            return
        parts, size, more = [], 0, True
        while more:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            parts.append(message.get("body", b""))
            size += len(parts[-1])
            if size > MOST_BYTES:
                await PlainTextResponse("This is too large.\n", 413)(scope, receive, safe_send)
                return
            more = bool(message.get("more_body"))
        given = False

        async def again() -> Message:
            nonlocal given
            if given:
                return await receive()
            given = True
            return {"type": "http.request", "body": b"".join(parts), "more_body": False}

        try:
            await self.app(scope, again, safe_send)
        except Exception:
            log.exception("Request failed: %s", scope["path"])
            if not started:
                await PlainTextResponse("Something went wrong. See app.log in the logs folder.\n", 500)(scope, receive, safe_send)


def guarded(request: Request, form_token: Annotated[str, Form(max_length=200)] = "") -> None:
    """A button counts only when it was pressed on a page of this app."""
    site, given = request.headers.get("sec-fetch-site"), request.headers.get("origin")
    if given is None:
        came = urlsplit(request.headers.get("referer", ""))
        given = f"{came.scheme}://{came.netloc}"
    if site not in (None, "same-origin") or given.lower() != f"http://{request.headers.get('host', '').lower()}":
        raise HTTPException(403, "This did not come from the app, so nothing was changed.")
    if not hmac.compare_digest(form_token.encode(), request.app.state.form_token.encode()):
        raise HTTPException(403, "This page is out of date, so nothing was changed. Open it again and repeat.")
