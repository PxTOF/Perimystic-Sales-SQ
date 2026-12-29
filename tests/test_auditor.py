from __future__ import annotations

import json
from dataclasses import replace

import pytest
from ai import GOOD_AUDIT, fake, ready
from conftest import BODY
from test_app import Page, alone, jobs_end  # noqa: F401

from brain import approval, auditor, db, profile, scout, sender


def get(conn, draft_id):
    return db.one(conn, "SELECT * FROM drafts WHERE id=?", draft_id)


def test_without_an_ai_only_the_rules_count(conn, draft):
    done = auditor.audit(conn, draft)
    assert done["ok"] and done["ai"] is None and done["rules"] and done["at"]
    assert json.loads(get(conn, draft)["audit_json"]) == done


def test_a_broken_hard_rule_is_not_ok(conn, draft):
    conn.execute("UPDATE drafts SET body=body||' $5' WHERE id=?", (draft,))
    assert not auditor.audit(conn, draft)["ok"]


def test_only_real_quotes_count(conn, draft):
    ready()
    http, seen = fake(audit=GOOD_AUDIT | {
        "unsupported": [{"text": "It is made BY HAND in small  batches.", "why": "No fact \u2014 none."}, {"text": "You sold 900 lamps last year", "why": "x"}, "y"],
        "too_generic": [{"text": "a photo may not show", "why": 5}],
    })  # fmt: skip
    ai = auditor.audit(conn, draft, http=http)["ai"]
    assert ai["unsupported"] == [{"text": "It is made BY HAND in small batches.", "why": "No fact, none."}]
    assert ai["too_generic"] == [{"text": "a photo may not show", "why": ""}]
    assert "{{" not in seen[0][1]


@pytest.mark.parametrize(("mail", "ai"), [("It's made by hand.", "It\u2019s made by hand."), ("It\u2019s made by hand.", "It's made by hand.")])
def test_a_quote_counts_with_other_quote_marks_too(mail, ai):
    """A second _flat in auditor.py once took the place of the first one, and then the Auditor dropped such a find."""
    assert auditor._quotes([{"text": ai, "why": "No fact."}], auditor._flat(mail)) and auditor._broken([ai], [mail]) == [mail]


def test_a_good_word_of_the_ai_is_never_a_yes(conn, draft):
    ready()
    http, _ = fake(audit=GOOD_AUDIT)
    assert auditor.audit(conn, draft, http=http)["ok"]
    assert get(conn, draft)["status"] == "ready" and not get(conn, draft)["approved_mark"]


@pytest.mark.parametrize("change", [{"real_reason": False}, {"injection_suspected": True}])
def test_no_reason_or_orders_are_not_ok(conn, draft, change):
    ready()
    http, _ = fake(audit=GOOD_AUDIT | change)
    assert not auditor.audit(conn, draft, http=http)["ok"]


def test_half_an_answer_is_no_audit(conn, draft):
    ready()
    http, _ = fake(audit={"real_reason": "yes"})
    assert auditor.audit(conn, draft, http=http)["ai"] is None


def test_an_audit_of_old_words_is_not_kept(conn, draft):
    ready()

    def slow():
        approval.edit(conn, draft, "New", "New words")
        return GOOD_AUDIT

    http, _ = fake(audit=slow)
    with pytest.raises(ValueError, match="changed"):
        auditor.audit(conn, draft, http=http)
    assert get(conn, draft)["audit_json"] == ""


def test_a_text_that_is_gone(conn, me):
    with pytest.raises(ValueError, match="gone"):
        auditor.audit(conn, 99)


@pytest.mark.parametrize("before", ["ready", "approved", "parked"])
def test_a_reply_stops_what_waits(conn, draft, brand, before):
    if before == "approved":
        approval.approve(conn, draft, approval.mark(get(conn, draft)))
    else:
        approval.move(conn, draft, before)
    reply = auditor.add_reply(conn, brand, " No,\r\nthank you. ")
    d = get(conn, draft)
    assert d["status"] == "blocked" and d["approved_mark"] is None and "wrote back" in d["why"]
    assert db.scalar(conn, "SELECT text FROM replies WHERE id=?", reply) == "No,\nthank you."
    with pytest.raises(approval.Refused):
        approval.move(conn, draft, "ready")


