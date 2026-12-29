"""The Sender against an invented mailbox. Nothing here opens a connection or can reach a real person."""

import email.generator
import email.header
import email.policy
import imaplib
import io
import random
import re
import smtplib
from datetime import datetime, timedelta
from email.message import EmailMessage
from types import SimpleNamespace

import pytest
from conftest import BODY, ME
from test_app import Page

from brain import approval, auditor, clock, db, exclusions, finder, keys, mailcheck, paths, profile, rules, scout, sender, writer

ONE, TWO = "robin@example.com", "studio@example.com"
SECRET = "abcdabcdabcdabcd"
MONDAY = datetime(2030, 1, 7, 11, 0).astimezone()


class Post:
    """What the invented Gmail holds: the Sent folder and the inbox of each account."""

    def __init__(self):
        self.sent, self.inbox, self.heard = {ONE: [], TWO: []}, {ONE: [], TWO: []}, set()
        self.answer = {}  # what the server says to a command: {"RCPT": (550, b"5.1.1 no such user")}
        self.offline = self.lose = self.hide = False
        self.opened = 0

    def all(self):
        return [m for box in self.sent.values() for m in box]


class Smtp:
    def __init__(self, post, account):
        self.post, self.account = post, account

    def login(self, address, password):
        assert (address, password) == (self.account, SECRET)
        if said := self.post.answer.get("AUTH"):
            raise smtplib.SMTPAuthenticationError(*said)

    def send_message(self, message, from_addr, to_addrs):
        assert from_addr == self.account and to_addrs == [message["To"]]
        if said := self.post.answer.get("MAIL"):
            raise smtplib.SMTPSenderRefused(*said, from_addr)
        if said := self.post.answer.get("RCPT"):
            raise smtplib.SMTPRecipientsRefused({to_addrs[0]: said})
        if said := self.post.answer.get("DATA"):
            raise smtplib.SMTPDataError(*said)
        if not self.post.hide:
            self.post.sent[self.account].append(email.message_from_bytes(message.as_bytes(), policy=email.policy.default))
        if self.post.lose:
            raise smtplib.SMTPServerDisconnected("gone")

    def quit(self):
        pass


class Imap:
    """The few commands of imaplib that the Sender uses."""

    def __init__(self, post, account):
        self.post, self.account, self.folder = post, account, ""

    def login(self, *_):
        pass

    logout = login

    def list(self):
        return "OK", [b'(\\HasNoChildren) "/" "INBOX"', b'(\\All \\HasNoChildren) "/" "[Gmail]/Alle Nachrichten"',
                      b'(\\HasNoChildren \\Sent) "/" "[Gmail]/Gesendet"']  # fmt: skip

    def select(self, folder, readonly=False):
        assert readonly, "the Sender may never change a mailbox"
        self.folder = folder
        return "OK", [b"1"]

    def response(self, code):
        return code, [b"7" if code == "UIDVALIDITY" else str(len(self.post.inbox[self.account]) + 1).encode()]

    def uid(self, command, *args):
        news = self.post.inbox[self.account]
        if command == "FETCH":
            assert args[1] == "(BODY.PEEK[])", "an email never gets marked as read"
            return "OK", [(b"1", news[int(args[0]) - 1])]
        if args[0] is None:
            low = int(re.match(r"UID (\d+):\*", args[1])[1])
            return "OK", [" ".join(str(n) for n in range(low, len(news) + 1)).encode()]
        assert args[0] == "X-GM-RAW"
        kind, _, value = args[1][1:-1].partition(":")
        if kind == "from":
            assert "Alle" in self.folder
            return "OK", [b"1" if value in self.post.heard else b""]
        assert "Gesendet" in self.folder
        key = {"rfc822msgid": lambda m: m["Message-ID"].strip("<>"), "to": lambda m: m["To"]}[kind]
        return "OK", [b"1" if any(key(m) == value for m in self.post.sent[self.account]) else b""]


@pytest.fixture
def post():
    return Post()


@pytest.fixture(autouse=True)
def now(monkeypatch):
    at = [MONDAY]
    monkeypatch.setattr(clock, "now", lambda: at[0])
    monkeypatch.delenv("BRAIN_NO_SEND", raising=False)
    monkeypatch.setattr(smtplib, "SMTP_SSL", None)  # the way to the real Gmail is shut
    monkeypatch.setattr(imaplib, "IMAP4_SSL", None)
    return at


@pytest.fixture
def opener(post):
    class Dummy(sender.Gmail):
        def _smtp(self):
            if post.offline:
                raise OSError
            post.opened += 1
            return Smtp(post, self.address)

        def _reader(self):
            if post.offline:
                raise OSError
            post.opened += 1
            return Imap(post, self.address)

    return lambda a: Dummy(a, sender._password(a))


@pytest.fixture
def run(conn, me, post, opener, monkeypatch):
    monkeypatch.setattr(rules, "check", lambda *a: [])
    for a in (ONE, TWO):
        sender.save_password(a, "abcd abcd abcd abcd")
        assert sender.test_account(a, conn=conn, opener=opener, sleep=lambda s: None)["ok"]
        assert post.sent[a].pop()["To"] == a, "the test goes to itself"
    return sender.Run(conn, opener=opener, sleep=lambda s: None, gap=lambda: 300)


def settings(**new):
    return profile.save(profile.make(ME | new))


def accounts(one, two, **new):
    return settings(accounts=[{"address": ONE, "daily_limit": one}, {"address": TWO, "daily_limit": two}], **new)


def to(n):
    return f"mira@shop{n}.example.com"


def write(conn, n=1, *, yes=True, **extra):
    b = db.scalar(conn, "SELECT id FROM brands WHERE domain=?", f"shop{n}.example.com") or conn.execute(
        "INSERT INTO brands(name,domain,contact_name,contact_email,status,created_at) VALUES (?,?,'Mira Sample',?,'good','2030-01-01')",
        (f"Clay Shop {n}", f"shop{n}.example.com", to(n)),
    ).lastrowid  # fmt: skip
    conn.execute("UPDATE brands SET contact_email=? WHERE id=?", (extra.get("to_email", to(n)), b))
    row = {"brand_id": b, "kind": "first", "to_email": to(n), "subject": f"Mira, lamp {n}", "body": BODY, "created_at": clock.iso()} | extra
    i = conn.execute(f"INSERT INTO drafts({','.join(row)}) VALUES ({','.join('?' * len(row))})", list(row.values())).lastrowid
    if yes:
        say_yes(conn, i)
    return i


def say_yes(conn, i):
    approval.approve(conn, i, approval.mark(db.one(conn, "SELECT * FROM drafts WHERE id=?", i)))


def go(run, now, most=3000):
    """Lets the time run until the Sender says that it is done."""
    for _ in range(most):
        wait = run.step()
        if wait is None:
            return
        now[0] += timedelta(seconds=max(wait, 1))
    raise AssertionError("it did not end")


def turns(run, now, n=30):
    for _ in range(n):
        now[0] += timedelta(seconds=run.step() or 60)


def status(conn, i):
    return db.scalar(conn, "SELECT status FROM drafts WHERE id=?", i)


def rows(conn):
    return db.rows(conn, "SELECT * FROM mail ORDER BY id")


def says(conn):
    return " ".join(r["say"] for r in sender.overview(conn)["recent"])


def bounce(who, why="550 5.1.1 The email account does not exist"):
    return (
        "From: Mail Delivery Subsystem <mailer-daemon@example.com>\r\nSubject: Delivery Status Notification (Failure)\r\n"
        f"X-Failed-Recipients: {who}\r\n"
        'Content-Type: multipart/report; boundary="b"\r\n\r\n--b\r\nContent-Type: text/plain\r\n\r\nAddress not found\r\n'
        f"--b\r\nContent-Type: message/delivery-status\r\n\r\nReporting-MTA: dns; x\r\n\r\nFinal-Recipient: rfc822; {who}\r\n"
        f"Action: failed\r\nDiagnostic-Code: smtp; {why}\r\n\r\n--b--\r\n"
    ).encode()


ALERT = b"From: Google <no-reply@accounts.google.com>\r\nSubject: Security alert\r\n\r\nLook"


# A normal day


