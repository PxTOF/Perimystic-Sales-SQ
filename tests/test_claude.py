"""Claude on this Mac. A tiny script plays Claude Code and writes down all that it gets. The real one is never started."""

from __future__ import annotations

import contextlib
import fcntl
import json
import logging
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import traceback

import pytest

from brain import choice, claude, lanes

REAL_FIND = claude.find  # conftest takes it away from every test
SYSTEM, USER = "You write as Robin. Reach him at robin@example.com", "Shop: Clay & Moon, mira@claymoon.example.com \U0001f3fa"
SECRET = "robin.private@example.com's Organization, Secret Boat Films"  # Claude Code can name the account when it says no
SCRIPT = r"""#!/bin/sh
seen="$HOME/seen"
. "$seen/first"
for one in "$@"; do printf '%s\0' "$one"; done > "$seen/words"
env > "$seen/env"
pwd > "$seen/folder"
ls -A > "$seen/files"
before=
for one in "$@"; do
  if [ "$before" = "--system-prompt-file" ]; then cat "$one" > "$seen/orders"; fi
  before="$one"
done
cat > "$seen/given"
. "$seen/then"
cat "$seen/answer"
cat "$seen/complaint" >&2
exit "$code"
"""


@pytest.fixture(scope="module")
def program(tmp_path_factory):
    """One script for all tests. A Mac looks at each new program for half a second, so it runs once here and no test is slow because of that."""
    file = tmp_path_factory.mktemp("bin") / "claude"
    file.write_text(SCRIPT, encoding="utf-8")
    file.chmod(0o755)
    subprocess.run([file], env={"HOME": str(file.parent)}, capture_output=True)
    return file


@pytest.fixture
def temp(tmp_path, monkeypatch):
    """An own folder for temporary files, so a test can see that nothing is left in it."""
    folder = tmp_path / "temp"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder


@pytest.fixture
def play(tmp_path, monkeypatch, temp, program):
    """play(answer) says what the script has to do. It gives back the folder where the script writes down what it got."""
    seen = tmp_path / "seen"
    seen.mkdir()
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(claude, "find", lambda: program)

    def make(answer="", complaint="", code=0, first="", then=""):
        for name, text in (("answer", answer), ("complaint", complaint), ("first", f"code={code}\n{first}\n"), ("then", f"{then}\n")):
            (seen / name).write_text(text, encoding="utf-8")
        return seen

    return make


def says(text="{}", **other):
    used = {"claude-haiku-9-1": {"costUSD": 0}, "claude-sonnet-9-1": {"costUSD": 0}}
    return json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": text, "modelUsage": used} | other)


def refuses(text, status=None):
    """Claude Code says "success" also when it refuses. Only is_error tells the truth."""
    return says(text, is_error=True, api_error_status=status, modelUsage={})


def ask(seconds=30.0):
    return claude.ask(SYSTEM, USER, "sonnet", seconds)


def off(seconds=30.0):
    with pytest.raises(claude.Off) as got:
        ask(seconds)
    return got.value


# What goes in and what comes out


def test_the_words_go_in_quietly_and_come_back(play, temp, home):
    seen = play(says("Write to mira\uff20claymoon.example.com \U0001f3fa"))
    assert ask() == ("Write to mira@claymoon.example.com \U0001f3fa", "claude-sonnet-9-1")
    words = (seen / "words").read_text().split("\0")[:-1]
    assert words[:4] == ["-p", "--model", "sonnet", "--system-prompt-file"] and tuple(words[5:]) == claude.FLAGS
    orders, given = (seen / "orders").read_text(encoding="utf-8"), (seen / "given").read_text(encoding="utf-8")
    assert orders == SYSTEM.replace("@", "\uff20") and given == USER.replace("@", "\uff20")
    assert "@" not in orders + given + " ".join(words)
    assert not [w for w in ("Robin", "robin", "Clay", "mira") if w in " ".join(words)]  # every program of this Mac can read these
    assert (seen / "files").read_text() == ""  # it works in an empty folder
    folder = (seen / "folder").read_text().strip()
    assert str(temp) in folder and str(home) not in folder
    assert list(temp.iterdir()) == []


