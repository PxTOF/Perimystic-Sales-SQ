"""No test may ever reach the real data, the real Keychain or the real Claude of the owner, whatever it calls its arguments."""

from __future__ import annotations

from pathlib import Path

import pytest

from brain import claude, keys, mailcheck, paths

REAL = Path.home() / "Perimystic-Sales-SQ-Data"


@pytest.mark.parametrize("home", ["/auditor"])
def test_an_argument_called_home_changes_nothing(home, tmp_path):
    assert home == "/auditor" and paths.home() == tmp_path / "home" != REAL
    assert "_find" not in keys._find.__name__ and claude.find() is None and mailcheck._host("example.com", "MX") is None


def test_without_the_fixture_the_folder_is_still_not_the_real_one(monkeypatch):
    import conftest

    assert conftest.os.environ["BRAIN_HOME"] and paths.home() != REAL
