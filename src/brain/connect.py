"""What the page Connect your brain shows: the three ways to think, if each one works now, its limits, and the texts to copy. No key, no
password and no account name is ever in here."""

from __future__ import annotations

import json
import os
import re
import shlex
import sqlite3
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any

from . import agent, approval, choice, claude, clock, db, keys, lanes, onboard, paths

TEXTS = paths.ROOT / "connect"  # claude-prompt.md and muse-prompt.md, the texts that you paste into a chat
PROGRAM = paths.ROOT / "sales-sq"
APPS = ("/Applications", "~/Applications")
TEST_SECONDS = 30
BROKEN = "The app cannot read what you picked. It is in connect.json in your data folder. No AI is asked until you pick one way again."
WORK = {"smart": "writing and checking emails, answers, advice on a brand", "fast": "reading websites, and better words in a live call"}
ABOUT: dict[str, dict[str, Any]] = {
    "keys": {
        "use": "Use free AI keys", "ask": "", "tick": "",
        "line": "Free AI services on the internet. You make a key on their website and paste it here.",
        "good": "Starting without paying. With keys of several services, the next one takes over when one is full.",
        "cost": "Nothing, as long as you stay on the free plans.",
        "limits": (
            "Each service has a limit. Most count it for your whole account, not for each key.",
            "Free plans and models change often.",
            "Free services may keep or learn from what they read.",
        ),
    },
    "claude": {
        "use": "Use Claude", "tick": "Use my free AI keys when Claude cannot answer",
        "ask": "Your answers, the facts about brands, their size and followers, emails, messages, replies, single lines of a live call and the notes that are not private then go to "
               "Anthropic, the company behind Claude. Claude can then also work here with the commands of this app. No command says yes to an email or a "
               "message. Do you want to use Claude?",
        "line": "The AI of Anthropic. This app asks Claude Code on your own Mac.",
        "good": "People who already pay for Claude. It thinks for the buttons here, and it can also work with the app while you talk with it.",
        "cost": "A paid Claude plan (Pro, Max, Ultra, Team or Enterprise) or a Claude Console account. The free Claude plan does not include Claude Code.",
        "limits": (
            "Each piece of work counts against the limits of your plan.",
            "When the plan is full, Claude stops until it opens again.",
            "It needs macOS 13 or newer.",
        ),
    },
    "muse": {
        "use": "Use Muse", "tick": "Use my free AI keys for the buttons in this app and for better words in a live call",
        "ask": "What Muse reads here then goes to Meta: your answers, the facts about brands, their size and followers, emails, messages, replies and the "
               "notes that are not private. Muse can then work here with the commands of this app. No command says yes to an email or a message. Do you want to use Muse?",
        "line": "An app of Meta for the Mac. You talk with Muse, and Muse does work in this app for you.",
        "good": "Talking instead of clicking. Muse asks you the questions, adds brands and writes emails.",
        "cost": "A free plan with a limit, and paid plans. Meta decides about both.",
        "limits": (
            "The buttons in this app cannot use Muse. They use your free AI keys if you tick that, or make simple text.",
            "Meta first offered it in the United States. It needs macOS 15 or newer.",
            "We did not test it with a real Muse account.",
        ),
    },
}  # fmt: skip


# How each way does now --------------------------------------------------------------------------------------------------


def may(job: str) -> list[str]:
    """The free services that may do some of this work. Not every one may see what is about you and your clients, and `lanes.send` leaves it out there."""
    plan = lanes.plan()
    private = all(data == "client" for kind, data in plan["tasks"].values() if kind == job)
    return [name for name in plan["routes"][job] if plan["providers"][name]["client"] or not private]


def called(who: str) -> str:
    """The name of an agent at the start of a sentence. Some agents do not say their name."""
    return "An AI agent" if who == approval.SOME_AGENT else who


def seen(conn: sqlite3.Connection) -> dict[str, str]:
    """{"who", "command", "at", "say"} of the last command that an AI agent used here, or {}."""
    found = agent.seen(conn)
    try:
        who, command, at = (str(found[k])[:60] for k in ("who", "command", "at"))
        then = datetime.fromisoformat(at)
    except (ValueError, KeyError):
        return {}
    day = "today" if then.date().isoformat() == clock.today() else f"on {then:%Y-%m-%d}"
    return {"who": who, "command": command, "at": at, "say": f"{called(who)} was here {day} at {then:%H:%M}."}