def test_it_gets_no_tools_no_servers_and_no_settings(play):
    seen = play(says())
    ask()
    words = (seen / "words").read_text().split("\0")
    value = {name: words[words.index(name) + 1] for name in ("--tools", "--disallowedTools", "--setting-sources", "--output-format")}
    assert value == {"--tools": "", "--disallowedTools": "mcp__*", "--setting-sources": "", "--output-format": "json"}
    assert {"--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence"} <= set(words)


def test_no_paid_key_and_no_other_setting_reaches_it(play, monkeypatch):
    hidden = {
        "ANTHROPIC_API_KEY": "fake-key-for-tests-0001", "ANTHROPIC_AUTH_TOKEN": "fake-key-for-tests-0002", "ANTHROPIC_BASE_URL": "https://other.example.com",
        "CLAUDECODE": "1", "CLAUDE_CODE_OAUTH_TOKEN": "fake-key-for-tests-0003", "CLAUDE_CODE_USE_BEDROCK": "1", "CLAUDE_CODE_ENTRYPOINT": "cli",
        "AWS_SECRET_ACCESS_KEY": "fake-key-for-tests-0004", "GEMINI_API_KEY": "fake-key-for-tests-0005", "NODE_OPTIONS": "--require /tmp/x.js",
    }  # fmt: skip
    for name, value in (hidden | {"CLAUDE_CONFIG_DIR": "/tmp/invented"}).items():
        monkeypatch.setenv(name, value)
    seen = play(says())
    ask()
    got = dict(line.partition("=")[::2] for line in (seen / "env").read_text(encoding="utf-8").splitlines())
    shell = {"PWD", "OLDPWD", "SHLVL", "_"}  # the script itself makes these
    assert set(got) - shell <= {"HOME", "USER", "LOGNAME", "LANG", "TMPDIR", "PATH", "CLAUDE_CONFIG_DIR", "CLAUDE_CODE_DISABLE_AUTO_MEMORY"}
    assert got["CLAUDE_CONFIG_DIR"] == "/tmp/invented" and "BRAIN_HOME" not in got and "fake-key" not in str(got)


def test_half_an_emoji_does_not_stop_it(play):
    seen = play(says("Hi"))
    assert claude.ask("a \ud83c b", "c \udffa d", "sonnet", 30)[0] == "Hi"
    assert (seen / "orders").read_text() == "a ? b" and (seen / "given").read_text() == "c ? d"


def test_long_words_go_both_ways_whole(play):
    long = "clay lamp " * 40_000
    seen = play(says(long), first="head -c 300000 /dev/zero | tr '\\0' ' '")  # it talks before it listens
    assert claude.ask(long, long, "sonnet", 30)[0] == long
    assert (seen / "orders").read_text() == long == (seen / "given").read_text()


@pytest.mark.parametrize("used, model", [
    ({"claude-haiku-9-1": {}, "claude-sonnet-9-1": {}}, "claude-sonnet-9-1"), ({"claude-haiku-9-1": {}}, "claude-haiku-9-1"), ({}, "sonnet"),
    (None, "sonnet"), ("claude-sonnet-9-1", "sonnet"), ({SECRET: {}, "claude-sonnet-9 " + SECRET: {}}, "sonnet"),
])  # fmt: skip
def test_only_a_real_model_name_is_believed(play, used, model):
    play(says("Hi", modelUsage=used))
    assert ask() == ("Hi", model)


def test_a_list_of_all_steps_is_read_too(play):
    """Claude Code can be set to tell every step. Then the answer is the last one."""
    play(json.dumps([{"type": "system", "cwd": "/x"}, {"type": "assistant", "result": "No"}, json.loads(says("Yes"))]))
    assert ask()[0] == "Yes"


# When it says no


