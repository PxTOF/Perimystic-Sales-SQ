from __future__ import annotations

import json

import pytest
from conftest import ME

from brain import paths, profile


def test_an_old_settings_file_without_the_new_questions_still_loads(home):
    old = {k: v for k, v in ME.items() if k not in ("sells", "skip_clients")}
    paths.settings().write_text(json.dumps(old))
    p = profile.load()
    assert p.sells == p.skip_clients == "" and p.missing() == []


def test_the_new_answers_are_saved_and_read(me):
    profile.save(profile.make(ME | {"sells": "Short films.\r\nAnd photos.", "skip_clients": "Big chains"}))
    p = profile.load()
    assert p.sells == "Short films.\nAnd photos." and p.skip_clients == "Big chains"
    assert paths.settings().stat().st_mode & 0o777 == 0o600


def test_an_empty_profile_and_the_example_are_not_ready(home):
    assert len(profile.load().missing()) == len(profile.NEEDED)
    data = {k: v for k, v in profile.EXAMPLE.items()}
    assert {"your brand name", "your name", "what you offer"} <= set(profile.make(data).missing())


def test_every_example_is_a_real_setting():
    profile.make(dict(profile.EXAMPLE))


@pytest.mark.parametrize("bad", [
    {"nope": 1}, {"brand_name": "A\nBcc: x@example.com"}, {"owner_name": 'A "B"'}, {"website": "<b>"}, {"words_min": 90, "words_max": 60},
    {"opens": 18, "closes": 9}, {"weekdays": []}, {"daily_total": 101}, {"followup_days": ["x"]}, {"accounts": [{"address": "nobody"}]},
    {"accounts": [{"address": "a@example.com"}, {"address": "A@example.com"}]}, {"accounts": [{"address": "a@example.com", "daily_limit": 51}]},
])  # fmt: skip
def test_wrong_settings_are_refused(home, bad):
    with pytest.raises(ValueError):
        profile.make(bad)


@pytest.mark.parametrize("text", ["{", "[]", '{"nope": 1}'])
def test_a_broken_file_is_an_error_and_not_an_empty_brand(home, text):
    paths.settings().write_text(text)
    with pytest.raises(ValueError):
        profile.load()


def test_names_in_the_from_line_and_at_the_end():
    p = profile.make(ME)
    assert p.sender_name == "Robin Sample from Paper Boat Films" and p.closing == "Robin Sample"
    assert profile.make(ME | {"sign_off": "Best,\nRobin"}).closing == "Best,\nRobin"