def test_the_approved_text_goes_out_once_and_is_proven(conn, run, post, now):
    ids = [write(conn, n) for n in range(6)]
    go(run, now)
    assert sorted(m["To"] for m in post.all()) == [to(n) for n in range(6)]
    assert len(post.sent[ONE]) == len(post.sent[TWO]) == 3, "the accounts take turns"
    m = next(m for m in post.all() if m["To"] == to(0))
    assert m["Subject"] == "Mira, lamp 0" and m.get_content().replace("\r\n", "\n").strip() == BODY
    for i in ids:
        d = db.one(conn, "SELECT * FROM drafts WHERE id=?", i)
        assert d["status"] == "sent" and d["sent_at"] and d["sent_via"] in (ONE, TWO)
    page = sender.overview(conn)
    assert page["counts"] == {"proven": 6, "unproven": 0, "bounced": 0, "held": 0} and page["waiting"] == 0 and not page["problem"]
    assert [a["sent"] for a in page["accounts"]] == [3, 3] and sender.tried(conn) == set(ids)
    assert page["cap"] == 30 and page["window"] == "6:00 to 22:00" and page["days"] == "every day" and len(page["recent"]) == 6
    assert db.scalar(conn, "SELECT count(*) FROM drafts") == 6, "the Sender writes no new texts"


def test_the_real_rules_let_a_good_email_through(conn, draft, post, opener):
    sender.save_password(ONE, SECRET)
    sender.test_account(ONE, conn=conn, opener=opener, sleep=lambda s: None)
    say_yes(conn, draft)
    sender.Run(conn, opener=opener, sleep=lambda s: None).step()
    assert status(conn, draft) == "sent"


def test_an_address_that_came_back_is_on_the_list_and_the_company_can_get_another_one(conn, run, post, now):
    write(conn, 0)
    run.step()
    first = rows(conn)[0]
    post.inbox[first["account"]].append(bounce(first["recipient"]))
    now[0] += timedelta(minutes=6)
    run.step()
    assert [x["email"] for x in exclusions.read()] == [first["recipient"]] and "came back" in exclusions.read()[0]["reason"]
    b = db.scalar(conn, "SELECT brand_id FROM drafts WHERE to_email=?", first["recipient"])
    assert sender.dead(conn, b) == [first["recipient"]] and approval.paused(conn)
    now_ = db.one(conn, "SELECT status, contact_email, scout_say FROM brands WHERE id=?", b)  # the company said nothing, so it keeps its place
    assert now_["status"] == "good" and now_["contact_email"] == "" and "came back. Save another address" in now_["scout_say"]
    twin = scout.add_brand(conn, name="Shop Zero Garden", website="https://garden.example.com")
    for same in (b, twin):  # nobody gets an email there again, also no other company with this address
        Page().press(f"/do/brands/{same}/contact", contact_name="Mira", contact_email=first["recipient"])
        assert mailcheck.known_bad(conn, first["recipient"]) and not [x for x in finder.good(conn, profile.load())[0] if x["id"] == same]
    Page().press(f"/do/brands/{b}/contact", contact_name="Mira", contact_email="hello@shop0.example.com")
    assert db.scalar(conn, "SELECT contact_email FROM brands WHERE id=?", b) == "hello@shop0.example.com"


def test_a_broken_list_does_not_hinder_the_stop_after_an_email_that_came_back(conn, run, post, now, monkeypatch):
    write(conn, 0)
    run.step()
    post.inbox[rows(conn)[0]["account"]].append(bounce(to(0)))
    now[0] += timedelta(minutes=6)

    def broken(**given):
        raise exclusions.ListBroken("The list is broken.")

    monkeypatch.setattr(exclusions, "add", broken)
    assert run.step() is None and rows(conn)[0]["state"] == "bounced" and approval.paused(conn)
    assert mailcheck.known_bad(conn, to(0)) and db.scalar(conn, "SELECT contact_email FROM brands WHERE domain='shop0.example.com'") == ""  # the address is given up anyway


def test_two_emails_have_a_gap_also_after_a_new_start(conn, run, post, now, opener):
    assert sender.GAP == (200, 400)
    write(conn, 1), write(conn, 2)
    run.step()
    again = sender.Run(conn, opener=opener, sleep=lambda s: None)
    now[0] += timedelta(seconds=290)
    assert again.step() == 10 and len(rows(conn)) == 1
    now[0] += timedelta(seconds=10)
    again.step()
    assert len(rows(conn)) == 2
    assert 200 <= int(db.note(conn, "next")) - clock.epoch() <= 400


@pytest.mark.parametrize("name", ["Zo\u00eb M\u00fcller", "Sample, Robin", "\u0930\u0949\u092c\u093f\u0928", "Robin (Films)"])
def test_the_from_name_is_that_of_the_profile(conn, run, post, name):
    settings(owner_name=name)
    write(conn, 1)
    run.step()
    who = post.all()[0]["From"].addresses[0]
    assert who.display_name == f"{name} from Paper Boat Films" and who.addr_spec in (ONE, TWO)


def test_a_header_cannot_be_broken_open(conn, run, post):
    i = write(conn, 1, subject="Hi\nBcc: other@example.com")
    run.step()
    assert not post.all() and status(conn, i) == "approved" and "cannot be made into an email" in says(conn)
    with pytest.raises(ValueError):
        sender.build("Robin\r\nBcc: x@example.com", ONE, to(1), "a", "b")


# Your yes


def test_no_yes_means_not_sent(conn, run, post, now):
    i = write(conn, 1, yes=False)
    turns(run, now, 3)
    assert not post.all() and not rows(conn) and status(conn, i) == "ready"


def test_a_changed_text_or_a_false_mark_is_not_sent(conn, run, post, now):
    changed, forged = write(conn, 1), write(conn, 2, yes=False)
    conn.execute("DROP TRIGGER locked_text")  # as if somebody went around the lock
    conn.execute("UPDATE drafts SET body='Other words' WHERE id=?", (changed,))
    conn.execute("UPDATE drafts SET status='approved', approved_mark='forged', approved_at='2030-01-01' WHERE id=?", (forged,))
    turns(run, now, 3)
    assert not post.all() and not rows(conn)
    assert says(conn).count("not the one you said yes to") == 2 and sender.overview(conn)["counts"]["held"] == 2


def test_an_edited_text_needs_a_new_yes(conn, run, post, now):
    i = write(conn, 1)
    approval.edit(conn, i, "New subject", BODY)
    turns(run, now, 3)
    assert not post.all()
    say_yes(conn, i)
    run.step()
    assert post.all()[0]["Subject"] == "New subject"


@pytest.mark.parametrize("what", ["back", "edited", "stop", "night", "limit", "list", "broken list"])
def test_a_change_during_the_searches_counts(conn, run, post, now, monkeypatch, what):
    i = write(conn, 1)

    def slow(self, address):
        if what == "back":
            approval.move(conn, i, "ready")
        elif what == "edited":
            approval.edit(conn, i, "Other", BODY)
            now[0] += timedelta(seconds=5)
            say_yes(conn, i)
        elif what == "stop":
            approval.pause(conn, "stop")
        elif what == "night":
            now[0] = MONDAY.replace(hour=23)
        elif what == "limit":
            accounts(0, 0)
        elif what == "list":
            exclusions.add(brand="Clay Shop 1")
        else:
            paths.exclusions().write_text("nonsense\n")
        return False

    monkeypatch.setattr(sender.Gmail, "heard_from", slow)
    run.step()
    assert not post.all() and not rows(conn)


def test_an_answer_to_a_person_is_never_sent(conn, run, post, now):
    i = write(conn, 1, yes=False, kind="reply")
    with pytest.raises(approval.Refused):
        say_yes(conn, i)
    with pytest.raises(Exception, match="CHECK"):
        conn.execute("UPDATE drafts SET status='approved', approved_mark='x', approved_at='x' WHERE id=?", (i,))
    turns(run, now, 3)
    assert not post.all() and sender.waiting(conn) == []


# The do-not-contact list


def test_somebody_who_comes_on_the_list_after_the_yes_gets_nothing(conn, run, post, now):
    i, other = write(conn, 1), write(conn, 2)
    exclusions.add(domain="shop1.example.com")
    go(run, now)
    assert status(conn, i) == "blocked" and status(conn, other) == "sent" and [m["To"] for m in post.all()] == [to(2)]