@pytest.mark.parametrize("text, status, why, back", [
    ("Not logged in \u00b7 Please run /login", None, "signed out", ""), ("Invalid API key \u00b7 Please run /login", 401, "signed out", ""),
    ("OAuth token has expired. Please sign in again.", None, "signed out", ""), ("", 401, "signed out", ""), ("", 403, "signed out", ""),
    ("You've hit your session limit \u00b7 resets 3pm", None, "limit", "3pm"),
    ("You've hit your session limit \u00b7 resets 3:30pm (Europe/Madrid)", 429, "limit", "3:30pm"),
    ("You've hit your weekly limit \u00b7 resets Oct 6, 1pm", None, "limit", "Oct 6, 1pm"),
    ("You've hit your weekly limit \u00b7 resets Oct 6 at 1 PM", None, "limit", "Oct 6 at 1 PM"),
    ("You've hit your session limit", None, "limit", ""), ("You've hit your weekly limit \u00b7 resets soon", None, "limit", ""),
    ("You're out of extra usage \u00b7 resets 3pm", None, "limit", "3pm"),
    ("Credit balance is too low", None, "credit", ""), ("Your credit balance is too low to access the API", 403, "credit", ""),
    ("There's an issue with the selected model (x). It may not exist or you may not have access to it.", None, "model", ""), ("", 404, "model", ""),
    ("API Error: Repeated 529 Overloaded errors", None, "busy", ""), ("API Error: Rate limit reached", 429, "busy", ""),
    ("API Error: Rate limit reached", None, "busy", ""), ("Unable to connect to API (ECONNREFUSED)", None, "busy", ""),
    ("API Error: Request timed out.", None, "busy", ""), ("", 429, "busy", ""), ("", 500, "busy", ""), ("", 529, "busy", ""),
    ("The signing of this went wrong", None, "odd", ""), ("Something new", None, "odd", ""), ("", None, "odd", ""), (None, None, "odd", ""), (5, "500", "odd", ""),
])  # fmt: skip
def test_each_no_gets_the_right_word_and_nothing_else(play, temp, text, status, why, back):
    play(refuses(f"{text} {SECRET}" if text and isinstance(text, str) else text, status), complaint=SECRET, code=1)
    no = off()
    assert (no.why, no.back, str(no)) == (why, back, claude.WHY[why])
    shown = "".join(traceback.format_exception(no)) + repr(vars(no)) + repr(no.args)  # all that a log could ever show
    assert "robin" not in shown and "Secret Boat" not in shown and "session" not in shown
    assert list(temp.iterdir()) == []


@pytest.mark.parametrize("complaint, why", [
    ("error: unknown option '--tools'", "old"), ("It looks like your version of Claude Code (1.0.3) needs an update.", "old"),
    ("Not logged in \u00b7 Please run /login", "signed out"), ("You've hit your session limit \u00b7 resets 3pm", "limit"), ("Segmentation fault", "odd"), ("", "odd"),
])  # fmt: skip
def test_words_without_an_answer_are_sorted_too(play, complaint, why):
    play("", complaint=complaint, code=1)
    assert off().why == why


@pytest.mark.parametrize("answer", [
    "", "{", "[]", "null", "5", '"Hi"', "[" * 100_000, "Hi there", says("Hi")[:-20], says("Hi") + says("Hi"), "{}", '{"result": "Hi"}', '[{"result": "Hi"}, 5]',
    says("Hi", is_error=None), says("Hi", is_error="false"), says("Hi", is_error=0), says(""), says(" \n"), says(None), says(5), says({"a": 1}), says(["Hi"]),
], ids=lambda a: a[:30])  # fmt: skip
def test_an_answer_that_is_broken_or_not_clear_is_none(play, answer):
    play(answer)
    assert off().why == "odd"


def test_a_bad_ending_counts_more_than_a_nice_answer(play):
    """And then its text is the text of the AI, so a word like limit in it says nothing about your plan."""
    play(says("There is no limit for a good lamp. It resets 3pm."), code=1)
    no = off()
    assert (no.why, no.back) == ("odd", "")


