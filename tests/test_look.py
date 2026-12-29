"""The look: the colours, fonts and marks of the Perimystic website, all from this Mac, and movement that never gets in the way."""

from __future__ import annotations

import json
import re
import shutil
import subprocess

import pytest
from test_app import Page

from brain import db, onboard, paths

STATIC = paths.ROOT / "src" / "brain" / "static"
CSS = (STATIC / "brain.css").read_text(encoding="utf-8")
MOTION = (STATIC / "motion.js").read_text(encoding="utf-8")


@pytest.fixture
def page(me, conn):
    db.note(conn, onboard.NOTE, onboard.DONE)
    return Page()


def test_the_colours_are_those_of_the_website():
    for name, value in {"ink": "#0E0E0D", "paper": "#F4F1EA", "lime": "#C6F432", "pink": "#FF7AC0", "blue": "#3D5AFE", "orange": "#FF6A2B", "md": "#A9A8A2", "ml": "#5A5954"}.items():
        assert f"--{name}: {value};" in CSS
    assert "prefers-color-scheme" not in CSS, "the website has one look, and so has the app"


def test_fonts_and_marks_lie_in_the_app_and_nothing_comes_from_outside(page):
    files = re.findall(r"url\(([^)]+)\)", CSS)
    assert files and all((STATIC / f).is_file() for f in files), files
    text = page.get("/").text
    assert not re.search(r"https?://", CSS + MOTION) and not re.findall(r'(?:src|href)="https?://(?!127)', text.split("<main")[0])
    for font in ("Archivo", "Hanken Grotesk", "Sansita Swashed"):
        assert f'font-family: {font}' in CSS or f'font-family: "{font}"' in CSS
    assert "SIL Open Font License" in (STATIC / "fonts" / "OFL.txt").read_text(encoding="utf-8").replace("SIL OPEN FONT LICENSE", "SIL Open Font License")
    assert "font-src 'self'" in page.get("/").headers["content-security-policy"]


def test_the_window_keeps_fonts_and_marks_but_never_a_page(page):
    for path in re.findall(r'(?:href|src)="(/look/(?:fonts|marks)/[^"]+)"', page.get("/").text):
        got = page.get(path)
        assert got.status_code == 200 and got.headers["cache-control"] == "private, max-age=86400", path
    assert page.get("/").headers["cache-control"] == page.get("/look/brain.css").headers["cache-control"] == "no-store"


def test_only_transform_and_opacity_move_in_a_loop():
    for name, body in re.findall(r"@keyframes (\w+) \{((?:[^{}]*\{[^{}]*\})*)", CSS):
        assert set(re.findall(r"([a-z-]+):", body)) <= {"transform", "opacity"}, name
    for seconds in re.findall(r"animation: (?:come|arrive|pop|shake) (\.\d+)s", CSS):
        assert float(seconds) <= .45


def test_you_can_keep_the_pages_still(page, conn):
    assert "data-motion" not in page.get("/").text and "Keep the pages still" in page.get("/setup").text
    got = page.press("/do/motion", referer="/setup", on="no")
    assert got.url.path == "/setup" and "The pages stand still now." in got.text and '<html lang="en" data-motion="off">' in page.get("/").text
    page.press("/do/motion", referer="/setup", on="yes")
    assert "data-motion" not in page.get("/").text
    assert "prefers-reduced-motion: reduce" in MOTION and "@media (prefers-reduced-motion: reduce)" in CSS and ".still *" in CSS and ".asleep *" in CSS


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node")
def test_a_page_comes_in_one_time_and_stands_still_when_asked():
    code = """
      const start = (off, reduce, last) => {
        const names = new Set(), store = { page: last };
        globalThis.document = { documentElement: { dataset: { motion: off }, classList: { add: (x) => names.add(x), contains: (x) => names.has(x), toggle: (x, on) => on ? names.add(x) : names.delete(x) } }, addEventListener: () => {}, hidden: false };
        globalThis.matchMedia = () => ({ matches: reduce });
        globalThis.sessionStorage = { getItem: (x) => store[x] ?? null, setItem: (x, y) => { store[x] = y; } };
        globalThis.location = { pathname: "/scout" };
        (0, eval)(SCRIPT);
        return [...names];
      };
      console.log(JSON.stringify([start("", false, "/"), start("", false, "/scout"), start("off", false, "/"), start("", true, "/")]));
    """
    out = subprocess.run(["node", "-e", f"const SCRIPT = {json.dumps(MOTION)};" + code], capture_output=True, text=True, timeout=20, check=True).stdout
    assert json.loads(out) == [["enter"], [], ["still"], ["still"]]


def test_work_that_runs_has_a_living_mark_and_the_lime_line(page, monkeypatch):
    assert 'id="prog"' not in page.get("/").text and "now-line works" not in page.get("/").text
    monkeypatch.setattr(page.app.state.jobs, "label", "Searching the open map for pottery shop in Porto")
    text = page.get("/").text
    assert '<div id="prog" aria-hidden="true"></div>' in text and '<p class="now-line works">Searching the open map' in text
    assert 'class="now-line works" id="working"' in page.get("/scout").text


def test_the_sender_shows_how_far_the_day_is(page, conn):
    text = page.get("/sender").text
    assert re.search(r'<label for="sent-today">0 of \d+ emails today</label><progress id="sent-today" max="\d+" value="0">', text)
    assert "now-line works" not in page.get("/").text  # a line about the next daily round is no work