@pytest.mark.parametrize("broken", ["nonsense\nx\n", None])
def test_a_broken_list_stops_all_sending(conn, run, post, now, broken):
    write(conn, 1)
    good = paths.exclusions().read_text()
    paths.exclusions().unlink() if broken is None else paths.exclusions().write_text(broken)
    assert run.step() == sender.OFFLINE_WAIT and not post.all() and "no email goes out" in db.note(conn, "problem")
    paths.exclusions().write_text(good)
    run.step()
    assert len(post.all()) == 1 and db.note(conn, "problem") == ""


LIST = ",".join(exclusions.HEADER) + "\n"


@pytest.mark.parametrize("row", [
    {"brand": "Clay Shop 1"}, {"email": "MIRA@shop1.example.com"}, {"domain": "shop1.example.com"}, {"instagram": "@clay.shop"}, {"person": "Sample, Mira"},
])  # fmt: skip
def test_every_kind_of_line_on_the_list_stops_an_email_that_has_its_yes(conn, run, post, now, row):
    i, other = write(conn, 1), write(conn, 2)
    conn.execute("UPDATE brands SET instagram='clay.shop' WHERE domain='shop1.example.com'")
    conn.execute("UPDATE brands SET contact_name='Nora Testwood' WHERE domain='shop2.example.com'")
    exclusions.add(**row)
    go(run, now)
    d = db.one(conn, "SELECT * FROM drafts WHERE id=?", i)
    assert (d["status"], d["approved_mark"]) == ("blocked", None) and "do-not-contact" in d["why"]
    assert db.scalar(conn, "SELECT status FROM brands WHERE domain='shop1.example.com'") == "stopped"
    assert status(conn, other) == "sent" and [m["To"] for m in post.all()] == [to(2)]


@pytest.mark.parametrize("broken", ["missing", "empty", "half a line", "half a quote", "empty signs", "wrong first line", "folder", "no rights", "other letters"])
def test_a_list_that_cannot_be_read_stops_every_account_and_the_sending_goes_on_after_the_repair(conn, run, post, now, broken):
    file, good = paths.exclusions(), LIST + "Fern Lane,,,,,No\n"
    raw = {"empty": "", "half a line": LIST + "Fern Lane,,,,,No\nClay Sh", "half a quote": LIST + '"Clay Sh', "empty signs": LIST + "\0" * 40, "wrong first line": "brand;email\n",
           "other letters": LIST.encode("utf-16")}.get(broken)  # fmt: skip
    ids = [write(conn, n) for n in range(4)]
    file.write_text(good)
    run.step()
    assert len(post.all()) == 1
    if broken == "no rights":
        file.chmod(0)
    else:
        file.unlink()
        if broken == "folder":
            file.mkdir()
        elif broken != "missing":
            file.write_bytes(raw if isinstance(raw, bytes) else raw.encode())
    for _ in range(20):  # some of these waits are long, so many turns pass
        now[0] += timedelta(seconds=run.step() or 60)
    assert len(post.all()) == len(rows(conn)) == 1 and not approval.paused(conn)
    why = db.note(conn, "problem")
    assert "do-not-contact list" in why or "exclusions.csv" in why
    assert "no email goes out" in why and "Error" not in why
    left = next(i for i in ids if status(conn, i) == "approved")
    assert approval.problem(conn, left) and why[:40] in Page().get("/sender").text, "the page says it too"
    if broken == "folder":
        file.rmdir()
    file.chmod(0o600) if broken == "no rights" else None
    file.write_text(good)
    go(run, now)
    assert len(post.all()) == 4 and {status(conn, i) for i in ids} == {"sent"} and not db.note(conn, "problem")


def test_an_app_that_opens_again_makes_no_empty_list_in_the_place_of_a_lost_one(conn, run, post, now):
    write(conn, 1)
    paths.exclusions().unlink()
    db.first_run()  # the app or a command of an agent starts
    assert not paths.exclusions().exists()
    turns(run, now, 5)
    assert not post.all() and "is missing" in db.note(conn, "problem")


def test_the_list_is_read_again_before_every_single_email(conn, run, post, now, monkeypatch):
    for n in range(4):
        write(conn, n)
    real, since = exclusions.read, []
    monkeypatch.setattr(exclusions, "read", lambda: since.append(len(post.all())) or real())
    go(run, now)
    assert len(post.all()) == 4 and set(range(4)) <= set(since), "it was read after each email and before the next one"
    assert all(since.count(n) >= 2 for n in range(4)), "before the searches and once more right before it leaves"


# Hours and limits


@pytest.mark.parametrize("at, open_", [
    (MONDAY.replace(hour=9, minute=59), False), (MONDAY.replace(hour=10), True), (MONDAY.replace(hour=17, minute=59), True),
    (MONDAY.replace(hour=18), False), (MONDAY + timedelta(days=5), False), (MONDAY + timedelta(days=4), True),
])  # fmt: skip
def test_only_in_your_hours_and_on_your_days(conn, run, post, now, at, open_):
    settings(opens=10, closes=18, weekdays=[0, 1, 2, 3, 4])
    write(conn, 1)
    now[0] = at
    run.step()
    assert bool(post.all()) is open_
    page = sender.overview(conn)
    assert page["window"] == "10:00 to 18:00" and page["days"] == "Monday to Friday"


def test_the_days_in_words():
    assert [sender.days_text(d) for d in ([2], [0, 1], [0, 2, 4])] == ["Wednesday", "Monday and Tuesday", "Monday, Wednesday and Friday"]


def test_an_email_waits_for_its_day(conn, run, post, now):
    write(conn, 1, send_on="2030-01-08")
    assert run.step() == sender.QUIET_WAIT and not post.all()
    now[0] += timedelta(days=1)
    run.step()
    assert len(post.all()) == 1


def test_the_limit_of_each_account_and_of_the_day_hold(conn, run, post, now):
    accounts(2, 1)
    for n in range(8):
        write(conn, n)
    turns(run, now)
    assert (len(post.sent[ONE]), len(post.sent[TWO])) == (2, 1)
    accounts(5, 5, daily_total=4)  # read again before the next email
    turns(run, now)
    assert len(post.all()) == 4
    now[0] = MONDAY + timedelta(days=1)
    turns(run, now)
    assert len(post.all()) == 8


def test_an_email_without_proof_and_one_by_hand_use_the_limit(conn, run, post, now):
    accounts(2, 0)
    hand = write(conn, 1)
    conn.execute("UPDATE drafts SET status='sent', sent_at=?, sent_via=? WHERE id=?", (clock.iso(), ONE, hand))
    write(conn, 2)
    post.lose = post.hide = True
    run.step()
    assert rows(conn)[0]["state"] == "trying" and sender.overview(conn)["accounts"][0]["sent"] == 2
    run.step()
    post.lose = post.hide = False
    approval.resume(conn)
    write(conn, 3)
    turns(run, now, 20)
    assert len(rows(conn)) == 1


def test_the_limits_are_low_by_default_and_have_a_most(conn, run, post):
    assert (profile.Account("a@example.com").daily_limit, profile.Profile().daily_total, profile.MOST_EACH, profile.MOST_A_DAY) == (10, 30, 50, 100)
    write(conn, 1)
    for part, high in (('"daily_limit": 5', '"daily_limit": 51'), ('"daily_total": 30', '"daily_total": 101')):  # somebody changes the file by hand
        good = paths.settings().read_text()
        assert part in good
        paths.settings().write_text(good.replace(part, high))
        assert run.step() == sender.OFFLINE_WAIT and not post.all()
        paths.settings().write_text(good)


@pytest.mark.parametrize("which", ["each", "all"])
def test_the_limits_hold_over_restarts_and_over_midnight(conn, run, post, now, opener, which):
    accounts(2, 1) if which == "each" else accounts(9, 9, daily_total=3)
    for n in range(8):
        write(conn, n)
    now[0], went = MONDAY.replace(hour=21), {}
    for _ in range(900):
        conn_ = db.connect()  # a new program each time, as after a restart of the Mac
        before = len(post.all())
        now[0] += timedelta(seconds=sender.Run(conn_, opener=opener, sleep=lambda s: None, gap=lambda: 300).step() or 60, minutes=3)
        conn_.close()
        went[clock.today()] = went.get(clock.today(), 0) + len(post.all()) - before
    assert [n for n in went.values() if n] == [3, 3, 2] and len({m["To"] for m in post.all()}) == 8
    days = db.rows(conn, "SELECT day, account, count(*) AS n FROM mail GROUP BY day, account")
    assert which == "all" or all(d["n"] <= (2 if d["account"] == ONE else 1) for d in days)