def came(was: dict[str, str]) -> bool:
    """Did Muse use a command here? It may not say its name, so only a visit of Claude does not count."""
    return bool(was) and was["who"] != "Claude"


def _claude(look: bool) -> dict[str, Any]:
    """{"state", "plan", "pays", "row"}. Without a look nothing is started, and the state is only missing or there."""
    now = claude.status() if look else {"state": "there" if claude.find() else "missing", "plan": "", "pays": False}
    row = lanes.claude_row()
    test, out = row["test"], _out(row)
    if now["state"] == "in" and test and (out or claude.WHY["missing"] in test["say"]):  # you signed in since then
        lanes.forget(lanes.CLAUDE)
    elif now["state"] == "out" and not out:  # so the other pages know it too, and they never start Claude Code
        lanes.refused(lanes.CLAUDE, claude.WHY["signed out"])
    else:
        return now | {"row": row}
    return now | {"row": lanes.claude_row()}


def _out(row: dict[str, Any]) -> bool:
    """Did Claude Code say the last time that you are not signed in?"""
    return bool(row["test"]) and not row["test"]["ok"] and claude.WHY["signed out"] in row["test"]["say"]


def _keys_now(services: list[dict[str, Any]]) -> tuple[str, str, str]:
    """(look, tag, one line) for the page. A way that you did not pick shows no warning, see _ways."""
    saved = [s for s in services if s["saved"]]
    if not saved:
        return "", "No key yet", "You have no key yet. One is enough to start."
    writers = [s for s in saved if s["name"] in may("smart")]
    if not writers:
        helps = f"A key from {onboard._helps('write_email')} lets the Writer use your voice."
        return "warn", "Only websites", f"The key you have helps only with websites. {helps}"
    usable = [(s["label"], k["test"]) for s in writers for k in s["keys"] if k["writes"]]
    names = lambda fits: ", ".join(dict.fromkeys(label for label, test in usable if fits(test)))
    if good := names(lambda test: test and test["ok"]):
        return "ok", "Works", f"Tested: {good}."
    if untested := names(lambda test: not test):
        return "warn", "Not tested", f"Saved, but not tested yet: {untested}."
    if usable:  # the model is busy, or only a small model failed
        tag = "Busy now" if all(test["busy"] for _, test in usable) else "The test failed"
        return "warn", tag, " ".join(f"{label}: {test['say']}" for label, test in usable)
    why = lambda s, k: f"{s['label']} rests until {k['until']}: {k['rests']}." if k["rests"] else f"{s['label']}: {k['test']['say']}"
    return "bad", "Does not work now", " ".join(why(s, s["keys"][0]) for s in writers)


def _claude_now(now: dict[str, Any]) -> tuple[str, str, str]:
    row, test = now["row"], now["row"]["test"]
    if now["state"] == "missing":
        return "bad", "Not on this Mac", f"{claude.WHY['missing']}."
    if now["state"] == "out" or now["state"] != "in" and _out(row):
        return "bad", "Not signed in", f"{claude.WHY['signed out']}."
    if not row["writes"] and row["rests"]:
        return "warn", f"Rests until {row['until']}", f"{row['rests'][0].upper()}{row['rests'][1:]}."
    if test:
        if test["ok"]:
            return "ok", "Works", "The last test worked."
        return ("warn", "The test failed", test["say"]) if row["writes"] else ("bad", "Does not work now", test["say"])
    if now["state"] == "odd":
        return "warn", "Not clear", "Claude Code did not say if you are signed in."
    plan = f" You are signed in with your {now['plan']} plan." if now["plan"] else " You are signed in." if now["state"] == "in" else ""
    return "warn", "Not tested", f"Claude Code is on this Mac.{plan} Press Test Claude."


def _muse_now(there: bool, was: dict[str, str]) -> tuple[str, str, str]:
    if came(was):
        return "ok", "Was here", was["say"]
    if there:
        return "warn", "Not connected yet", "The Muse app is on this Mac. It did not use a command here yet."
    return "warn", "Not found", "The Muse app is not in the Applications folder of this Mac."