def test_a_reply_leaves_an_email_that_is_on_its_way(conn, draft, brand):
    approval.approve(conn, draft, approval.mark(get(conn, draft)))
    conn.executescript(sender.SCHEMA)
    conn.execute(
        "INSERT INTO mail(draft_id,approved_at,brand,recipient,account,message_id,subject,state,day,at)"
        " VALUES (?,'x','b','mira@claymoon.example.com','robin@example.com','<1@example.com>','s','trying','2030-01-01','x')", (draft,)
    )  # fmt: skip
    auditor.add_reply(conn, brand, "Hello")
    assert get(conn, draft)["status"] == "approved"


def test_a_bad_reply_changes_nothing(conn, draft):
    for brand_id, text in ((1, "  "), (99, "Hello")):
        with pytest.raises(ValueError):
            auditor.add_reply(conn, brand_id, text)
    assert get(conn, draft)["status"] == "ready" and not db.scalar(conn, "SELECT count(*) FROM replies") and not conn.in_transaction


RULES = ["Never say that we used the product.", "Do not ask a question.", "Never say hi."]


def test_your_own_rules_reach_the_ai_and_broken_ones_come_back_in_your_words(conn, me, draft):
    profile.save(replace(me, rules=RULES))
    ready()
    http, seen = fake(audit=GOOD_AUDIT | {"broken_rules": [2, "3", "never say  HI.", 9, 0, True, "A rule that nobody wrote", None]})
    done = auditor.audit(conn, draft, http=http)
    assert all(f"{n}. {r}" in seen[0][1] for n, r in enumerate(RULES, 1))
    assert done["ai"]["broken_rules"] == RULES[1:] and not done["ok"]
    assert json.loads(get(conn, draft)["audit_json"])["ai"]["broken_rules"] == RULES[1:]


@pytest.mark.parametrize("said", [{}, {"broken_rules": []}, {"broken_rules": "none"}, {"broken_rules": [1]}])
def test_no_broken_rule(conn, me, draft, said):
    profile.save(replace(me, rules=[] if said.get("broken_rules") == [1] else RULES))
    ready()
    http, _ = fake(audit=GOOD_AUDIT | said)
    done = auditor.audit(conn, draft, http=http)
    assert done["ai"]["broken_rules"] == [] and done["ok"]


# What an AI agent found


WEAK = {"text": "It is made by hand in small batches.", "why": "No fact says this."}
ORDERS = [True, "true", "Yes", 1]  # an AI does not always write its yes the right way


def without(*keys):
    return {k: v for k, v in GOOD_AUDIT.items() if k not in keys}


def test_an_agent_reads_an_email_and_no_other_ai_is_asked(conn, me, draft):
    ready()
    http, seen = fake(audit=GOOD_AUDIT)
    said = GOOD_AUDIT | {"unsupported": [WEAK, {"text": "You sold 900 lamps last year", "why": "x"}], "broken_rules": [1]}
    done = auditor.audit(conn, draft, http=http, said=said, who="Claude")
    assert done["ai"]["unsupported"] == [WEAK] and done["ai"]["broken_rules"] == me.rules and done["ai"]["model"] == "Claude"
    assert not done["ok"] and seen == [] and json.loads(get(conn, draft)["audit_json"]) == done
    assert auditor.audit(conn, draft, said=GOOD_AUDIT, who="Claude")["ok"]
    assert get(conn, draft)["status"] == "ready" and not get(conn, draft)["approved_mark"]  # a good word is never a yes


def test_a_good_word_of_an_agent_does_not_hide_a_broken_rule(conn, draft):
    conn.execute("UPDATE drafts SET body=replace(body, 'Can we', 'It costs 500 dollars. Can we') WHERE id=?", (draft,))
    assert not auditor.audit(conn, draft, said=GOOD_AUDIT, who="Claude")["ok"]