def test_a_lower_limit_counts_at_once_also_for_what_went_out_before(conn, run, post, now):
    for n in range(6):
        write(conn, n)
    while len(post.all()) < 3:
        now[0] += timedelta(seconds=run.step() or 60)
    accounts(1, 1)
    turns(run, now)
    assert len(post.all()) == 3
    accounts(9, 9, daily_total=3)
    turns(run, now)
    assert len(post.all()) == 3


def test_an_email_that_maybe_left_uses_both_limits_also_after_a_restart(conn, run, post, now, opener):
    accounts(1, 1, daily_total=2)
    write(conn, 1)
    post.lose = post.hide = True
    run.step(), run.step()
    post.lose = post.hide = False
    approval.resume(conn)
    for n in (2, 3, 4):
        write(conn, n)
    turns(sender.Run(conn, opener=opener, sleep=lambda s: None, gap=lambda: 300), now)
    assert rows(conn)[0]["state"] == "unproven" and len(post.all()) == 1
    assert sender.overview(conn)["today"] == 2 and [a["sent"] for a in sender.overview(conn)["accounts"]] == [1, 1]


# Stops


def test_the_gap_stays_after_stop_open_and_a_new_start(conn, run, post, now, opener):
    write(conn, 1), write(conn, 2)
    run.step()
    approval.pause(conn, "You pressed stop.")
    now[0] += timedelta(seconds=60)
    assert run.step() is None
    approval.resume(conn)
    again = sender.Run(conn, opener=opener, sleep=lambda s: None, gap=lambda: 300)
    while len(post.all()) == 1:
        wait = again.step()
        now[0] += timedelta(seconds=wait if len(post.all()) == 1 else 0)
    first, second = (datetime.fromisoformat(r["at"]) for r in rows(conn))
    assert (second - first).total_seconds() == 300


def test_a_pause_blocks_until_you_open_it(conn, run, post, now):
    write(conn, 1)
    approval.pause(conn, "You pressed stop.")
    assert run.step() is None and not post.all() and sender.overview(conn)["stopped"] == "You pressed stop."
    with pytest.raises(ValueError, match="stopped"):
        sender.start(conn, runner=None)
    approval.resume(conn)
    run.step()
    assert len(post.all()) == 1


@pytest.mark.parametrize("command, answer", [
    ("AUTH", (534, b"5.7.9 Please log in with your web browser")), ("MAIL", (421, b"4.7.0 Try again later")),
    ("DATA", (550, b"5.4.5 Daily user sending limit exceeded")), ("RCPT", (550, b"5.7.1 Blocked")),
])  # fmt: skip
def test_a_warning_of_gmail_stops_everything(conn, run, post, now, command, answer):
    a, b = write(conn, 1), write(conn, 2)
    post.answer[command] = answer
    assert run.step() is None and not post.all()
    assert answer[1].decode() in approval.paused(conn) and rows(conn)[0]["state"] == "refused"
    post.answer.clear()
    now[0] += timedelta(hours=1)
    assert run.step() is None and status(conn, a) == status(conn, b) == "approved", "only you open it"
    approval.resume(conn)
    go(run, now)
    assert status(conn, a) == status(conn, b) == "sent" and len(rows(conn)) == len(post.all()) == 2


def test_one_email_that_comes_back_stops_all_and_its_address_until_you_open_it(conn, run, post, now, opener):
    ids = [write(conn, n) for n in range(4)]
    more = write(conn, 0, yes=False, kind="followup", parent_id=ids[0])
    run.step()
    first = rows(conn)[0]
    post.inbox[first["account"]].append(bounce(first["recipient"]))
    now[0] += timedelta(minutes=6)
    assert run.step() is None and len(post.all()) == 1 and rows(conn)[0]["state"] == "bounced"
    why = approval.paused(conn)
    assert why == f"The email to {to(0)} came back. This address does not work, so the app does not use it again. Look at the address first. Then press Open email again."
    b = db.one(conn, "SELECT * FROM brands WHERE domain='shop0.example.com'")
    assert (b["status"], b["contact_email"]) == ("good", "") and "came back" in b["scout_say"] and status(conn, more) == "blocked"
    now[0] += timedelta(days=1)
    again = sender.Run(conn, opener=opener, sleep=lambda s: None, gap=lambda: 300)
    assert again.step() is None and len(post.all()) == 1, "a new day and a new start do not open it"
    assert why in Page().get("/sender").text and sender.overview(conn)["counts"]["bounced"] == 0
    approval.resume(conn)
    post.inbox[first["account"]].append(bounce(first["recipient"]))  # some servers report it two times
    while len(post.all()) < 2:
        now[0] += timedelta(seconds=again.step())
    assert not approval.paused(conn), "the same one does not stop it again"
    second = rows(conn)[1]
    post.inbox[second["account"]].append(bounce(second["recipient"]))
    now[0] += timedelta(minutes=6)
    assert again.step() is None and len(post.all()) == 2 and f"The email to {second['recipient']} came back." in approval.paused(conn), "a new one does"


def test_two_that_come_back_at_once_are_both_named(conn, run, post, now):
    ids = [write(conn, n) for n in range(5)]
    while len(post.all()) < 4:
        now[0] += timedelta(seconds=run.step())
    for r in rows(conn)[:2]:
        post.inbox[r["account"]].append(bounce(r["recipient"]))
    now[0] += timedelta(minutes=6)
    assert run.step() is None and len(post.all()) == 4
    why = approval.paused(conn)
    assert "2 emails came back" in why and to(0) in why and to(1) in why and why.endswith("Then press Open email again.")
    assert [status(conn, i) for i in ids] == ["sent"] * 4 + ["approved"]
    long = sender._came_back([f"{'x' * 90}{n}@shop.example.com" for n in range(120)])
    assert len(long) <= 300 and "and 118 more" in long and long.endswith("Then press Open email again."), "the stop keeps 300 letters"


def test_a_follow_up_that_comes_back_leaves_the_proof_of_the_first_email(conn, run, post, now):
    first = write(conn, 1)
    go(run, now)
    now[0] = MONDAY + timedelta(days=4)
    follow(conn, first)
    run.step()
    post.inbox[rows(conn)[1]["account"]].append(bounce(to(1)))
    now[0] += timedelta(minutes=6)
    assert run.step() is None and [r["state"] for r in rows(conn)] == ["proven", "bounced"] and "The email to" in approval.paused(conn)


def test_a_report_about_an_email_that_the_app_does_not_know_stops_all_too(conn, run, post, now):
    write(conn, 1), write(conn, 2)
    run.step()
    one = rows(conn)[0]
    post.inbox[one["account"]].append(bounce("somebody@else.example.com"))
    now[0] += timedelta(minutes=6)
    assert run.step() is None and len(post.all()) == 1 and "the app does not know which one" in approval.paused(conn)
    assert rows(conn)[0]["state"] == "proven" and not db.scalar(conn, "SELECT count(*) FROM brands WHERE status='stopped'")
    approval.resume(conn)
    forwarded = bounce("old@else.example.com").replace(b"X-Failed-Recipients: old@else.example.com\r\n", b"").replace(
        b"Action: failed", b"Original-Recipient: rfc822; " + one["recipient"].encode() + b"\r\nAction: failed")  # fmt: skip
    post.inbox[one["account"]].append(forwarded)
    now[0] += timedelta(minutes=6)
    assert run.step() is None and rows(conn)[0]["state"] == "bounced" and f"The email to {one['recipient']} came back." in approval.paused(conn)


def test_an_address_that_is_refused_at_the_sending_stops_all_too(conn, run, post, now):
    i, other = write(conn, 1), write(conn, 2)
    post.answer["RCPT"] = (550, b"5.1.1 No such user")
    run.step()
    assert f"The email to {to(1)} came back." in approval.paused(conn), "the stop is there before the next turn"
    post.answer.clear()
    turns(run, now, 5)
    assert not post.all() and [r["state"] for r in rows(conn)] == ["bounced"] and (status(conn, i), status(conn, other)) == ("blocked", "approved")
    approval.resume(conn)
    go(run, now)
    assert [r["state"] for r in rows(conn)] == ["bounced", "proven"] and not approval.paused(conn)


