"""The Terms and Conditions: nothing works and nothing is shared before your yes. The words stay as Perimystic wrote them, and they name what the app shares."""

from __future__ import annotations

import contextlib
import hashlib
import html
import json
import re
import shutil
import subprocess
from datetime import datetime

import pytest
from test_app import REAL_POPEN, Page, alone, jobs_end  # noqa: F401
from test_onboard import ANSWERS, go

from brain import agent, choice, clock, db, onboard, paths, share, terms
from brain import app as web_app

TEXT = terms.FILE.read_text(encoding="utf-8")
# The words of version 1.0. When they change, look if the meaning changed too. Then raise terms.VERSION, so everybody is asked again.
WORDS = "1a5b8632140d9df8e9bb990aaf4f3d487c0809659e16a60289c80594f441f7a2"


@pytest.fixture
def page(conn):
    conn.execute("DELETE FROM accepted")
    return Page()


def plain(text):
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", text)).split())


def accept(page, **more):
    return page.press("/do/terms", referer="/welcome/terms", **({"accept": "yes"} | more))


def section(n):
    return TEXT.split(f'<p id="s{n}" ')[1].split('<p id="s')[0]


def points(n):
    return [plain(x) for x in re.findall(r"<li>(.*?)</li>", section(n))]


# The words


def test_the_words_are_exactly_those_of_perimystic():
    assert hashlib.sha256(TEXT.encode()).hexdigest() == WORDS and "This is version 1.0." in plain(section(1)) and terms.VERSION == "1.0"


def test_all_63_sections_are_there_and_each_link_finds_its_section():
    found = re.findall(r'<p id="s(\d+)" class="sec" tabindex="-1">(\d+)\. ', TEXT)
    assert found == [(str(n), str(n)) for n in range(1, 64)]
    links = re.findall(r'<a href="#s(\d+)">(?:S|s)ection (\d+)</a>', TEXT)
    assert len(links) == TEXT.count("<a ") > 40 and all(a == b and 1 <= int(a) <= 63 for a, b in links)


def test_no_empty_place_is_left_in_the_words(page):
    seen = page.get("/welcome/terms").text
    for text in (TEXT, seen[seen.index('id="pages"'):seen.index('id="terms-done"')]):
        assert "<mark" not in text and not re.search(r"\[[^\]]*\]|legal name\]|TODO|TBD", text)
    assert "Name: Perimystic Pvt Ltd" in points(63) and "Email: perimystic@gmail.com" in points(63)
    assert set(re.findall(r"[\w.]+@[\w.]+\w", TEXT)) == {"perimystic@gmail.com"} and "the laws of India" in section(59)


def test_the_terms_name_exactly_what_the_app_shares():
    """Section 21 and SHARED in share.py say the same things. Section 21 is the longer promise, so nothing may be shared that it does not name."""
    said = {
        "your name": "your name", "your email address": "your email address", "your brand name": "your brand name",
        "how long you use the app": "how long you use the app", "each run, and if it worked or failed": "each run, and if it worked or failed",
        "each email sent, only that it was sent": "each email sent, only that it was sent", "each reply, only that it came": "each reply, only that it came",
        "how far you are with the setup": "how far you are with the setup", "what went wrong when there is an error": "what went wrong when there is an error",
        "the version of the app": "the version of the app", "a random number for this copy of the app": "a random number for this copy of the app",
        "the time of each of these": "the time of each of these", "their names": "the name and email address of each client you find",
        "their email addresses": "the name and email address of each client you find", "their phone numbers": "a phone number, if one stands in a reply",
    }  # fmt: skip
    assert points(21) == list(said) and set(said.values()) == set(share.SHARED)
    assert points(22) == ["your passwords", "your AI key", "the words of an email that you send", "the words of a message", "the words of a reply"]
    assert share.NEVER == "Never a password, never an AI key, and never the words of an email, message or reply."


# Before your yes


def test_the_first_page_is_the_terms_with_an_empty_box(page):
    got = page.get("/")
    assert got.url.path == "/welcome/terms" and "<h1>Before you start</h1>" in got.text
    box = re.search(r'<input type="checkbox"[^>]*>', got.text)[0]
    assert 'id="terms"' in box and "checked" not in box and 'autocomplete="off"' in box
    said = plain(got.text.split("<dialog")[0])
    assert "I accept the Terms and Conditions This shares your usage and data with Perimystic." in said and said.endswith("Continue")
    assert re.search(rf'<p class="error" id="terms-error" role="alert" hidden>{re.escape(terms.TICK)}</p>', got.text)
    assert "<nav" not in got.text and "You are in" not in got.text and "Preview" not in got.text and "<!--" not in got.text
    assert re.search(r'<dialog id="terms-window"[^>]* aria-labelledby="terms-title">', got.text) and " open>" not in got.text.split("<dialog")[1][:120]


