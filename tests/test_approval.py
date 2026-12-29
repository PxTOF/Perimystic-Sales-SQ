from __future__ import annotations

import sqlite3

import pytest
from conftest import BODY, ME

from brain import approval, auditor, db, exclusions, paths, profile, sender


def get(conn, draft_id):
    return db.one(conn, "SELECT * FROM drafts WHERE id=?", draft_id)


def yes(conn, draft_id):
    approval.approve(conn, draft_id, approval.mark(get(conn, draft_id)))


def leaves(conn, draft_id, state="trying"):
    conn.executescript(sender.SCHEMA)
    conn.execute(
        "INSERT INTO mail(draft_id,approved_at,brand,recipient,account,message_id,subject,state,day,at)"
        " VALUES (?,'x','b','mira@claymoon.example.com','robin@example.com','<1@example.com>','s',?,'2030-01-01','x')", (draft_id, state)
    )  # fmt: skip


def test_a_yes_for_the_exact_text(conn, draft):
    yes(conn, draft)
    assert get(conn, draft)["status"] == "approved" and approval.good(conn, draft) == ""


@pytest.mark.parametrize("seen", ["", "0" * 64, None])
def test_a_forged_mark_is_no_yes(conn, draft, seen):
    with pytest.raises(approval.Refused, match="changed"):
        approval.approve(conn, draft, seen)
    assert get(conn, draft)["status"] == "ready"


@pytest.mark.parametrize(("column", "value"), [("subject", "Other"), ("body", BODY + " "), ("to_email", "other@claymoon.example.com")])
def test_the_mark_of_an_old_page_is_no_yes(conn, draft, column, value):
    old = approval.mark(get(conn, draft))
    conn.execute(f"UPDATE drafts SET {column}=? WHERE id=?", (value, draft))
    with pytest.raises(approval.Refused, match="changed"):
        approval.approve(conn, draft, old)


def test_the_mark_of_another_text_is_no_yes(conn, draft):
    twin = conn.execute(
        "INSERT INTO drafts(brand_id,kind,to_email,subject,body,created_at) SELECT brand_id,kind,to_email,subject,body,created_at FROM drafts WHERE id=?",
        (draft,),
    ).lastrowid
    with pytest.raises(approval.Refused):
        approval.approve(conn, twin, approval.mark(get(conn, draft)))


def test_a_mark_written_past_the_app_does_not_open_the_last_gate(conn, draft):
    conn.execute("UPDATE drafts SET status='approved', approved_mark='forged', approved_at='x' WHERE id=?", (draft,))
    assert "not the one" in approval.good(conn, draft)


def test_the_database_locks_a_text_with_a_yes(conn, draft):
    yes(conn, draft)
    with pytest.raises(sqlite3.IntegrityError, match="locked"):
        conn.execute("UPDATE drafts SET body='x' WHERE id=?", (draft,))


def test_an_edit_needs_a_new_yes(conn, draft):
    old = approval.mark(get(conn, draft))
    approval.approve(conn, draft, old)
    approval.edit(conn, draft, "Mira, the\nlamp", BODY.replace("One short film", "One film"))
    d = get(conn, draft)
    assert (d["status"], d["approved_mark"], d["approved_at"], d["subject"], d["made_by"]) == ("ready", None, None, "Mira, the lamp", "you")
    assert approval.good(conn, draft)
    with pytest.raises(approval.Refused):
        approval.approve(conn, draft, old)
    yes(conn, draft)


def test_an_edit_that_breaks_halfway_changes_nothing(conn, draft):
    """The yes may not be lost, and the words may not change, when the second half of the work fails."""
    yes(conn, draft)
    before = tuple(get(conn, draft))
    conn.execute("CREATE TRIGGER broken BEFORE UPDATE OF body ON drafts BEGIN SELECT RAISE(ABORT, 'no room'); END")
    with pytest.raises(sqlite3.IntegrityError, match="no room"):
        approval.edit(conn, draft, "New", "New words")
    assert tuple(get(conn, draft)) == before and not conn.in_transaction


def test_the_look_and_the_change_are_one_step(conn, draft, monkeypatch):
    """While move or edit looks, no other connection can start this email."""
    yes(conn, draft)
    other, tries = sqlite3.connect(db.paths.database(), timeout=0, isolation_level=None), []
    real = approval._in_flight

    def look(c, draft_id):
        assert c.in_transaction
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            other.execute("UPDATE brands SET notes='x'")
        tries.append(1)
        return real(c, draft_id)

    monkeypatch.setattr(approval, "_in_flight", look)
    approval.move(conn, draft, "parked")
    approval.edit(conn, draft, "New", "New words")
    other.execute("UPDATE brands SET notes='x'")  # the lock is gone again
    other.close()
    assert len(tries) == 2 and not conn.in_transaction