@pytest.mark.parametrize("mail", [
    ALERT, bounce(to(1), "550 5.7.1 This message is likely unsolicited mail"),
    bounce(to(1), "421 4.7.28 unusual rate").replace(b"Action: failed", b"Action: delayed"),
    re.sub(rb"Diagnostic-Code: .*\r\n", b"", bounce(to(1))).replace(b"Address not found", b"You have reached a limit for sending mail."),
])  # fmt: skip
def test_a_warning_in_the_inbox_stops_all_and_blames_no_brand(conn, run, post, now, mail):
    write(conn, 1)
    run.step()
    post.inbox[rows(conn)[0]["account"]].append(mail)
    write(conn, 2)
    now[0] += timedelta(minutes=6)
    assert run.step() is None and len(rows(conn)) == 1 and approval.paused(conn)
    assert not db.scalar(conn, "SELECT count(*) FROM brands WHERE status='stopped'")


def letter(who, subject, text, kind="plain"):
    return f"From: {who}\r\nTo: {ONE}\r\nSubject: {subject}\r\nContent-Type: text/{kind}; charset=utf-8\r\n\r\n{text}\r\n".encode()


SORRY = f"<{to(1)}>:\r\nSorry, no mailbox here by that name. (#5.1.1)\r\n\r\n--- Below this line is a copy of the message.\r\nOur batches are limited."
SORRY_HTML = f"<style>p {{display: block}}</style><p>Sorry, this mailbox is not there: <b>&lt;{to(1).upper()}&gt;</b></p>"


@pytest.mark.parametrize("mail", [
    letter("MAILER-DAEMON@mx.shop1.example.com", "failure notice", SORRY),
    letter("MAILER-DAEMON@mx.shop1.example.com", "failure notice", SORRY_HTML, "html"),
    letter("Postmaster <postmaster@shop1.example.com>", "Undeliverable: Mira, lamp 1", SORRY_HTML, "html"),
    letter("postmaster@shop1.example.com", "Mail delivery failed: returning message to sender", SORRY),
    bounce(to(1)).replace(b"Address not found", b"Address not found. You do not need to resend."),
])  # fmt: skip
def test_an_email_that_comes_back_without_a_report_stops_all_too(conn, run, post, now, mail):
    i, more = write(conn, 1), write(conn, 2)
    run.step()
    post.inbox[rows(conn)[0]["account"]].append(mail)
    now[0] += timedelta(minutes=6)
    assert run.step() is None and len(post.all()) == 1 and f"The email to {to(1)} came back." in approval.paused(conn)
    assert rows(conn)[0]["state"] == "bounced" and (status(conn, i), status(conn, more)) == ("sent", "approved")
    assert tuple(db.one(conn, "SELECT status, contact_email FROM brands WHERE domain='shop1.example.com'")) == ("good", "")
    approval.resume(conn)
    post.inbox[rows(conn)[0]["account"]].append(mail)
    now[0] += timedelta(minutes=6)
    run.step()
    assert not approval.paused(conn) and len(post.all()) == 2, "the same one does not stop it again"


@pytest.mark.parametrize(("mail", "why"), [
    (letter("MAILER-DAEMON@mx.example.com", "failure notice", "Sorry, no mailbox here by that name."), "the app does not know which one"),
    (letter("MAILER-DAEMON@mx.example.com", "failure notice", f"<ada.{to(1)}>: no such user"), "the app does not know which one"),
    (letter("MAILER-DAEMON@mx.example.com", "failure notice", f"<{to(1)}>: 554 blocked, this looks like spam"), "was refused: failure notice"),
    (letter("postmaster@big.example.com", "Your message was rejected", "It was blocked by our spam filter."), "was refused: Your message was rejected"),
])  # fmt: skip
def test_a_notice_without_a_known_address_or_with_a_warning_blames_no_brand(conn, run, post, now, mail, why):
    write(conn, 1), write(conn, 2)
    run.step()
    post.inbox[rows(conn)[0]["account"]].append(mail)
    now[0] += timedelta(minutes=6)
    assert run.step() is None and len(post.all()) == 1 and why in approval.paused(conn)
    assert not db.scalar(conn, "SELECT count(*) FROM brands WHERE status='stopped'")


QUOTED = f"\r\n\r\nOn Monday Robin wrote to {to(1)}:\r\n> Can we do a call? If this comes back, delivery failed."


@pytest.mark.parametrize("mail", [
    letter("Tom <postmaster@shop1.example.com>", "Re: lamp", "Our time is limited this week, but I like it." + QUOTED),
    letter("Tom <postmaster@shop1.example.com>", "Re: Delivery failed, and then?", "We had to block one day. Tell me more." + QUOTED),
    letter(f"Mira Sample <{to(1)}>", "Re: Mira, lamp 1", "Yes, our rate is fine. Tell me more." + QUOTED),
    letter(f"Mira Sample <{to(1)}>", "Automatic reply: Mira, lamp 1", "I am out of office and look into my mail at a limited rate." + QUOTED),
    letter("postmaster@shop1.example.com", "Out of office", "I am not here until Monday." + QUOTED),
    letter("MAILER-DAEMON@mx.shop1.example.com", "Delayed Mail (still being retried)", f"<{to(1)}>: no answer yet. You do not need to resend. It will be retried for 5 days."),
])  # fmt: skip
def test_an_answer_an_out_of_office_and_a_late_email_stop_nothing(conn, run, post, now, mail):
    write(conn, 1), write(conn, 2)
    run.step()
    post.inbox[rows(conn)[0]["account"]].append(mail)
    now[0] += timedelta(minutes=6)
    run.step()
    assert not approval.paused(conn) and [r["state"] for r in rows(conn)] == ["proven", "proven"]
    assert not db.scalar(conn, "SELECT count(*) FROM brands WHERE status='stopped'")


@pytest.mark.parametrize("many", [1, 2, 4])
def test_a_warning_in_the_same_look_keeps_the_address_that_came_back(conn, run, post, now, many):
    for n in range(5):
        write(conn, n)
    while len(post.all()) < 4:
        now[0] += timedelta(seconds=run.step())
    for r in rows(conn)[:many]:
        post.inbox[r["account"]].append(bounce(r["recipient"]))
    post.inbox[TWO].append(ALERT.replace(b"Security alert", b"Security alert " * 20))
    now[0] += timedelta(minutes=6)
    assert run.step() is None
    why = approval.paused(conn)
    assert why.startswith("The Sender stopped by itself. Google wrote to") and len(why) <= 300 and to(0) in why
    assert ("so this address is not used again." if many == 1 else f"Also, {many} emails came back:") in why and why.endswith("not used again.")


def test_many_reports_are_all_read(run, post, opener):
    post.inbox[ONE] = [ALERT] * (sender.MOST_NEWS + 5)
    box = opener(ONE)
    place, first = box.news("7:0")
    place, second = box.news(place)
    assert (len(first), len(second), place) == (50, 5, "7:55") and box.news(place) == ("7:55", [])


# Never twice, and never called proven without proof


def test_a_lost_connection_is_looked_up_and_not_sent_again(conn, run, post, now):
    i = write(conn, 1)
    post.lose = True
    run.step()
    assert rows(conn)[0]["state"] == "trying"
    go(run, now)
    assert rows(conn)[0]["state"] == "proven" and status(conn, i) == "sent" and len(post.all()) == 1


def test_a_lost_email_without_proof_is_never_sent_again(conn, run, post, now):
    i = write(conn, 1)
    post.lose = post.hide = True
    run.step()
    assert run.step() is None and rows(conn)[0]["state"] == "unproven" and approval.paused(conn)
    post.lose = post.hide = False
    approval.resume(conn)
    go(run, now)
    assert not post.all() and len(rows(conn)) == 1 and i in sender.tried(conn) and sender.waiting(conn) == []
    with pytest.raises(approval.Refused):
        approval.move(conn, i, "ready")
    now[0] = MONDAY + timedelta(days=1)  # even a new yes that went around all of this changes nothing
    conn.execute("UPDATE drafts SET status='ready' WHERE id=?", (i,))
    say_yes(conn, i)
    run.step()
    assert not post.all() and "not sent a second time" in says(conn)