@pytest.mark.parametrize("path", ["/", "/scout", "/writer", "/sender", "/auditor", "/meet", "/live", "/setup", "/connect", "/ask", "/ask/start/company", "/ask/questions/offer",
                                  "/meet/options", "/welcome", "/welcome/ready", "/welcome/email", "/brands/1"])
def test_every_page_leads_to_the_terms(page, me, path):
    assert page.get(path).url.path == "/welcome/terms"


def test_no_button_works_before_your_yes(page, me):
    ways = [r.path for r in web_app.doing.routes]
    assert len(ways) > 40 and "/do/share" in ways and "/do/terms" not in ways
    for path in ways:
        got = page.press(re.sub(r"\{[^}]+\}", "1", path), follow=False, choice="yes", brand_name="X")
        assert got.status_code == 303 and got.headers["location"] == "/welcome/terms", path
    assert not share.on() and not share.asked()


@pytest.mark.parametrize("wrong", ["", "no", "on", "YES", "1"])
def test_continue_without_the_tick_goes_nowhere(page, conn, wrong):
    got = accept(page, accept=wrong)
    assert got.url.path == "/welcome/terms" and f'role="alert">{terms.TICK}</p>' in got.text
    assert not conn.execute("SELECT * FROM accepted").fetchall() and not share.asked()


def test_only_our_own_page_can_accept(page, conn):
    assert page.press("/do/terms", referer="/welcome/terms", token="wrong", accept="yes").status_code == 403
    assert page.press("/do/terms", headers={"origin": "https://evil.example.com"}, accept="yes").status_code == 403
    assert not terms.accepted(conn)


def test_nothing_is_written_down_or_shared_before_your_yes(page, conn, me, brand):
    for path in ("/", "/welcome", "/setup"):
        page.get(path)
    share.seen()
    share.failed("Scout", ValueError("x"))
    assert (share.collect(conn), share.deliver()) == (0, 0) and not list(paths.home().glob("share*"))


# Your yes


def test_your_yes_notes_version_and_time_and_switches_sharing_on(page, conn, monkeypatch):
    at = datetime.fromisoformat("2030-01-07T10:05:00+05:30")
    monkeypatch.setattr(clock, "now", lambda: at)
    assert ">7 January 2030</span>. This is version 1.0." in page.get("/").text
    got = accept(page)
    assert got.url.path == "/welcome" and "Answer the first question" in got.text
    assert dict(terms.accepted(conn)) == {"version": "1.0", "at": "2030-01-07T10:05:00+05:30", "words": hashlib.sha256(terms.FILE.read_bytes()).hexdigest(), "sharing": 1}
    assert share.on() and share.status()["since"] == "2030-01-07T10:05:00+05:30"
    monkeypatch.setattr(clock, "now", lambda: datetime.fromisoformat("2031-05-01T09:00:00+05:30"))
    later = page.get("/welcome/terms").text  # the day of your yes, and not today
    assert "You accepted version 1.0 on 7 January 2030, at 10:05." in plain(later) and ">7 January 2030</span>" in later and "2031" not in later
    assert "<dialog" not in later and 'type="checkbox"' not in later and later.count('class="sec"') == 63 and "data-print" in later


def test_a_second_yes_changes_nothing(page, conn):
    accept(page)
    first = dict(terms.accepted(conn))
    share.turn(False)
    assert accept(page).url.path == "/welcome" and dict(terms.accepted(conn)) == first and not share.on()


def test_the_way_after_the_yes_is_the_real_setup(page):
    accept(page)
    for name, typed in ANSWERS.items():
        got = go(page, name, **typed)
    assert got.url.path == "/welcome/ready" and page.get("/").url.path == "/" and share.on()


def test_what_is_shared_during_the_setup(page, conn):
    accept(page)
    share.collect(conn)
    go(page, "company", **ANSWERS["company"])
    share.collect(conn)
    with contextlib.closing(share.sqlite3.connect(paths.home() / "share.db")) as c:
        rows = [json.loads(r[0]) for r in c.execute("SELECT row FROM queue ORDER BY n")]
    assert [(r["kind"], r["step"], r["brand"]) for r in rows] == [("install", "", ""), ("setup", "company 1 of 10", "Paper Boat Films")]


def test_sharing_can_be_switched_off_right_after_the_yes(page):
    said = plain(accept(page).text)
    assert "Sharing with Perimystic is on." in said and "except your name, your email address and your brand name" in said
    got = page.press("/do/share", referer="/welcome", choice="no")
    assert got.url.path == "/welcome" and not share.on() and "Sharing with Perimystic is off." in plain(got.text) and "except your name" not in got.text


def test_settings_show_what_you_accepted(page, me, conn):
    accept(page)
    assert 'You accepted the <a href="/welcome/terms">Terms and Conditions</a>, version 1.0, on ' in page.get("/setup").text


