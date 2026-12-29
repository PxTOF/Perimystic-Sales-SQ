"""Who does the thinking. What you pick is kept, and a damaged file never counts as a yes to an AI."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

from brain import choice

SRC = Path(choice.__file__).resolve().parents[1]
PICKED = {"way": "claude", "keys_too": True, "first": {"smart": "groq", "fast": "mistral"}, "models": {"smart": "opus", "fast": "sonnet"}}
DAMAGED = [
    "", " ", "{", '{"way": "claude"', "null", "[]", "5", '"claude"', "{}", "[" * 100_000, b"\xff\xfe\x00", b'\xef\xbb\xbf{"way": "claude"}',
    {"way": ""}, {"way": None}, {"way": 0}, {"way": False}, {"way": True}, {"way": ["claude"]}, {"way": {"claude": True}}, {"way": "Claude"},
    {"way": "robot"}, {"keys_too": True}, {"mcpServers": {"sales-sq": {"command": "x"}}}, {"first": {"smart": "groq"}, "models": {"smart": "opus"}},
    {"way": "claude", "first": "groq"}, {"way": "claude", "first": ["groq"]}, {"way": "claude", "models": "opus"}, {"way": "claude", "models": ["opus"]},
    {"way": "claude", "models": {"smart": "robot"}}, {"way": "claude", "models": {"smart": ["opus"]}}, {"way": "muse", "models": {"fast": 5}},
]  # fmt: skip


def put(content):
    raw = content if isinstance(content, bytes) else (content if isinstance(content, str) else json.dumps(content)).encode()
    choice.file().write_bytes(raw)
    return raw


# What you pick


def test_without_a_file_it_is_the_way_from_before(home):
    assert not choice.file().exists()
    now = choice.load()
    assert (now.way, now.keys_too, now.at) == ("keys", False, "") and now.uses_keys and not now.agent
    assert now.first == {"smart": "", "fast": ""} and now.models == {"smart": "sonnet", "fast": "haiku"}


@pytest.mark.parametrize("way, keys_too, agent, uses_keys", [
    ("keys", False, False, True), ("keys", True, False, True), ("claude", False, True, False), ("claude", True, True, True),
    ("muse", False, True, False), ("muse", True, True, True),
])  # fmt: skip
def test_each_way_says_who_may_work(home, way, keys_too, agent, uses_keys):
    saved = choice.save(way=way, keys_too=keys_too)
    assert saved == choice.load() and saved.way == way
    assert (saved.agent, saved.uses_keys) == (agent, uses_keys)


def test_save_changes_one_thing_and_keeps_the_rest(home, monkeypatch):
    monkeypatch.setattr(choice.clock, "iso", lambda: "2030-01-01T10:00:00+00:00")
    choice.save(**PICKED)
    monkeypatch.setattr(choice.clock, "iso", lambda: "2031-01-01T10:00:00+00:00")
    choice.save(models={"fast": "haiku"})
    choice.save(first={"smart": ""})
    now = choice.save(keys_too=False)
    wanted = choice.Choice("claude", False, {"smart": "", "fast": "mistral"}, {"smart": "opus", "fast": "haiku"}, "2030-01-01T10:00:00+00:00")
    assert now == choice.load() == wanted
    assert choice.save(way="muse").at == "2031-01-01T10:00:00+00:00"  # only a new pick has a new time


@pytest.mark.parametrize("wrong", [
    {"way": "robot"}, {"way": "Claude"}, {"way": ""}, {"way": None}, {"way": 1}, {"way": ["claude"]}, {"models": {"smart": "robot"}},
    {"models": {"fast": ""}}, {"models": {"fast": None}}, {"models": {"smart": ["opus"]}}, {"way": "keys", "models": {"smart": "robot"}},
])  # fmt: skip
def test_a_wrong_pick_is_refused_and_nothing_changes(home, wrong):
    before = choice.save(**PICKED)
    with pytest.raises(ValueError, match="^Pick "):
        choice.save(**wrong)
    assert choice.load() == before


# A damaged file


@pytest.mark.parametrize("content", DAMAGED, ids=lambda c: repr(c)[:50])
def test_a_damaged_file_never_counts_as_a_yes_to_an_ai(home, content):
    put(content)
    now = choice.load()
    assert now == choice.Choice(way="") and not now.agent and not now.uses_keys


def test_a_folder_in_the_place_of_the_file_is_no_yes(home):
    choice.file().mkdir()
    assert choice.load().way == ""


def test_a_file_with_only_a_part_gets_the_usual_values(home):
    put({"way": "claude"})
    assert choice.load() == choice.Choice("claude")
    put({"way": "muse", "first": {"fast": "groq"}, "models": {"smart": "opus"}, "something_new": 5})
    assert choice.load() == choice.Choice("muse", False, {"smart": "", "fast": "groq"}, {"smart": "opus", "fast": "haiku"})


@pytest.mark.parametrize("value", ["yes", "true", 1, [True], {"yes": True}, None])
def test_only_a_clear_yes_lets_the_free_keys_help(home, value):
    put(PICKED | {"keys_too": value})
    now = choice.load()
    assert now.way == "claude" and now.keys_too is False and not now.uses_keys
    assert choice.save(keys_too=value).keys_too is False


@pytest.mark.parametrize("change", [{"models": {"smart": "opus"}}, {"first": {"smart": "groq"}}, {"keys_too": True}, {}])
def test_a_damaged_file_waits_until_you_pick_again(home, change):
    raw = put('{"way": "claude"')
    with pytest.raises(ValueError, match="^Pick "):
        choice.save(**change)
    assert choice.file().read_bytes() == raw and choice.load().way == ""
    assert choice.save(way="claude") == choice.load() and choice.load().agent


# The file


def test_the_file_is_only_for_you(home):
    put(PICKED)
    choice.file().chmod(0o644)
    choice.save(keys_too=False)
    assert stat.S_IMODE(choice.file().stat().st_mode) == 0o600
    assert not [f for f in home.iterdir() if f.name.endswith(".part")]


def test_a_full_disk_leaves_your_pick_as_it_was(home, monkeypatch):
    before = choice.save(**PICKED)

    def full(*_):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(choice.os, "replace", full)
    with pytest.raises(OSError):
        choice.save(way="keys")
    assert choice.load() == before


SAVE_OFTEN = """
import sys
from brain import choice
part, job, *words = sys.argv[1:]
for i in range(50):
    if i and getattr(choice.load(), part)[job] != word:
        sys.exit("Another program wrote an old word over mine.")
    word = words[i % 2]
    choice.save(**{part: {job: word}})
"""


def test_programs_that_save_at_the_same_time_lose_nothing(home):
    choice.save(way="claude")
    work = (("first", "smart", "mistral", "groq"), ("models", "smart", "haiku", "opus"), ("models", "fast", "opus", "sonnet"))
    env = os.environ | {"PYTHONPATH": str(SRC)}
    running = [subprocess.Popen([sys.executable, "-c", SAVE_OFTEN, *words], env=env, stderr=subprocess.PIPE, text=True) for words in work]
    while any(one.poll() is None for one in running):
        assert choice.load().way == "claude"  # nobody ever sees a half file
        time.sleep(0.002)
    assert [one.communicate(timeout=20)[1] for one in running] == ["", "", ""]
    now = choice.load()
    assert now.first == {"smart": "groq", "fast": ""} and now.models == {"smart": "opus", "fast": "sonnet"}