def test_taken_by_gmail_but_not_in_sent_gets_its_proof_later(conn, run, post, now, monkeypatch):
    i = write(conn, 1)
    with monkeypatch.context() as slow:
        slow.setattr(sender.Gmail, "in_sent", lambda self, m: False)
        assert run.step() is None
    assert status(conn, i) == "sent" and sender.overview(conn)["counts"]["unproven"] == 1 and approval.paused(conn)
    approval.resume(conn)
    now[0] += timedelta(minutes=10)
    run.step()
    assert rows(conn)[0]["state"] == "proven" and len(post.all()) == 1


@pytest.mark.parametrize("left", [True, False])
def test_a_crash_leaves_a_row_that_is_only_looked_up(conn, run, post, now, monkeypatch, opener, left):
    i = write(conn, 1)
    real = sender.Gmail.send

    def crash(self, message):
        assert rows(conn)[0]["state"] == "trying", "the row is there before the email leaves"
        if left:
            real(self, message)
        raise KeyboardInterrupt

    with monkeypatch.context() as broken:
        broken.setattr(sender.Gmail, "send", crash)
        with pytest.raises(KeyboardInterrupt):
            run.step()
    assert rows(conn)[0]["state"] == "trying" and sender.waiting(conn) == []
    started = []
    assert sender.start(conn, runner=lambda *a, **k: started.append(a)) and started, "it starts to look it up"
    after = sender.Run(conn, opener=opener, sleep=lambda s: None)
    turns(after, now, 5)
    assert len(post.all()) == int(left) and rows(conn)[0]["state"] == ("proven" if left else "unproven")
    assert status(conn, i) == ("sent" if left else "approved")


def test_no_connection_leaves_the_email_for_later(conn, run, post, now):
    write(conn, 1)
    run.close()
    post.offline = True
    assert run.step() == sender.OFFLINE_WAIT and not rows(conn) and not approval.paused(conn)
    post.offline = False
    go(run, now)
    assert rows(conn)[0]["state"] == "proven"


def test_the_connection_that_fails_at_the_sending_leaves_no_row(conn, run):
    write(conn, 1)
    for a in (ONE, TWO):
        run.box(a)._smtp = lambda: (_ for _ in ()).throw(OSError())
    assert run.step() == sender.OFFLINE_WAIT and not rows(conn) and len(sender.waiting(conn)) == 1


@pytest.mark.parametrize("address", [to(1), "MIRA@shop1.example.com", "mira+shop@shop1.example.com"])
def test_the_same_person_never_gets_two_first_emails(conn, run, post, now, address):
    write(conn, 1), write(conn, 2, to_email=address)
    go(run, now)
    assert [m["To"] for m in post.all()] == [to(1)] and "not sent a second time" in says(conn)


def test_somebody_who_is_in_a_sent_folder_already_gets_no_first_email(conn, run, post, now):
    post.sent[TWO].append(sender.build("Robin", TWO, to(1), "older", "by hand"))
    write(conn, 1)
    go(run, now)
    assert not rows(conn) and "in your Sent folder already" in says(conn)


def test_a_person_who_wrote_before_is_left_to_you(conn, run, post, now):
    post.heard.add(to(1))
    write(conn, 1), write(conn, 2)
    go(run, now)
    assert [m["To"] for m in post.all()] == [to(2)] and "wrote to you before" in says(conn)


# Follow-ups


def follow(conn, first, n=1, **extra):
    return write(conn, n, kind="followup", parent_id=first, subject=f"Re: Mira, lamp {n}", **extra)


def test_a_follow_up_joins_the_thread_from_the_same_account(conn, run, post, now):
    firsts = [write(conn, n) for n in (1, 2)]
    go(run, now)
    made = {r["draft_id"]: r for r in rows(conn)}
    assert made[firsts[0]]["account"] != made[firsts[1]]["account"]
    now[0] = MONDAY + timedelta(days=4)
    for n, first in enumerate(firsts, 1):
        later = follow(conn, first, n)
        go(run, now)
        assert status(conn, later) == "sent" and rows(conn)[-1]["account"] == made[first]["account"]
        m = post.sent[made[first]["account"]][-1]
        assert m["In-Reply-To"] == m["References"] == made[first]["message_id"] and m["To"] == to(n)


def test_a_follow_up_is_held_after_a_reply(conn, run, post, now):
    a, b = write(conn, 1), write(conn, 2)
    go(run, now)
    now[0] = MONDAY + timedelta(days=4)
    follow(conn, a, 1), follow(conn, b, 2)
    post.heard.add(to(1))
    conn.execute("INSERT INTO replies(brand_id,text,created_at) SELECT brand_id,'Hello','2030-01-10' FROM drafts WHERE id=?", (b,))
    turns(run, now, 5)
    assert len(rows(conn)) == 2 and "wrote to you before" in says(conn) and "wrote back" in says(conn)


def test_a_follow_up_needs_a_proven_first_email_to_the_same_person(conn, run, post, now):
    first = write(conn, 1, yes=False)
    follow(conn, first)
    run.step()
    assert not post.all() and "not proven" in says(conn)
    done = write(conn, 2)
    go(run, now)
    now[0] = MONDAY + timedelta(days=4)
    follow(conn, done, 2, to_email="other@shop2.example.com")
    run.step()
    assert len(post.all()) == 1 and "another address" in says(conn)


def test_a_follow_up_waits_while_its_account_is_off(conn, run, post, now):
    first = write(conn, 1)
    go(run, now)
    one = rows(conn)[0]["account"] == ONE
    now[0] = MONDAY + timedelta(days=4)
    follow(conn, first)
    accounts(0 if one else 5, 5 if one else 0)
    run.step()
    assert len(rows(conn)) == 1 and "is off now" in says(conn)
    accounts(5, 5)
    run.step()
    assert len(rows(conn)) == 2 and sender.overview(conn)["counts"]["held"] == 0


def test_two_late_follow_ups_do_not_go_on_one_day(conn, run, post, now):
    first = write(conn, 1)
    go(run, now)
    now[0] = MONDAY + timedelta(days=12)
    follow(conn, first), follow(conn, first, body=BODY + "\n")
    turns(run, now, 20)
    assert len(rows(conn)) == 2
    now[0] = MONDAY + timedelta(days=13)
    turns(run, now, 3)
    assert len(rows(conn)) == 3


# Accounts, passwords and starting


def test_only_an_app_password_is_taken_and_it_goes_to_the_keychain_only(conn, run, home):
    for bad in ("", "my normal password 1", "short", SECRET + "a", "abcdabcdabcdabc1"):
        with pytest.raises(keys.KeyRefused) as said:
            sender.save_password(ONE, bad)
        assert not bad or bad not in str(said.value)
    with pytest.raises(keys.KeyRefused, match="not on the list"):
        sender.save_password("other@example.com", SECRET)
    sender.save_password(ONE, "ABCD abcd abcd abcd")
    assert keys._find(keys.PREFIX + "gmail-" + ONE) == SECRET and sender.overview(conn)["accounts"][0]["test"] is None
    write(conn, 1)
    run.step()
    assert SECRET not in str(sender.overview(conn)) and SECRET not in "\n".join(conn.iterdump())
    assert not any(SECRET.encode() in p.read_bytes() for p in home.rglob("*") if p.is_file())


def test_a_wrong_password_does_not_make_an_account_ready(conn, run, post, opener):
    post.answer["AUTH"] = (535, b"5.7.8 Username and Password not accepted")
    done = sender.test_account(ONE, conn=conn, opener=opener, sleep=lambda s: None)
    assert not done["ok"] and "refused the sign in" in done["say"] and ONE not in sender.reading(conn)


def test_no_connection_does_not_undo_a_good_test(conn, run, post, opener):
    post.offline = True
    test = lambda: sender.test_account(ONE, conn=conn, opener=opener, sleep=lambda s: None)
    assert "no connection" in test()["say"] and ONE in sender.reading(conn)
    sender.save_password(ONE, SECRET)
    assert not test()["ok"] and ONE not in sender.reading(conn), "a new password has no good test yet"


@pytest.mark.parametrize("lost", ["failed", "no password"])
def test_nothing_goes_out_while_an_account_that_worked_cannot_be_read(conn, run, post, monkeypatch, lost):
    accounts(0, 5)
    write(conn, 1)
    if lost == "failed":
        conn.execute("UPDATE test SET ok=0 WHERE account=?", (ONE,))
    else:
        real = keys._find
        monkeypatch.setattr(keys, "_find", lambda s: None if s.endswith(ONE) else real(s))
    assert run.step() == sender.OFFLINE_WAIT and not post.all() and ONE in db.note(conn, "problem")
    with pytest.raises(ValueError, match="no email goes out"):
        sender.start(conn, runner=None)