def _open(pick: choice.Choice) -> bool:
    """You did not pick yet, so it works like before: with the free keys that you saved, and with no other AI."""
    return pick.way == "keys" and not pick.at


def _ways(pick: choice.Choice, now: dict[str, tuple[str, str, str]]) -> list[dict[str, Any]]:
    out = []
    for key, (look, tag, say) in now.items():
        # Muse cannot be asked by the buttons, so its tick starts like the app works now. For Claude it is always off at first.
        ticked = pick.keys_too if key == pick.way else key == "muse" and pick.uses_keys
        out.append({"key": key, "name": choice.WAYS[key], **ABOUT[key], "look": look if look == "ok" or key == pick.way else "", "tag": tag, "say": say,
                    "chosen": key == pick.way and not _open(pick), "ticked": ticked})  # fmt: skip
    return out


def _orders(pick: choice.Choice, services: list[dict[str, Any]]) -> dict[str, list[str]]:
    """Who is really asked, one after the other. A service without a key is left out, and one that may not see this work too."""
    label = {s["name"]: s["label"] for s in services if s["saved"]} | {lanes.CLAUDE: choice.WAYS["claude"]}
    return {job: [label[n] for n in lanes.order(job, pick) if n in label and n in (lanes.CLAUDE, *may(job))] for job in choice.JOBS}


# The texts to copy ------------------------------------------------------------------------------------------------------


def _text(name: str) -> str:
    """A text to start a chat, with the real folder in it. Empty when the file is not there."""
    try:
        return (TEXTS / f"{name}-prompt.md").read_text(encoding="utf-8").replace("{{folder}}", str(paths.ROOT)).strip()
    except (OSError, ValueError):
        return ""


def _app_config() -> str:
    """What stands in the settings file of the Claude app, so it finds the commands of this app."""
    server: dict[str, Any] = {"command": str(PROGRAM), "args": ["mcp"]}
    if home := os.environ.get("BRAIN_HOME"):
        server["env"] = {"BRAIN_HOME": home}
    return json.dumps({"mcpServers": {"sales-sq": server}}, indent=2, ensure_ascii=False)


def _claude_line(words: str = claude.SIGN_IN) -> str:
    """The line for Terminal with the whole path of the program, because Terminal does not always find a fresh Claude Code by its name."""
    at = claude.find()
    short = f"~/{at.relative_to(Path.home())}" if at and at.is_relative_to(Path.home()) else str(at or claude.FRESH)
    program = short if re.fullmatch(r"~?[\w./+-]+", short) else shlex.quote(str(at))
    return words.replace("claude", program, 1)


def _start() -> str:
    """One line for Terminal that opens Claude Code in the app folder. When your data is not in the usual folder, that has to come along."""
    usual = paths.home() == Path.home() / "Perimystic-Sales-SQ-Data"
    return f"cd {shlex.quote(str(paths.ROOT))} && {'' if usual else f'BRAIN_HOME={shlex.quote(str(paths.home()))} '}{_claude_line('claude')}"


# The page ---------------------------------------------------------------------------------------------------------------


def view(conn: sqlite3.Connection, *, look: bool = True) -> dict[str, Any]:
    """Everything for the page. With look=False Claude Code is not started, for pages that only show one line about it."""
    pick, services, was = choice.load(), lanes.overview(), seen(conn)
    now, there = _claude(look), any((Path(folder).expanduser() / "Muse.app").is_dir() for folder in APPS)
    ways = _ways(pick, {"keys": _keys_now(services), "claude": _claude_now(now), "muse": _muse_now(there, was)})
    orders, by_name = _orders(pick, services), {s["name"]: s for s in services}
    return {
        "pick": pick, "open": _open(pick), "ways": ways, "services": services, "orders": orders, "claude": now, "muse": {"there": there, "seen": was},
        "now": next((w for w in ways if w["key"] == pick.way), {"key": "", "name": "Nobody", "look": "bad", "tag": "Pick again", "say": BROKEN}),
        "firsts": [{"job": job, "name": name, "work": WORK[job], "pick": pick.first[job], "services": [by_name[n] for n in may(job)], "order": orders[job]}
                   for job, name in choice.JOBS.items()],
        "models": choice.MODELS, "prompts": {name: _text(name) for name in ("claude", "muse")}, "app_config": _app_config(),
        "commands": {"install": claude.INSTALL, "sign_in": _claude_line(), "renew": _claude_line(claude.UPDATE), "start": _start()},
        "folder": str(paths.ROOT), "data": str(paths.home()),
    }  # fmt: skip