@pytest.mark.parametrize("state", ["trying", "accepted", "proven", "unproven", "bounced"])
def test_an_email_that_may_have_left_stays_as_it_is(conn, draft, state):
    yes(conn, draft)
    leaves(conn, draft, state)
    before = tuple(get(conn, draft))
    for work in (lambda: approval.move(conn, draft, "ready"), lambda: approval.edit(conn, draft, "New", "New words")):
        with pytest.raises(approval.Refused, match="left"):
            work()
        assert not conn.in_transaction
    assert tuple(get(conn, draft)) == before


def test_a_refused_email_can_be_changed(conn, draft):
    yes(conn, draft)
    leaves(conn, draft, "refused")
    approval.move(conn, draft, "ready")
    assert get(conn, draft)["status"] == "ready"


@pytest.mark.parametrize("to", ["approved", "sent", "blocked", ""])
def test_move_never_gives_a_yes(conn, draft, to):
    with pytest.raises(approval.Refused):
        approval.move(conn, draft, to)


def test_an_empty_edit_is_refused(conn, draft):
    for subject, body in ((" ", "x"), ("x", " \r\n")):
        with pytest.raises(approval.Refused):
            approval.edit(conn, draft, subject, body)
    assert get(conn, draft)["body"] == BODY


def test_an_answer_to_a_person_never_gets_a_yes(conn, me, brand):
    reply = conn.execute(
        "INSERT INTO drafts(brand_id,kind,to_email,subject,body,created_at) VALUES (?,'reply','mira@claymoon.example.com','Re: Lamp',?,'x')", (brand, BODY)
    ).lastrowid
    with pytest.raises(approval.Refused, match="draft only"):
        yes(conn, reply)
    for status in ("approved", "sent"):
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("UPDATE drafts SET status=?, approved_mark='x', approved_at='x' WHERE id=?", (status, reply))
    assert approval.good(conn, reply)


def test_the_gates_are_asked_again_after_the_yes(conn, draft, brand):
    yes(conn, draft)
    exclusions.add(domain="claymoon.example.com")
    assert "do-not-contact" in approval.good(conn, draft)


def test_a_reply_takes_back_the_yes(conn, draft, brand):
    yes(conn, draft)
    auditor.add_reply(conn, brand, "Please stop.")
    assert approval.good(conn, draft) == "It has no yes."


def test_a_brand_that_is_not_a_fit_gets_no_email_also_after_the_yes(conn, draft, brand):
    approval.approve(conn, draft, approval.mark(db.one(conn, "SELECT * FROM drafts")))
    assert approval.good(conn, draft) == ""
    conn.execute("UPDATE brands SET status='no' WHERE id=?", (brand,))
    assert "not a fit" in approval.good(conn, draft)


def test_a_new_address_needs_a_new_yes(conn, draft, brand):
    """The owner corrects the address after the yes. Nothing may go to the old one, and nothing to the new one without a look."""
    yes(conn, draft)
    conn.execute("UPDATE brands SET contact_email='kim@claymoon.example.com' WHERE id=?", (brand,))
    assert approval.good(conn, draft) == approval.NEW_ADDRESS
    assert approval.readdress(conn, brand, "kim@claymoon.example.com") == 1 and approval.readdress(conn, brand, "Kim@claymoon.example.com") == 0
    d = get(conn, draft)
    assert (d["to_email"], d["status"], d["approved_mark"]) == ("kim@claymoon.example.com", "ready", None)
    yes(conn, draft)
    assert approval.good(conn, draft) == ""


@pytest.mark.parametrize(("old", "new"), [("mira+old", "mira"), ("mira", "mira+new")])
def test_another_spelling_of_the_address_needs_a_new_yes_too(conn, draft, brand, old, new):
    conn.execute("UPDATE drafts SET to_email=? WHERE id=?", (f"{old}@claymoon.example.com", draft))
    yes(conn, draft)
    assert approval.readdress(conn, brand, f"{new}@claymoon.example.com") == 1
    d = get(conn, draft)
    assert (d["to_email"], d["status"], d["approved_mark"]) == (f"{new}@claymoon.example.com", "ready", None)


def test_new_words_take_away_the_old_reason(conn, draft):
    conn.execute("UPDATE drafts SET why='Old reason.' WHERE id=?", (draft,))
    approval.edit(conn, draft, "New", "New words")
    assert db.scalar(conn, "SELECT why FROM drafts") == ""


def test_no_first_email_after_a_reply(conn, draft, brand):
    """A first email that you said no to before the reply cannot come back and get a yes."""
    approval.move(conn, draft, "rejected")
    auditor.add_reply(conn, brand, "Tell me more.")
    approval.move(conn, draft, "ready")
    with pytest.raises(approval.Refused, match="wrote back"):
        yes(conn, draft)


# Answers that an AI agent wrote -----------------------------------------------------------------------------------------


def wrote(conn, *names, who="Claude"):
    for name in names:
        approval.agent_wrote(conn, who, name)
    return approval.to_read(conn)