def test_an_account_that_is_off_is_still_read(conn, run, post, now, monkeypatch):
    accounts(0, 5)
    write(conn, 1), write(conn, 2)
    monkeypatch.setattr(sender.Gmail, "heard_from", lambda self, a: self.address == ONE and a == to(1))
    go(run, now)
    assert [m["To"] for m in post.sent[TWO]] == [to(2)] and not post.sent[ONE]


def test_start_is_its_own_program_and_only_one(conn, run, home, monkeypatch):
    calls = []
    runner = lambda command, **kw: calls.append((command, kw))
    assert sender.start(conn, runner=runner) is False, "nothing waits"
    write(conn, 1)
    assert sender.start(conn, runner=runner) is True
    command, how = calls[0]
    assert command[1:] == ["-m", "brain.sender"] and how["start_new_session"] and how["env"]["BRAIN_HOME"] == str(home)
    assert (home / "logs" / "sender.log").exists()
    with sender._only_one() as mine:
        assert mine and sender.running() and sender.start(conn, runner=runner) is False
        assert sender.main() == 0, "a second program ends at once"
    assert not sender.running() and len(calls) == 1


def test_it_says_what_is_missing(conn, home):
    def why():
        sender.go_on(conn)
        with pytest.raises(ValueError) as said:
            sender.start(conn, runner=None)
        assert sender.overview(conn)["problem"] == str(said.value)
        return str(said.value)

    assert "Set up is not finished" in why()
    settings(accounts=[])
    assert "no Gmail account yet" in why()
    settings()
    assert "Press Test" in why() or "press Test" in why()
    paths.settings().write_text("{")
    assert "settings.json" in why()


def test_broken_settings_stop_the_sending(conn, run, post):
    write(conn, 1)
    paths.settings().write_text("{")
    assert run.step() == sender.OFFLINE_WAIT and not post.all() and "settings.json" in db.note(conn, "problem")


def test_when_every_account_is_off_it_says_so(conn, run):
    accounts(0, 0)
    with pytest.raises(ValueError, match="is off"):
        sender.start(conn, runner=None)


def test_the_switch_for_no_sending(conn, run, post, opener, monkeypatch):
    write(conn, 1)
    monkeypatch.setenv("BRAIN_NO_SEND", "1")
    before = post.opened
    with pytest.raises(ValueError, match="switched off"):
        sender.start(conn, runner=None)
    done = sender.test_account(ONE, conn=conn, opener=opener)
    assert not done["ok"] and "switched off" in done["say"]
    with pytest.raises(sender.Offline, match="switched off"):
        opener(ONE).send(sender.build("Robin", ONE, ONE, "a", "b"))
    assert run.step() is None and sender.main() == 0 and post.opened == before and not post.all() and not rows(conn)


def test_a_busy_database_does_not_end_the_day(conn, run, monkeypatch):
    monkeypatch.setattr(run, "_step", lambda: (_ for _ in ()).throw(sender.sqlite3.OperationalError("database is locked")))
    assert run.step() == sender.QUIET_WAIT and not approval.paused(conn)


def test_the_real_way_to_gmail_checks_its_certificate(monkeypatch):
    seen = {}
    monkeypatch.setattr(smtplib, "SMTP_SSL", lambda host, port, **k: seen.update({(host, port): k["context"]}))
    monkeypatch.setattr(imaplib, "IMAP4_SSL", lambda host, port, **k: seen.update({(host, port): k["ssl_context"]}))
    box = sender.Gmail(ONE, SECRET)
    box._smtp(), box._reader()
    assert set(seen) == {("smtp.gmail.com", 465), ("imap.gmail.com", 993)}
    assert all(c.check_hostname and c.verify_mode for c in seen.values())


def test_a_hidden_folder_is_said_plainly(run, opener, monkeypatch):
    monkeypatch.setattr(Imap, "list", lambda self: ("OK", [b'(\\Sent) "/" "S"']))
    with pytest.raises(sender.Warned, match="Show in IMAP"):
        opener(ONE).heard_from(to(1))


@pytest.mark.parametrize(("state", "after"), [("trying", "approved"), ("refused", "blocked")])
def test_the_list_leaves_an_email_alone_that_is_on_its_way(conn, draft, brand, state, after):
    approval.approve(conn, draft, approval.mark(db.one(conn, "SELECT * FROM drafts")))
    sender.setup(conn)
    conn.execute("INSERT INTO mail(draft_id,approved_at,brand,recipient,account,message_id,subject,state,day,at)"
                 " VALUES (?,'x','Clay','m@x.example.com',?,'<1>','s',?,'2030-01-01','x')", (draft, ONE, state))  # fmt: skip
    exclusions.add(brand="Clay & Moon")
    exclusions.sync(conn)
    assert db.scalar(conn, "SELECT status FROM drafts") == after
    assert db.scalar(conn, "SELECT status FROM brands") == "stopped" and approval.good(conn, draft)  # it can never go again


@pytest.mark.parametrize("words, why", [("Tell me more.", "wrote back"), ("No thanks, stop.", "")])
def test_a_reply_during_a_failed_send_stops_the_first_email(conn, run, post, now, monkeypatch, words, why):
    i = write(conn, 1)

    def fails(self, message):
        auditor.add_reply(conn, db.scalar(conn, "SELECT brand_id FROM drafts WHERE id=?", i), words)
        raise sender.Offline

    with monkeypatch.context() as broken:
        broken.setattr(sender.Gmail, "send", fails)
        assert run.step() == sender.OFFLINE_WAIT and not rows(conn)
    turns(run, now, 10)
    assert not post.all() and why in says(conn) and approval.problem(conn, i)


# The exact letters


def wire(m):
    """The bytes as smtplib writes them, read by two readers."""
    out = io.BytesIO()
    email.generator.BytesGenerator(out).flatten(m, linesep="\r\n")
    raw = out.getvalue()
    assert all(len(line) < 1000 for line in raw.split(b"\r\n"))
    old = email.message_from_bytes(raw)["Subject"]
    return email.message_from_bytes(raw, policy=email.policy.default), str(email.header.make_header(email.header.decode_header(old)))


GERMAN = "Gr\u00fc\u00dfe die aus machen f\u00fcr gr\u00f6\u00dfer eine und Stra\u00dfe erz\u00e4hlen:"
HINDI = "\u092e\u093f\u091f\u094d\u091f\u0940 \u0915\u093e \u0926\u0940\u092f\u093e"


@pytest.mark.parametrize("subject", [
    GERMAN, "Re: " + GERMAN, " ".join([HINDI] * 5), "Mira\u2019s \u201clamp\u201d at night, and one more small idea for the shop window",
    "=?utf-8?q?hi?=", "A =?utf-8?q?hi?= B", "Two  spaces", " at the ends ", "a" * 80, "\U0001f56f" * 60, "Mira: lamp; <one> \"two\", (three)",
])  # fmt: skip
def test_the_subject_that_arrives_is_the_approved_one(subject):
    back, other = wire(sender.build("Robin", ONE, to(1), subject, BODY))
    assert back["Subject"] == subject == other and not back["Subject"].defects


def test_many_subjects_and_texts_arrive_letter_by_letter():
    pick = random.Random(1)
    words = f"{GERMAN} {HINDI} caf\u00e9 \u201cthe lamp\u201d at night, for small shops =?x?= \U0001f56f a.b x@y".split()
    for _ in range(400):
        subject = " ".join(pick.choices(words, k=pick.randint(4, 14)))
        text = "\n".join(" ".join(pick.choices(words, k=pick.randint(0, 30))) for _ in range(5)) + "\nEnd"
        back, other = wire(sender.build("Robin", ONE, to(1), subject, text))
        assert back["Subject"] == subject == other
        assert back.get_content().replace("\r\n", "\n") == text + "\n"