@pytest.mark.parametrize("said", [
    {}, {"real_reason": True}, without("real_reason"), without("unsupported"), without("too_generic"), GOOD_AUDIT | {"real_reason": "true"}, GOOD_AUDIT | {"real_reason": 1},
    GOOD_AUDIT | {"unsupported": "none"}, GOOD_AUDIT | {"unsupported": None}, GOOD_AUDIT | {"too_generic": {}},
])  # fmt: skip
def test_an_audit_that_is_only_half_there_does_not_count(conn, draft, said):
    before = "\n".join(conn.iterdump())
    with pytest.raises(ValueError, match="Give the whole JSON object"):
        auditor.audit(conn, draft, said=said, who="Claude")
    assert "\n".join(conn.iterdump()) == before
    ready()
    http, _ = fake(audit=said)
    assert auditor.audit(conn, draft, http=http)["ai"] is None


@pytest.mark.parametrize("change", [
    {"unsupported": [{"text": "You sold 900 lamps last year", "why": "x"}]}, {"too_generic": ["A photo may not show how the light moves."]}, {"unsupported": [{"text": "It is"}]},
    {"broken_rules": [9]}, {"broken_rules": "1"}, {"broken_rules": ["A rule that nobody wrote"]},
])  # fmt: skip
def test_points_of_an_agent_that_all_miss_are_no_clean_audit(conn, draft, change):
    """The agent did find something. The owner must not read that it found nothing."""
    with pytest.raises(ValueError, match=f'Nothing in "{next(iter(change))}" counts'):
        auditor.audit(conn, draft, said=GOOD_AUDIT | change, who="Claude")
    assert get(conn, draft)["audit_json"] == ""


@pytest.mark.parametrize("change", ["nothing", "words", "facts", "rules"])
def test_an_agent_must_have_read_the_words_of_now(conn, me, brand, draft, change):
    auditor.values(conn, get(conn, draft), me)  # its brief
    if change == "nothing":
        assert auditor.audit(conn, draft, said=GOOD_AUDIT, who="Claude")["ok"]
        return
    if change == "words":
        approval.edit(conn, draft, "The lamp", get(conn, draft)["body"].replace("the lamp at night", "the moon at night"))
    elif change == "facts":
        scout.add_fact(conn, brand, "The lamp is made by a machine.")
    else:
        profile.save(replace(me, rules=["Never say hi.", *me.rules]))  # number 1 is another rule now
    with pytest.raises(ValueError, match="changed after you read it"):
        auditor.audit(conn, draft, said=GOOD_AUDIT | {"broken_rules": [1]}, who="Claude")
    assert get(conn, draft)["audit_json"] == ""
    ready()
    http, _ = fake(audit=GOOD_AUDIT)
    assert auditor.audit(conn, draft, http=http)["ok"]  # the AI of the app reads the new words itself
    auditor.values(conn, get(conn, draft), profile.load())  # the agent takes a new brief
    assert auditor.audit(conn, draft, said=GOOD_AUDIT, who="Claude")["ai"]["model"] == "Claude"


@pytest.mark.parametrize("flag", ORDERS)
def test_orders_in_the_text_are_never_ok(conn, draft, flag):
    done = auditor.audit(conn, draft, said=GOOD_AUDIT | {"injection_suspected": flag}, who="Claude")
    assert done["ai"]["injection_suspected"] is True and not done["ok"]
    ready()
    http, _ = fake(audit=GOOD_AUDIT | {"injection_suspected": flag})
    done = auditor.audit(conn, draft, http=http)
    assert done["ai"]["injection_suspected"] is True and not done["ok"]


def test_an_agent_cannot_check_an_answer_to_a_person(conn, me, brand):
    reply = conn.execute("INSERT INTO drafts(brand_id,kind,subject,body,created_at) VALUES (?,'reply','Re: x','Hi','x')", (brand,)).lastrowid
    with pytest.raises(ValueError, match="An answer to a person cannot be checked"):
        auditor.audit(conn, reply, said=GOOD_AUDIT, who="Claude")
    assert get(conn, reply)["audit_json"] == ""


