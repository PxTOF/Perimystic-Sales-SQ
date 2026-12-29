from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest

# The last wall in front of the owner's own data. Whatever a test forgets or replaces, this process never knows the real folder.
os.environ["BRAIN_HOME"] = tempfile.mkdtemp(prefix="sales-sq-test-")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from brain import claude, clock, db, keys, login, mailcheck, profile, terms  # noqa: E402

ME = {
    "brand_name": "Paper Boat Films", "owner_name": "Robin Sample", "offer": "We plan and edit short films for small shops.",
    "target_client": "Small shops that sell handmade things.", "voice": "Warm and plain.", "proof": ["We made 12 films for a test shop."],
    "rules": ["Never say that we used the product."], "call_to_action": "Can we do a 15 minute call this week?",
    "website": "https://studio.example.com", "words_min": 20, "words_max": 130,
    "accounts": [{"address": "robin@example.com", "daily_limit": 5}, {"address": "studio@example.com", "daily_limit": 5}],
    "opens": 6, "closes": 22, "weekdays": [0, 1, 2, 3, 4, 5, 6], "nothing_for": ["contact"],
}  # fmt: skip
BODY = (
    "Hi Mira,\n\nI saw your clay lamp on the website. It is made by hand in small batches.\n\nA photo may not show how the light moves."
    " One short film of the lamp at night can show it.\n\nI am Robin from Paper Boat Films. We plan and edit short films for small shops."
    "\n\nCan we do a 15 minute call this week?\n\nRobin Sample"
)


os.environ["BRAIN_HOME"] = str(Path(tempfile.gettempdir()) / "sales-sq-tests")  # the second lock: without the fixture below a test still never finds the real folder


@pytest.fixture(autouse=True)
def _never_the_real_things(tmp_path):
    """A private folder for each test, and a Keychain that is only a dict. No test touches real keys or starts the real Claude.
    It has a patch of its own, so monkeypatch.undo() in a test cannot take this away. One test did that and wrote into the real Keychain.
    Nobody asks for it by name. A test with a parameter called `home` once took its place, and the invented company went into the real settings."""
    chain: dict[str, str] = {}
    with pytest.MonkeyPatch.context() as own:
        own.setenv("BRAIN_HOME", str(tmp_path / "home"))
        own.setenv("BRAIN_NO_AUTO", "1")  # nothing starts by itself. A test that is about this takes it away
        own.setattr(keys, "_find", chain.get)
        own.setattr(keys, "_store", lambda service, account, value: chain.__setitem__(service, value))
        own.setattr(keys, "_drop", lambda service: chain.pop(service, None))
        own.setattr(claude, "find", lambda: None)
        own.setattr(mailcheck, "_host", lambda domain, what: None)  # nobody asks the internet about a domain
        own.setattr(login, "folder", lambda: tmp_path / "agents")
        own.setattr(login, "_launchctl", lambda *words: 0)  # no test talks to macOS about a helper
        db.first_run()
        c = db.connect()  # the terms are accepted, and sharing is still off. test_terms.py looks at the time before
        c.execute("INSERT INTO accepted VALUES (?,?,'',0)", (terms.VERSION, clock.iso()))
        c.close()
        yield


@pytest.fixture
def home(_never_the_real_things, tmp_path):
    """The folder of this test."""
    return tmp_path / "home"


@pytest.fixture
def conn(home):
    c = db.connect()
    yield c
    c.close()


@pytest.fixture
def me(home):
    return profile.save(profile.make(ME))


@pytest.fixture
def brand(conn):
    return conn.execute(
        "INSERT INTO brands(name,website,domain,contact_name,contact_email,status,created_at) VALUES (?,?,?,?,?,'good','2030-01-01')",
        ("Clay & Moon", "https://claymoon.example.com", "claymoon.example.com", "Mira Sample", "mira@claymoon.example.com"),
    ).lastrowid


@pytest.fixture
def draft(conn, me, brand):
    return conn.execute(
        "INSERT INTO drafts(brand_id,kind,to_email,subject,body,created_at) VALUES (?,'first',?,?,?,'2030-01-01')",
        (brand, "mira@claymoon.example.com", "Mira, the clay lamp at night", BODY),
    ).lastrowid
