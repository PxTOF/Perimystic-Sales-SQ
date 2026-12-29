"""Up to three keys for each AI service. A stand-in plays the `security` program of the Mac, so no real Keychain is ever touched."""

from __future__ import annotations

import re
import subprocess
import sys
import traceback
from pathlib import Path

import pytest

from brain import keys, lanes, paths, sender

REAL = {name: getattr(keys, name) for name in ("_find", "_store", "_drop")}  # conftest takes them away from every test
ONE, TWO, THREE, FOUR = (f"fake-key-for-tests-000{n}" for n in range(1, 5))
ID, OTHER_ID = "a1" * 16, "b2" * 16
FIRST = keys.PREFIX + "groq"


class Keychain:
    """`kept` is what the Keychain holds. `seen` has each command line, because every program of the Mac can read those."""

    def __init__(self):
        self.kept, self.seen, self.mood = {}, [], ""

    def run(self, words, *, input=None, timeout=None, **_):
        assert words[0] == "/usr/bin/security" and timeout
        self.seen.append(" ".join(words))
        if self.mood == "asleep":
            raise subprocess.TimeoutExpired(words, timeout)
        code, said = 0, ""
        if words[1:] == ["-i"]:
            line = re.fullmatch(r'add-generic-password -U -a "([^"\n]+)" -s "([^"\n]+)" -w "([^"\n]+)"\n', input)
            if self.mood != "locked":
                self.kept[line[2]] = line[3]
        elif words[1] == "find-generic-password":
            code, said = (0, self.kept[words[3]] + "\n") if words[3] in self.kept else (44, "")
        else:
            assert words[1:3] == ["delete-generic-password", "-s"]
            if self.mood != "locked":
                self.kept.pop(words[3], None)
        return subprocess.CompletedProcess(words, code, said, "")


@pytest.fixture
def chain(monkeypatch):
    for name, real in REAL.items():
        monkeypatch.setattr(keys, name, real)
    chain = Keychain()
    monkeypatch.setattr(keys.subprocess, "run", chain.run)
    return chain


@pytest.fixture
def groq():
    return lanes.plan()["providers"]["groq"]


@pytest.fixture
def cloudflare():
    return lanes.plan()["providers"]["cloudflare"]


# Places


def test_each_new_key_takes_the_first_free_place(chain, groq):
    assert keys.slots(groq) == [] and not keys.saved(groq)
    assert [keys.save(groq, k) for k in (ONE, f"  {TWO}\n", THREE)] == [1, 2, 3]
    assert keys.slots(groq) == [1, 2, 3] and [keys.get(groq, n) for n in (1, 2, 3)] == [ONE, TWO, THREE]
    assert chain.kept == {FIRST: ONE, f"{FIRST}-2": TWO, f"{FIRST}-3": THREE}  # the first name is the one from before


def test_the_same_key_twice_is_refused(chain, groq):
    keys.save(groq, ONE)
    keys.save(groq, TWO)
    for again in ((ONE,), (f" {TWO} ",), (ONE, "some words"), (ONE, ID)):  # only some services ask for an account ID
        with pytest.raises(keys.KeyRefused, match="saved already"):
            keys.save(groq, *again)
    assert keys.slots(groq) == [1, 2] and len(chain.kept) == 2


def test_three_are_the_most(chain, groq):
    for key in (ONE, TWO, THREE):
        keys.save(groq, key)
    before = dict(chain.kept)
    with pytest.raises(keys.KeyRefused, match="3 keys are the most"):
        keys.save(groq, FOUR)
    with pytest.raises(keys.KeyRefused, match="saved already"):
        keys.save(groq, TWO)
    assert chain.kept == before and keys.MOST == 3