def test_nothing_that_claude_code_said_is_kept_anywhere(play, home, caplog):
    caplog.set_level(logging.DEBUG)
    choice.save(way="claude")
    for answer in (refuses(f"You've hit your session limit \u00b7 resets 3pm {SECRET}"), f"broken {SECRET}", says(f"{SECRET} is no object")):
        lanes.forget(lanes.CLAUDE)
        play(answer, complaint=SECRET)
        with pytest.raises(lanes.LanesOff) as no:
            lanes.ask("read_site", "read_site.v1", {"text": "secretword"})
        assert no.value.tried
        lanes.test_claude()
        shown = str(no.value) + str(no.value.tried) + str(lanes.claude_row()) + caplog.text + (home / "lanes.db").read_bytes().decode("latin-1")
        assert "robin" not in shown and "Secret Boat" not in shown and "secretword" not in shown


# When it takes too long or never ends


def gone(pid):
    for _ in range(100):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


def test_a_slow_one_is_ended_with_all_that_it_started(play, temp):
    seen, started = play(first='sleep 300 & echo $! > "$seen/child"', then="wait"), time.monotonic()
    assert off(seconds=2).why == "slow" and time.monotonic() - started < 15
    assert gone(int((seen / "child").read_text())) and list(temp.iterdir()) == []


def test_a_child_that_slips_away_does_not_hold_up_the_app(play, home):
    """It has its own session, so it is not ended with the others, and it keeps the pipe open."""
    slips = f"'{sys.executable}' -c 'import os, time; os.setsid(); time.sleep(25)' & echo $! > \"$seen/child\""
    seen, started = play(first=slips, then="sleep 300"), time.monotonic()
    try:
        assert off(seconds=2).why == "slow" and time.monotonic() - started < 15
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.kill(int((seen / "child").read_text()), signal.SIGKILL)
    play(says("Hi"))
    assert ask()[0] == "Hi"  # the next one has its turn


@pytest.mark.parametrize("where", ["", " >&2"])
def test_an_answer_without_an_end_is_stopped_early(play, monkeypatch, where):
    monkeypatch.setattr(claude, "MOST_BYTES", 100_000)
    play(says("Hi"), then=f"head -c 3000000 /dev/zero | tr '\\0' a{where}; sleep 300")
    started = time.monotonic()
    assert off(seconds=20).why == "odd" and time.monotonic() - started < 15


def test_an_answer_that_is_too_long_is_none(play, monkeypatch):
    monkeypatch.setattr(claude, "MOST_BYTES", 1000)
    play(says("a" * 1000))
    assert off().why == "odd"


# One at a time


def test_only_one_works_at_a_time(play):
    seen = play(says("Hi"), then='echo in >> "$seen/turns"; sleep 0.3; echo out >> "$seen/turns"')
    got = []
    both = [threading.Thread(target=lambda: got.append(ask(60)[0])) for _ in range(2)]
    for one in both:
        one.start()
    for one in both:
        one.join(60)
    assert got == ["Hi", "Hi"] and (seen / "turns").read_text().split() == ["in", "out", "in", "out"]


def test_nobody_waits_for_ever_for_a_turn(play, home):
    seen = play(says("Hi"))
    with (home / ".claude.lock").open("a") as other:  # like the commands of an agent that ask Claude right now
        fcntl.flock(other, fcntl.LOCK_EX)
        assert off(seconds=3.3).why == "waits" and not (seen / "words").exists()
    assert ask()[0] == "Hi"


def test_a_full_disk_is_only_no_answer(play, home, monkeypatch):
    play(says("Hi"))

    def full(*_, **__):
        raise OSError(28, "No space left on device")

    with monkeypatch.context() as now:
        now.setattr(claude.tempfile, "TemporaryDirectory", full)
        assert off().why == "odd"
    (home / ".claude.lock").unlink(missing_ok=True)
    (home / ".claude.lock").mkdir()
    assert off().why == "odd"


# Where it is


@pytest.fixture
def places(tmp_path, monkeypatch):
    """A home folder of its own and only the places in it. The real places of this Mac are never looked at."""
    monkeypatch.setenv("HOME", str(tmp_path / "me"))
    monkeypatch.setenv("PATH", str(tmp_path / "path"))
    monkeypatch.setattr(claude, "PLACES", tuple(p for p in claude.PLACES if p.startswith("~")))

    def put(place, mode=0o755):
        file = tmp_path / place
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("#!/bin/sh\n")
        file.chmod(mode)
        return file

    return put