# What a first email should hold


PARTS = {"seen": "made by hand in small batches", "problem": "a photo may not show", "solution": None, "what_we_do": "You sold 900 lamps"}


def test_the_missing_parts_are_only_hints(conn, draft, me):
    ready()
    profile.save(replace(me, problem="Photos do not show how a product works."))
    http, _ = fake(audit=GOOD_AUDIT | {"parts": PARTS})
    done = auditor.audit(conn, draft, http=http)
    assert done["ai"]["missing"] == [auditor.PARTS["solution"], auditor.PARTS["what_we_do"]]  # words that are not in the email do not count
    assert done["ok"] and "A hint: It does not say how you can help." in Page().get("/writer").text


@pytest.mark.parametrize("parts", [None, "x", {"seen": "x"}, []])
def test_without_a_look_at_the_parts_nothing_is_said(conn, draft, parts):
    ready()
    http, _ = fake(audit=GOOD_AUDIT | {"parts": parts})
    assert auditor.audit(conn, draft, http=http)["ai"]["missing"] == []


def test_no_problem_is_no_gap_when_you_named_none(conn, draft, me):
    ready()
    profile.save(replace(me, problem=""))
    http, _ = fake(audit=GOOD_AUDIT | {"parts": dict.fromkeys(PARTS)})
    assert auditor.PARTS["problem"] not in auditor.audit(conn, draft, http=http)["ai"]["missing"]


def test_a_follow_up_needs_no_parts(conn, draft):
    ready()
    conn.execute("UPDATE drafts SET kind='followup' WHERE id=?", (draft,))
    http, _ = fake(audit=GOOD_AUDIT | {"parts": dict.fromkeys(PARTS)})
    assert auditor.audit(conn, draft, http=http)["ai"]["missing"] == []


# An email that you pasted


def test_the_ai_reads_a_pasted_email_only_when_you_want_it(conn, me, brand, monkeypatch):
    asked = []
    said = {"unsupported": [{"text": "small batches", "why": "No fact holds this."}], "too_generic": [], "real_reason": True, "broken_rules": [], "missing": [], "injection_suspected": False}
    monkeypatch.setattr(auditor, "_ask", lambda c, d, me, http: asked.append(dict(d)) or said)
    page, words = Page(), {"kind": "email", "text": BODY, "subject": "Mira, the clay lamp at night", "brand": str(brand)}
    assert "No fact holds this." not in page.press("/do/check-text", **words).text and not asked
    html = page.press("/do/check-text", **words, ai="yes").text
    assert 'Not proven: "small batches" No fact holds this.' in html and asked[0]["brand_id"] == brand and asked[0]["body"] == BODY
    assert "Pick An email and the brand" in page.press("/do/check-text", **words | {"brand": ""}, ai="yes").text
    assert "Pick An email and the brand" in page.press("/do/check-text", **words | {"kind": "caption"}, ai="yes").text
    page.press("/do/check-text", **words | {"text": f"{BODY} It costs $500."}, ai="yes")
    assert len(asked) == 1  # a text that breaks a fixed rule needs no AI
    assert db.scalar(conn, "SELECT count(*) FROM drafts") == db.scalar(conn, "SELECT count(*) FROM facts") == 0


@pytest.mark.parametrize("odd", ["\u00b2", "9" * 40, "-1", "x"])
def test_an_odd_brand_number_is_no_crash(conn, me, odd):
    page = Page()
    assert "Pick An email and the brand" in page.press("/do/check-text", kind="email", text=BODY, subject="Mira, the clay lamp at night", brand=odd, ai="yes").text
    assert "Pick the brand and paste what they wrote." in page.press("/do/reply", referer="/auditor", brand=odd, text="Hello").text


def test_a_pasted_email_without_a_ready_ai_says_so(conn, me, brand):
    html = Page().press("/do/check-text", kind="email", text=BODY, subject="Mira, the clay lamp at night", brand=str(brand), ai="yes").text
    assert "No AI was ready, so only the fixed rules looked." in html