# What the buttons do ----------------------------------------------------------------------------------------------------


def choose(way: str, keys_too: bool) -> str:
    """Saves who does the thinking. Only a button that you press in the app comes here."""
    old, too = choice.load(), keys_too and way != "keys"
    again = way == old.way and not _open(old)  # only the tick changed, so the day of your pick stays
    choice.save(**({} if again else {"way": way}), keys_too=too)
    said = "Saved." if again else f"You picked {'free AI keys' if way == 'keys' else choice.WAYS[way]}. Now do the steps below."
    return said if way == "keys" else f"{said} Your free AI keys {'may be used too' if too else 'are not used'}."


def put_first(smart: str, fast: str) -> str:
    """Which free service is asked first for each kind of work. Empty means our order."""
    given, services = {"smart": smart, "fast": fast}, lanes.plan()["providers"]
    if any(name and name not in may(job) for job, name in given.items()):
        raise ValueError("This service may not do this work. Pick another one.")
    pick = choice.save(first=given)
    if not any(given.values()):
        return "Saved. The app picks the order by itself."
    if not pick.uses_keys:
        return "Saved. It counts when your free AI keys are used again."
    when = "right after Claude" if pick.way == "claude" else "first"
    does = lambda p: f"is asked {when}." if keys.saved(p) else "has no key yet."
    return " ".join(["Saved.", *(f"{choice.JOBS[job]}: {services[name]['label']} {does(services[name])}" for job, name in given.items() if name)])


def put_models(smart: str, fast: str) -> str:
    """Which Claude model does which work."""
    before = choice.load().models
    now = choice.save(models={"smart": smart, "fast": fast}).models
    if now != before:
        lanes.forget(lanes.CLAUDE)  # the last test was about other models
    short = {job: choice.MODELS[model].partition(",")[0] for job, model in now.items()}
    return f"Saved. Claude uses {short['smart']} for smart work and {short['fast']} for simple work."


def test_claude(_: sqlite3.Connection) -> str:
    done = lanes.test_claude()
    if not done["ok"]:
        raise ValueError(f"Claude does not work now. {done['say']}")
    return f"Claude works, with {' and '.join(done['models'])}."


def test_commands(conn: sqlite3.Connection) -> tuple[str, str]:
    """Runs the first command that an AI agent uses, in the same way. Our own test is not a visit, so the last visit stays as it was."""
    was, found = db.note(conn, agent.SEEN), None
    try:
        done = subprocess.run(
            [str(PROGRAM), "agent", "status"], stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=TEST_SECONDS, env={k: v for k, v in os.environ.items() if k != "CLAUDECODE"} | {"BRAIN_HOME": str(paths.home())}, check=False,
        )  # fmt: skip
        found = json.loads(done.stdout)
    except subprocess.TimeoutExpired:
        raise ValueError("The commands did not answer in time. Try again in a moment.") from None
    except OSError:
        raise ValueError("The file sales-sq in the app folder cannot be started. Install the app again.") from None
    except ValueError:  # no JSON: the start script says in one line what is wrong
        line = next((x.strip() for x in done.stdout.splitlines() if x.strip()), "")
        raise ValueError(f"The commands do not work now. {line[:200]}".strip()) from None
    finally:
        if db.note(conn, agent.SEEN) != was:
            db.note(conn, agent.SEEN, was)
    if not isinstance(found, dict) or found.get("ok") is not True:
        why = found.get("say") if isinstance(found, dict) else ""
        raise ValueError(f"The commands do not work now. {str(why or 'Try again in a moment.')[:300]}")
    if found.get("connected") is not True:
        return "The commands work, but you have not let an AI agent work here yet. Press Use Muse first.", "warn"
    return "The commands work, and an AI agent may use them.", "ok"