def test_taking_the_middle_one_away_leaves_the_others(chain, groq):
    for key in (ONE, TWO, THREE):
        keys.save(groq, key)
    keys.remove(groq, 2)
    assert keys.slots(groq) == [1, 3] and [keys.get(groq, n) for n in (1, 2, 3)] == [ONE, None, THREE]
    assert keys.save(groq, FOUR) == 2 and keys.get(groq, 2) == FOUR
    keys.remove(groq)
    assert keys.slots(groq) == [2, 3] and keys.saved(groq)
    keys.remove(groq, 2)
    keys.remove(groq, 3)
    assert not keys.saved(groq) and chain.kept == {}


def test_something_that_is_no_key_counts_as_an_empty_place(chain, groq):
    chain.kept[FIRST] = "two words"
    assert keys.get(groq) is None and keys.slots(groq) == []
    assert keys.save(groq, ONE) == 1 and chain.kept == {FIRST: ONE}


# A service with an account ID


def test_each_key_can_have_its_own_account_or_the_one_that_is_there(chain, cloudflare):
    with pytest.raises(keys.KeyRefused, match="account ID too"):
        keys.save(cloudflare, ONE)
    assert chain.kept == {}
    assert [keys.save(cloudflare, ONE, ID), keys.save(cloudflare, TWO), keys.save(cloudflare, THREE, OTHER_ID)] == [1, 2, 3]
    assert [keys.account_id(cloudflare, n) for n in (1, 2, 3)] == [ID, ID, OTHER_ID] and len(chain.kept) == 6
    keys.remove(cloudflare, 1)
    assert keys.slots(cloudflare) == [2, 3] and keys.account_id(cloudflare, 2) == ID and len(chain.kept) == 4  # the others need nothing of the first
    keys.remove(cloudflare, 2)
    assert keys.save(cloudflare, FOUR) == 1 and keys.account_id(cloudflare, 1) == OTHER_ID


def test_the_account_of_a_key_can_be_changed(chain, cloudflare):
    keys.save(cloudflare, ONE, ID)
    assert keys.save(cloudflare, "", OTHER_ID) == 1 and keys.account_id(cloudflare, 1) == OTHER_ID and keys.get(cloudflare, 1) == ONE
    keys.save(cloudflare, TWO, ID)
    with pytest.raises(keys.KeyRefused, match="Paste the key too"):  # which one of the two?
        keys.save(cloudflare, "", ID)
    assert keys.save(cloudflare, ONE, ID.upper()) == 1 and [keys.account_id(cloudflare, n) for n in (1, 2)] == [ID, ID]
    with pytest.raises(keys.KeyRefused, match="saved already"):
        keys.save(cloudflare, ONE, ID.upper())


@pytest.mark.parametrize("account", ["short", ID[:-1], ID + "a", "g" * 32, "https://dash.example.com/" + ID])
def test_a_wrong_account_leaves_nothing_half_saved(chain, cloudflare, account):
    with pytest.raises(keys.KeyRefused, match="32 letters and numbers"):
        keys.save(cloudflare, ONE, account)
    assert chain.kept == {}


def test_a_key_without_its_account_is_not_ready_and_blocks_nothing(chain, cloudflare):
    """The page shows only whole keys. So one that lost its account ID must not take a place that nobody can see and free again."""
    for key in (ONE, TWO, THREE):
        keys.save(cloudflare, key, ID)
    del chain.kept[f"{cloudflare['id_service']}-2"]
    assert keys.slots(cloudflare) == [1, 3]
    assert keys.save(cloudflare, TWO, OTHER_ID) == 2 and keys.slots(cloudflare) == [1, 2, 3]  # the same key with its account makes it whole
    del chain.kept[f"{cloudflare['id_service']}-2"]
    assert keys.save(cloudflare, TWO) == 2 and keys.account_id(cloudflare, 2) == ID  # without an account it takes the one of the first key
    del chain.kept[f"{cloudflare['id_service']}-2"]
    assert keys.save(cloudflare, FOUR) == 2 and keys.slots(cloudflare) == [1, 2, 3] and keys.get(cloudflare, 2) == FOUR


# The Keychain


