"""A fake AI for the tests. It never touches the internet."""

from __future__ import annotations

import json

import httpx

from brain import keys, lanes


def ready() -> None:
    p = lanes.plan()["providers"]["gemini"]
    keys._store(p["service"], p["account"], "fake-key-for-tests-only")


def fake(**answers):
    """answers: task word -> object, list of objects (one for each turn), or a function without arguments. Gives (transport, prompts)."""
    seen: list[tuple[str, str]] = []
    marks = {"You draft one first email": "write", "You draft one short message": "message", "You read one email": "audit", "Somebody wrote back": "reply", "You answer a question": "ask", "You suggest one short answer": "live", "You plan how": "plan", "You look for real": "web", "You read the public": "read", "You read the lines of a finished": "sum", "You help a small company to understand": "ways", "You read a text that": "facts", "You help": "judge"}

    def take(request: httpx.Request) -> httpx.Response:
        messages = json.loads(request.content)["messages"]
        task = next(t for m, t in marks.items() if messages[0]["content"].startswith(m))
        seen.append((task, "\n".join(m["content"] for m in messages)))
        said = answers.get(task)
        if callable(said):
            said = said()
        if isinstance(said, list):
            said = said.pop(0) if len(said) > 1 else said[0]
        if said is None:
            return httpx.Response(400)
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(said)}, "finish_reason": "stop"}]})

    return httpx.MockTransport(take), seen


GOOD_AUDIT = {"real_reason": True, "unsupported": [], "too_generic": [], "injection_suspected": False}