def test_answers_of_an_agent_stop_every_yes_until_you_read_them(conn, draft):
    assert approval.to_read(conn) == {} and approval.problem(conn, draft) == ""
    found = wrote(conn, "offer", "voice", "offer")
    assert (found["who"], found["names"]) == ("Claude", ["voice", "offer"])
    with pytest.raises(approval.Refused, match="^Claude wrote answers for your Brain"):
        yes(conn, draft)
    assert get(conn, draft)["status"] == "ready"
    approval.owner_read(conn, found["mark"])
    assert approval.to_read(conn) == {}
    yes(conn, draft)


def test_the_sender_hears_it_too_when_the_yes_was_there_first(conn, draft):
    yes(conn, draft)
    assert approval.good(conn, draft) == ""
    found = wrote(conn, "offer")
    assert "wrote answers for your Brain" in approval.good(conn, draft) and get(conn, draft)["status"] == "approved"
    approval.owner_read(conn, found["mark"])
    assert approval.good(conn, draft) == ""  # your yes was only waiting


def test_only_the_mark_of_the_answers_you_saw_counts(conn, draft):
    old = wrote(conn, "offer")["mark"]
    one_more = wrote(conn, "voice")["mark"]
    profile.save(profile.make(ME | {"offer": "We plan long films."}))  # the same question, but new words
    for seen in (old, one_more, "", None, "x"):
        with pytest.raises(approval.Refused, match="changed since you opened"):
            approval.owner_read(conn, seen)
    assert approval.to_read(conn)["names"] == ["offer", "voice"] and not conn.in_transaction
    approval.owner_read(conn, approval.to_read(conn)["mark"])
    assert approval.problem(conn, draft) == ""


def test_an_answer_of_your_own_needs_no_reading(conn, draft):
    wrote(conn, "offer", "voice")
    approval.owner_wrote(conn, "rules")
    assert approval.to_read(conn)["names"] == ["offer", "voice"]
    approval.owner_wrote(conn, "offer")
    assert approval.to_read(conn)["names"] == ["voice"] and approval.problem(conn, draft)
    approval.owner_wrote(conn, "voice")  # the last one opens the gate
    assert approval.to_read(conn) == {} and approval.problem(conn, draft) == ""
    approval.owner_wrote(conn, "voice")
    assert approval.to_read(conn) == {}


def test_the_answers_of_two_agents_do_not_get_the_name_of_one(conn, draft):
    wrote(conn, "offer", who="Claude")
    found = wrote(conn, "voice", who="Muse")
    assert (found["who"], found["names"]) == ("AI agent", ["offer", "voice"])
    assert approval.problem(conn, draft).startswith("An AI agent wrote answers for your Brain.")
    approval.owner_wrote(conn, "offer")
    assert approval.to_read(conn)["names"] == ["voice"]
    assert wrote(conn, "voice", who="Muse")["who"] == "Muse"  # now all that is left is from Muse
    approval.owner_read(conn, approval.to_read(conn)["mark"])
    assert wrote(conn, "offer", who="Claude")["who"] == "Claude"


@pytest.mark.parametrize("broken", [
    "{", "[]", "5", "null", '"offer"', "{}", " ", "[" * 100_000, '{"who": "Claude"}', '{"names": ["offer"]}', '{"who": "Claude", "names": []}',
    '{"who": "Claude", "names": "offer"}', '{"who": "Claude", "names": [5]}', '{"who": 5, "names": ["offer"]}', '{"who": "", "names": ["offer"]}',
], ids=lambda x: x[:35])  # fmt: skip
def test_a_note_that_cannot_be_read_stops_every_yes_too(conn, draft, broken):
    """Nobody knows which answers are in it. So you look at all of them once."""
    yes(conn, draft)
    db.note(conn, approval.AGENT_WROTE, broken)
    found = approval.to_read(conn)
    assert (found["who"], found["names"]) == ("AI agent", []) and approval.good(conn, draft).startswith("An AI agent wrote answers")
    approval.owner_wrote(conn, "offer")
    assert approval.good(conn, draft)
    assert wrote(conn, "voice")["names"] == [] and approval.good(conn, draft)  # one more answer does not make the others read
    db.note(conn, approval.AGENT_WROTE, broken)
    approval.owner_read(conn, found["mark"])
    assert approval.to_read(conn) == {} and approval.good(conn, draft) == ""


def test_answers_that_no_page_can_show_do_not_count_as_read(conn, draft):
    wrote(conn, "offer")
    paths.settings().write_text("{")
    for seen in (approval.to_read(conn)["mark"], ""):
        with pytest.raises(ValueError, match="cannot be read"):
            approval.owner_read(conn, seen)
    profile.save(profile.make(ME))
    assert approval.to_read(conn)["names"] == ["offer"] and approval.problem(conn, draft)