@pytest.mark.parametrize("part", ["subject", "body"])
def test_an_email_that_would_change_on_its_way_is_held(conn, run, post, monkeypatch, part):
    i = write(conn, 1, subject=GERMAN)
    if part == "subject":
        monkeypatch.setattr(sender._Subject, "fold", lambda self, *, policy: "Subject: Almost the same" + policy.linesep)
    else:
        real = EmailMessage.set_content
        monkeypatch.setattr(EmailMessage, "set_content", lambda self, text: real(self, text + " "))
    run.step()
    assert not post.all() and not rows(conn) and status(conn, i) == "approved" and "cannot be made into an email" in says(conn)


# An account that is shut


@pytest.mark.parametrize("off", ["before", "after"])
def test_a_shut_account_does_not_stop_the_others_for_ever(conn, run, post, now, opener, monkeypatch, off):
    accounts(5, 0)
    lost = write(conn, 1)
    post.lose = post.hide = True
    run.step()
    assert rows(conn)[0]["state"] == "trying"
    post.lose = post.hide = False
    asked = []

    def login(self, *_):
        if self.account == ONE:
            asked.append(1)
            raise imaplib.IMAP4.error(b"[AUTHENTICATIONFAILED] Invalid credentials (Failure)")

    monkeypatch.setattr(Imap, "login", login)
    run.close()
    if off == "before":
        settings(accounts=[{"address": TWO, "daily_limit": 5}])
    assert run.step() is None and rows(conn)[0]["state"] == "unproven"
    assert ONE in approval.paused(conn) and "not sent again" in approval.paused(conn)
    settings(accounts=[{"address": TWO, "daily_limit": 5}])
    other = write(conn, 2)
    approval.resume(conn)
    asked.clear()
    go(sender.Run(conn, opener=opener, sleep=lambda s: None, gap=lambda: 300), now)
    assert not approval.paused(conn) and status(conn, other) == "sent" and [m["To"] for m in post.all()] == [to(2)]
    assert len(asked) == 1, "it is not asked again and again"
    assert rows(conn)[0]["state"] == "unproven" and lost in sender.tried(conn)


def test_an_account_on_the_list_that_is_shut_still_stops_all_email(conn, run, post, now, monkeypatch):
    """An answer may lie in its inbox. The message names the account and the way out."""
    write(conn, 1)
    now[0] += timedelta(minutes=10)
    run.close()
    monkeypatch.setattr(Imap, "login", lambda self, *_: (_ for _ in ()).throw(imaplib.IMAP4.error(b"no")))
    assert run.step() is None and not post.all()
    assert "refused the sign in of" in approval.paused(conn) and "take this account off" in approval.paused(conn)


def test_a_missing_password_keeps_the_open_email_for_later(conn, run, post, now, monkeypatch):
    write(conn, 1)
    post.lose = True
    run.step()
    account = rows(conn)[0]["account"]
    with monkeypatch.context() as locked:
        locked.setattr(keys, "_find", lambda s: None)
        again = sender.Run(conn, opener=sender.open_box, sleep=lambda s: None)
        assert again.step() is None and rows(conn)[0]["state"] == "trying" and account in approval.paused(conn)
    approval.resume(conn)
    run.step()
    assert rows(conn)[0]["state"] == "proven"


def test_a_line_that_starts_with_from_can_be_sent(conn, run, post):
    for n, text in enumerate(("From what I read, the lamp is made by hand.", "From your caf\u00e9 I saw the lamp."), 1):
        back, _ = wire(sender.build("Robin", ONE, to(n), "The lamp", f"Hi Mira,\n\n{text}\n\nRobin"))
        assert back.get_content().replace("\r\n", "\n") == f"Hi Mira,\n\n{text}\n\nRobin\n"


class Crash(BaseException):
    """The program ends at this moment, however it ends."""


@pytest.mark.parametrize("seed", [1, 2, 12, 28, 29, 44])  # the last four fail when the check for an answer is gone
def test_nothing_goes_out_twice_or_after_a_stop_in_any_order(conn, me, run, post, now, opener, monkeypatch, seed):
    """Answers, stops, deletes, new words, crashes and broken lines in any order, also while an email is on its way."""
    pick, shut, late = random.Random(seed), set(), []
    accounts(50, 50, daily_total=100, followup_days=[2, 4])
    people = {n: write(conn, n) for n in range(1, 7)}
    brand = {n: db.scalar(conn, "SELECT brand_id FROM drafts WHERE id=?", i) for n, i in people.items()}

    def act(n=0, what=""):
        n = n or pick.choice(list(brand))
        what = what or pick.choice(["reply", "stop", "list", "forget", "edit", "back", "pause"] + ["yes"] * 25)
        try:
            if what == "reply":
                auditor.add_reply(conn, brand[n], "No, thank you.")
            elif what == "stop":
                scout.decide(conn, brand[n], "stopped")
            elif what == "list":
                exclusions.add(email=to(n))
            elif what == "forget":
                scout.forget_person(conn, brand[n])
            elif what == "pause":
                approval.pause(conn, "Test")
            for d in db.rows(conn, "SELECT id FROM drafts WHERE brand_id=? AND status<>'sent'", brand[n]):
                if what == "edit":
                    approval.edit(conn, d["id"], f"New words {pick.random()}", BODY)
                elif what == "back":
                    approval.move(conn, d["id"], "ready")
                if what in ("yes", "edit", "back"):
                    say_yes(conn, d["id"])
        except ValueError:
            return
        if what in ("reply", "stop", "list"):
            shut.add(to(n))

    real = Smtp.send_message

    def send(self, message, from_addr, to_addrs):
        assert to_addrs[0] not in shut, "an email went to somebody who said no"
        how = pick.random()
        if how < 0.1:
            raise Crash
        if how < 0.2:
            if pick.random() < 0.5:  # they answer, or you stop them, while Gmail says no
                act(next(n for n in brand if to(n) == to_addrs[0]), pick.choice(["reply", "stop", "list"]))
            raise smtplib.SMTPRecipientsRefused({to_addrs[0]: (450, b"4.2.1 try later")})
        real(self, message, from_addr, to_addrs)
        late.append(message["Subject"])
        if pick.random() < 0.3:
            act()  # you press a button while the email is on its way
        if how < 0.3:
            raise Crash
        if how < 0.4:
            raise smtplib.SMTPServerDisconnected("gone")

    monkeypatch.setattr(Smtp, "send_message", send)
    for _ in range(300):
        if pick.random() < 0.25:
            act()
        if pick.random() < 0.3:
            approval.resume(conn)
            writer.write_followups(conn)
        if pick.random() < 0.1:
            now[0] += timedelta(hours=pick.choice([3, 24, 48]))
        try:
            now[0] += timedelta(seconds=run.step() or 60)
        except Crash:
            assert not conn.in_transaction
            run = sender.Run(conn, opener=opener, sleep=lambda s: None, gap=lambda: 300)
    got = [(m["To"], bool(m["In-Reply-To"])) for m in post.all()]
    firsts = [who for who, answers in got if not answers]
    assert late and len(firsts) == len(set(firsts)) and all(got.count(x) <= 2 for x in got)


def test_an_old_press_does_not_send_a_later_yes(conn, run, now, post):
    """The note that lets the sending go on after a restart ends with the last email, and not before."""
    db.note(conn, "sending_on", "2030-01-01")
    settings(weekdays=[0], opens=9, closes=18)
    write(conn, 1)
    run.step()
    assert len(post.all()) == 1 and db.note(conn, "sending_on")
    now[0] += timedelta(seconds=sender.WATCH_AFTER)
    while run.step() is not None:
        now[0] += timedelta(seconds=sender.QUIET_WAIT)
    assert db.note(conn, "sending_on") == ""


def test_an_address_whose_domain_takes_no_email_is_held(conn, run, post, monkeypatch):
    """One that comes back would stop all email, so it is asked right before the email leaves."""
    asked = []
    monkeypatch.setattr("brain.mailcheck", SimpleNamespace(known_bad=lambda c, address: asked.append(address) or address == to(1)), raising=False)
    first, second = write(conn, 1), write(conn, 2)
    run.step()
    assert [m["To"] for m in post.all()] == [to(2)] and asked == [to(1), to(2)]
    assert status(conn, first) == "approved" and status(conn, second) == "sent" and [d["id"] for d in sender.waiting(conn)] == []
    held = db.one(conn, "SELECT * FROM held")
    assert held["draft_id"] == first and "takes no email" in held["say"] and held["sticky"] == 1 and not approval.paused(conn)