def test_no_two_names_in_the_keychain_are_the_same():
    places = [keys._name(p, n, what) for p in lanes.plan()["providers"].values() for what in ("service", "id_service") if p.get(what) for n in (1, 2, 3)]
    assert len(places) == len(set(places)) >= 21
    assert all(x.startswith(keys.PREFIX) and not x.startswith(sender.SERVICE) for x in places)  # the app passwords have names of their own


def test_a_key_never_stands_on_a_command_line(chain, cloudflare):
    keys.save(cloudflare, ONE, ID)
    keys.save(cloudflare, TWO)
    keys.slots(cloudflare)
    keys.remove(cloudflare, 1)
    lines = "\n".join(chain.seen)
    assert lines and not [x for x in (ONE, TWO, ID) if x in lines]


PASTED = ["my secret words", 'fake"; delete-keychain "x', "fake-key\nfake-key-two", "short", "k" * 513, "fake-key-for-tests-\u00e9\u00e9", "'fake-key-for-tests'"]


@pytest.mark.parametrize("pasted", PASTED, ids=lambda x: ascii(x)[:20])
def test_no_message_repeats_what_was_pasted(chain, groq, cloudflare, pasted):
    for provider, given in ((groq, (pasted,)), (cloudflare, (pasted, ID)), (cloudflare, (ONE, pasted))):
        with pytest.raises(keys.KeyRefused) as no:
            keys.save(provider, *given)
        shown = "".join(traceback.format_exception(no.value)) + repr(no.value.args)
        assert pasted not in shown and ONE not in shown and ID not in shown
    assert chain.kept == {}


def test_an_empty_field_is_refused(chain, groq, cloudflare):
    for provider, given in ((groq, ("",)), (groq, ("  ", ID)), (cloudflare, ("", "")), (cloudflare, ("",))):
        with pytest.raises(keys.KeyRefused, match="Paste the key first"):
            keys.save(provider, *given)
    with pytest.raises(keys.KeyRefused, match="Paste the key too"):
        keys.save(cloudflare, "", ID)
    with pytest.raises(keys.KeyRefused, match="own app"):
        keys.save(groq | {"paste": False}, ONE)
    assert chain.kept == {}


def test_a_keychain_that_does_not_help_is_told_in_plain_words(chain, groq):
    keys.save(groq, ONE)
    for mood, save, remove in (("asleep", "did not answer", "did not answer"), ("locked", "did not save", "did not remove")):
        chain.mood = mood
        for words, work in ((save, lambda: keys.save(groq, TWO)), (remove, lambda: keys.remove(groq))):
            with pytest.raises(keys.KeyRefused, match=words) as no:
                work()
            shown = "".join(traceback.format_exception(no.value))
            assert ONE not in shown and TWO not in shown
    chain.mood = "asleep"
    assert keys.get(groq) is None and not keys.saved(groq)
    chain.mood = ""
    assert chain.kept == {FIRST: ONE} and keys.saved(groq)


def test_no_test_can_take_away_the_pretend_keychain_and_folder(home, monkeypatch):
    """monkeypatch.undo() in a test once brought back the real Keychain, and a pretend key was written into it."""
    monkeypatch.setenv("BRAIN_NO_SEND", "1")
    pretend = keys._store
    monkeypatch.undo()
    assert keys._store is pretend and "<lambda>" in pretend.__qualname__ and paths.home() == home


@pytest.mark.parametrize("home", ["/auditor"])
def test_a_parameter_with_the_name_of_the_folder_takes_nothing_away(home, tmp_path):
    """A test with a parameter called `home` once wrote the invented company into the real settings."""
    assert home == "/auditor" and paths.home() == tmp_path / "home" and "<lambda>" in keys._store.__qualname__


def test_without_the_private_folder_a_test_still_never_finds_the_real_one():
    out = subprocess.run([sys.executable, "-c", "import conftest; from brain import paths; print(paths.home())"], cwd=Path(__file__).parent, capture_output=True, text=True, timeout=30, check=True).stdout
    assert out.strip().endswith("sales-sq-tests") and not out.startswith(str(Path.home() / "Perimystic"))