def test_it_is_found_in_the_usual_places(places):
    assert REAL_FIND() is None
    last = places("me/.volta/bin/claude")
    assert REAL_FIND() == last
    first = places("me/.local/bin/claude")
    assert REAL_FIND() == first
    known = places("path/claude")
    assert REAL_FIND() == known


def test_the_newest_of_many_versions_is_taken(places):
    """9 comes before 20, also when the words are sorted like in a dictionary."""
    all_of_them = {v: places(f"me/.nvm/versions/node/{v}/bin/claude") for v in ("v8.17.0", "v18.9.0", "v18.20.4", "v20.1.0", "v20.11.1", "v20.9.0")}
    for v in ("v20.11.1", "v20.9.0", "v20.1.0", "v18.20.4", "v18.9.0", "v8.17.0"):
        assert REAL_FIND() == all_of_them[v]
        all_of_them[v].unlink()
    assert REAL_FIND() is None


def test_only_a_program_counts(places, tmp_path, monkeypatch):
    places("me/.local/bin/claude", 0o644)
    (tmp_path / "me/.volta/bin/claude").mkdir(parents=True)
    (tmp_path / "me/.bun/bin").mkdir(parents=True)
    (tmp_path / "me/.bun/bin/claude").symlink_to(tmp_path / "nowhere")
    assert REAL_FIND() is None
    places("path/claude")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", "path")  # a place that depends on the folder you are in is not safe
    assert REAL_FIND() is None


def test_a_file_that_is_no_program_gives_no_answer(tmp_path, monkeypatch, temp):
    file = tmp_path / "claude"
    file.write_bytes(b"\x00\x01 not a program")
    file.chmod(0o755)
    monkeypatch.setattr(claude, "find", lambda: file)
    assert off().why == "odd" and claude.status()["state"] == "odd" and list(temp.iterdir()) == []


# Is it there, and are you signed in?

IN = {
    "loggedIn": True, "authMethod": "claude.ai", "apiProvider": "firstParty", "email": "robin.private@example.com", "orgId": "0000-secret",
    "orgName": SECRET, "subscriptionType": "team",
}  # fmt: skip


@pytest.mark.parametrize("answer, code, state, plan, pays", [
    (IN, 0, "in", "Team", False), (IN | {"subscriptionType": "max"}, 0, "in", "Max", False), (IN | {"authMethod": "console", "subscriptionType": None}, 0, "in", "", True),
    (IN | {"subscriptionType": SECRET}, 0, "in", "", False), (IN | {"subscriptionType": ["team"]}, 0, "in", "", False),
    (IN | {"loggedIn": False}, 1, "out", "", False), ({"loggedIn": False, "authMethod": "none"}, 1, "out", "", False), (IN | {"loggedIn": "yes"}, 0, "odd", "", False),
    (IN | {"loggedIn": None}, 0, "odd", "", False), ({}, 0, "odd", "", False), ([IN, 5], 0, "odd", "", False), (SECRET, 0, "odd", "", False),
])  # fmt: skip
def test_the_state_tells_the_plan_but_never_who_you_are(play, answer, code, state, plan, pays):
    seen = play(json.dumps(answer), complaint=SECRET, code=code)
    assert claude.status() == {"state": state, "plan": plan, "pays": pays}
    assert (seen / "words").read_text() == "auth\0status\0" and (seen / "given").read_text() == ""


def test_the_state_without_a_program_or_without_an_answer(play, monkeypatch):
    def slow(*_, **__):
        raise claude.Off("slow")

    play()
    with monkeypatch.context() as now:
        now.setattr(claude, "_run", slow)
        assert claude.status() == {"state": "odd", "plan": "", "pays": False}
    monkeypatch.setattr(claude, "find", lambda: None)
    assert claude.status() == {"state": "missing", "plan": "", "pays": False} and off().why == "missing"