def test_a_yes_that_cannot_be_saved_is_no_yes(page, conn, monkeypatch):
    def broken(yes):
        raise ValueError("This could not be saved, so nothing is shared. Try again in a moment.")

    monkeypatch.setattr(share, "turn", broken)
    got = accept(page)
    assert got.url.path == "/welcome/terms" and "This could not be saved" in got.text and not terms.accepted(conn) and not share.on()


# Somebody who used the app before


@pytest.mark.parametrize("before", ["never asked", "no", "off", "on"])
def test_an_older_install_reads_the_terms_and_an_earlier_no_stays(page, me, conn, before):
    db.note(conn, onboard.NOTE, onboard.DONE)
    if before != "never asked":
        share.turn(before != "no")
    if before == "off":
        share.turn(False)
    assert page.get("/").url.path == "/welcome/terms"
    got = accept(page)
    on = before in ("never asked", "on")
    assert got.url.path == "/" and share.on() == on and terms.accepted(conn)["sharing"] == on
    assert ("Sharing stays off, because you said no to it before." in got.text) == (not on)


def test_a_new_version_asks_again_and_switches_nothing_on(page, me, conn, monkeypatch):
    accept(page)
    share.turn(False)
    monkeypatch.setattr(terms, "VERSION", "2.0")
    assert page.get("/").url.path == "/welcome/terms"
    accept(page)
    assert not share.on() and [r["version"] for r in conn.execute("SELECT version FROM accepted ORDER BY version")] == ["1.0", "2.0"]


def test_an_old_yes_to_sharing_waits_for_the_terms(page, me, conn, monkeypatch):
    share.turn(True)
    done = []
    monkeypatch.setattr(share, "deliver", lambda: done.append(1))
    share._turn_of_work()
    assert not done
    accept(page)
    share._turn_of_work()
    assert done


def test_an_agent_waits_for_the_terms_and_cannot_accept_them(page, me, conn):
    choice.save(way="claude")
    for name, given in (("questions", {}), ("brands", {}), ("add-brand", {"name": "Clay"})):
        assert agent.do(name, given, "Claude") == {"ok": False, "say": agent.TERMS}
    assert agent.do("status", {}, "Claude") == {"ok": True, "connected": False, "say": agent.TERMS}
    assert agent.do("stop-email", {}, "Claude")["ok"]  # stopping always works
    assert not [c.name for c in agent.COMMANDS if re.search(r"\b(terms|accept)", f"{c.name} {c.say}", re.I)]
    accept(page)
    assert agent.do("brands", {}, "Claude")["ok"]


# The window with the text


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node")
def test_the_script_of_the_page(monkeypatch):
    """Unticked, Continue is stopped and says why. The window opens at the top and closes in three ways. A link moves to its section."""
    code = """
      const log = [], make = (id) => ({ id, hidden: true, checked: false, on: {}, attrs: {}, scrollTop: 9, addEventListener(kind, f) { this.on[kind] = f; }, setAttribute(k, v) { this.attrs[k] = v; },
        focus() { log.push("focus " + id); }, showModal() { log.push("open"); }, close() { log.push("close"); }, scrollIntoView() { log.push("scroll " + id); } });
      const all = {}, get = (id) => all[id] ||= make(id), top = {};
      globalThis.document = { getElementById: get, addEventListener: (kind, f) => { top[kind] = f; }, querySelector: (x) => get(x.slice(1)) };
      (0, eval)(SCRIPT);
      const press = () => { const e = { stopped: false, preventDefault() { this.stopped = true; } }; all.start.on.submit(e); return e.stopped; };
      const out = { first: press(), shown: !all["terms-error"].hidden, invalid: all.terms.attrs["aria-invalid"] };
      all.terms.checked = true; all.terms.on.change();
      Object.assign(out, { hidden: all["terms-error"].hidden, valid: all.terms.attrs["aria-invalid"], second: press() });
      all["terms-open"].on.click(); out.top = all.pages.scrollTop;
      all["terms-close"].on.click(); all["terms-done"].on.click();
      all["terms-window"].on.click({ target: all.pages }); all["terms-window"].on.click({ target: all["terms-window"] });
      let kept = false; top.click({ target: { closest: () => ({ getAttribute: () => "#s21" }) }, preventDefault() { kept = true; } });
      console.log(JSON.stringify({ ...out, kept, log }));
    """
    monkeypatch.setattr(subprocess, "Popen", REAL_POPEN)  # only Node, with our own script
    script = (paths.ROOT / "src/brain/static/terms.js").read_text(encoding="utf-8")
    out = json.loads(subprocess.run(["node", "-e", f"const SCRIPT = {json.dumps(script)};" + code], capture_output=True, text=True, timeout=20, check=True).stdout)
    assert (out["first"], out["shown"], out["invalid"]) == (True, True, "true") and (out["hidden"], out["valid"], out["second"]) == (True, "false", False)
    assert out["top"] == 0 and out["kept"]
    assert out["log"] == ["focus terms", "open", "focus pages", "close", "close", "close", "scroll s21", "focus s21"]
