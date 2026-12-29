"""The pages open only in our own window. A program without the secret of the window reads nothing and presses nothing."""

from __future__ import annotations

import plistlib
import re
import stat
from pathlib import Path

import pytest
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Route
from starlette.testclient import TestClient
from test_call import run_js

from brain import app as brain_app
from brain import gate, paths

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def pressed():
    return []


@pytest.fixture
def door(pressed):
    """A tiny app with one page, one button and the health page, behind the real gate."""

    def press(request):
        pressed.append(1)
        return PlainTextResponse("done")

    app = Starlette(routes=[Route("/", lambda r: PlainTextResponse("private words")), Route("/yes", press, methods=["POST"]),
                            Route("/health", lambda r: PlainTextResponse("fine"))])  # fmt: skip
    app.add_middleware(gate.Gate, window="the-secret-of-the-window")
    return TestClient(app, base_url="http://127.0.0.1:8791", client=("127.0.0.1", 5000))


@pytest.mark.parametrize("cookies", [{}, {gate.WINDOW: ""}, {gate.WINDOW: "wrong"}, {gate.WINDOW: "the-secret-of-the-windo"}, {"other": "the-secret-of-the-window"}])
def test_without_the_secret_no_page_and_no_button(door, pressed, cookies):
    door.cookies.update(cookies)
    for got in (door.get("/"), door.post("/yes"), door.get("/nope")):
        assert got.status_code == 401 and got.text.strip() == gate.NOT_OURS and "private" not in got.text
        assert got.headers["cache-control"] == "no-store" and "www-authenticate" not in got.headers
    assert not pressed
    assert door.get("/health").text == "fine"  # the launcher needs it, and it says nothing private


def test_with_the_secret_all_is_open(door, pressed):
    door.cookies.set(gate.WINDOW, "the-secret-of-the-window")
    assert door.get("/").text == "private words" and door.post("/yes").text == "done" and pressed


def test_the_secret_is_new_at_each_start_and_only_you_can_read_it(home):
    first, file = gate.window_key(), paths.home() / "window.key"
    assert file.read_text() == f"{first}\n" and len(first) > 40 and stat.S_IMODE(file.stat().st_mode) == 0o600
    file.chmod(0o644)
    second = gate.window_key()
    assert second != first and file.read_text() == f"{second}\n" and stat.S_IMODE(file.stat().st_mode) == 0o600
    assert not list(paths.home().glob(".window.*"))


def test_the_window_uses_the_same_names():
    code = (ROOT / "macapp" / "main.swift").read_text(encoding="utf-8")
    assert f'let keyCookie = "{gate.WINDOW}"' in code and 'appendingPathComponent("window.key")' in code
    assert re.search(r"statusCode == 401", code) and ".nonPersistent()" in code  # the secret stays in no file of the window


def test_the_started_app_asks_for_the_secret_everywhere(home, monkeypatch):
    """Through the same start as the real one. Each page and each button is behind the lock, also those that come later."""
    import uvicorn

    ran = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **more: ran.append((app, more)))
    assert brain_app.serve() == 0
    app, more = ran[0]
    assert more["host"] == "127.0.0.1"
    outside = TestClient(app, base_url="http://127.0.0.1:8791", client=("127.0.0.1", 5000), follow_redirects=False)
    inside = TestClient(app, base_url="http://127.0.0.1:8791", client=("127.0.0.1", 5000), cookies={gate.WINDOW: (paths.home() / "window.key").read_text().strip()})
    routers = (brain_app.first, brain_app.early, brain_app.pages, brain_app.doing)
    known = [re.sub(r"\{\w+(:\w+)?\}", "1", route.path) for router in routers for route in router.routes]
    assert len(known) > 40 and {"/", "/setup", "/connect", "/do/connect"} <= set(known)
    for path in [*known, "/busy", "/health", "/nope"]:
        for got in (outside.get(path), outside.post(path, data={"form_token": app.state.form_token}, headers={"origin": "http://127.0.0.1:8791"})):
            if path != "/health":
                assert got.status_code == 401 and got.text.strip() == gate.NOT_OURS, path
    assert outside.get("/health").json() == inside.get("/health").json()
    assert outside.get("/look/brain.css").status_code == 401 and inside.get("/look/brain.css").status_code == 200
    assert "Perimystic Sales SQ" in inside.get("/").text


# The microphone for the live call helper. Nothing here starts it. The tests read the program and play the window for the page

SWIFT = (ROOT / "macapp" / "main.swift").read_text(encoding="utf-8")
SCRIPT = (ROOT / "src" / "brain" / "static" / "brain.js").read_text(encoding="utf-8")


def part(begin: str, end: str) -> str:
    assert SWIFT.count(begin) == 1, begin
    return SWIFT.split(begin)[1].split(end)[0]


def test_the_sound_stays_on_this_mac():
    ear = part("// MARK: Listening", "// MARK: App")
    assert SWIFT.count("recognitionTask(with:") == SWIFT.count(".requiresOnDeviceRecognition = true") == 1
    assert ear.index("requiresOnDeviceRecognition = true") < ear.index("recognitionTask(with:")
    assert "found.supportsOnDeviceRecognition" in ear and 'hasPrefix("en")' in ear and "requiresOnDeviceRecognition = false" not in SWIFT


def test_neither_sound_nor_words_go_into_a_file_or_a_log():
    ear = part("// MARK: Listening", "// MARK: App")
    assert not re.search(r"AVAudioFile|AVAudioRecorder|AVAssetWriter|SFSpeechURL|FileManager|FileHandle|\.write\(|UserDefaults|URLSession|NSLog|print\(|os_log|Logger", ear)
    assert not re.search(r"AVAudioFile|AVAudioRecorder|AVAssetWriter|SFSpeechURL|NSLog|\bprint\(|os_log|Logger\(", SWIFT)


def test_macos_says_why_and_asks_only_after_your_press():
    info = plistlib.loads((ROOT / "macapp" / "Info.plist").read_bytes())
    for key in ("NSMicrophoneUsageDescription", "NSSpeechRecognitionUsageDescription"):
        assert len(info[key]) > 40 and not re.search("[\u2012-\u2015]", info[key])
    assert info["LSMinimumSystemVersion"] == "13.0"
    asks = part("    func start() {\n        guard !on, !asking", "    /// Ends at once.")
    for ask in ("SFSpeechRecognizer.requestAuthorization", "AVCaptureDevice.requestAccess(for: .audio)"):
        assert SWIFT.count(ask) == 1 and ask in asks
    assert SWIFT.count("listener.start()") == 1
    assert 'refused("Speech Recognition")' in asks and 'refused("Microphone")' in asks and "Open System Settings, then Privacy & Security" in SWIFT
    build = (ROOT / "macapp" / "build.sh").read_text(encoding="utf-8")
    assert "codesign --force --sign -" in build and "runtime" not in build  # a hardened app would need an entitlement for the microphone


def test_only_the_call_page_of_this_app_reaches_the_microphone():
    door = part("    func userContentController(", "    /// Only the page of the live call helper")
    assert door.index("guard message.frameInfo.isMainFrame else { return }") < door.index("callIsOpen") < door.index("isLocal(from)") < door.index("listener.start()")
    page = part("    private var callIsOpen: Bool {", "    /// Hands something")
    assert "!showingMessage" in page and 'isLocal(url) && url.path == "/meet"' in page
    tell = part("    private func tell(", "    private func makeMenu")
    assert "guard callIsOpen else { return }" in tell and 'arguments: ["name": name, "detail": detail]' in tell and "\\(" not in tell and "evaluateJavaScript" not in SWIFT


@pytest.mark.parametrize("when", ["windowWillClose(", "applicationWillTerminate(", "webViewWebContentProcessDidTerminate(", "didStartProvisionalNavigation navigation"])
def test_the_microphone_goes_off_when_the_call_leaves_the_screen(when):
    assert "listener.stop(" in part(when, "    func ")
    assert 'window.subtitle = on ? "Listening" : ""' in SWIFT


def test_the_window_and_the_page_use_the_same_words():
    assert 'add(self, name: "listen")' in SWIFT and "messageHandlers?.listen;" in SCRIPT
    for event in ("sales-sq-listen", "sales-sq-heard"):
        assert f'tell("{event}"' in SWIFT and f'document.addEventListener("{event}"' in SCRIPT
    assert '["on": on, "say": say]' in SWIFT and '["text": text, "done": done]' in SWIFT and 'case "start"' in SWIFT and 'case "stop"' in SWIFT
    assert set(re.findall(r"event\.detail\.(\w+)", SCRIPT)) == {"on", "say", "text", "done"}
    assert set(re.findall(r'postMessage\(\{ do: (.+?) \}\)', SCRIPT)) == {'"stop"', 'on ? "stop" : "start"'}


def test_the_page_shows_that_it_listens_and_writes_nothing_after_a_no():
    out = run_js("""
      const go = els["listen-go"], says = els["listen-say"];
      go.on.click(); await fire("sales-sq-listen", { on: false, say: "Your Mac asks you for permission now." }); out.push(go.textContent, says.textContent, says.className);
      await fire("sales-sq-listen", { on: true, say: "This Mac listens now." }); out.push(go.textContent, says.className);
      await fire("sales-sq-heard", { text: "One.", done: true }); await fire("sales-sq-heard", { text: "Two.", done: true }); out.push(posts.map((x) => x[1].split("text=")[1]).join(" "));
      news = fresh("", say("one", "1")); told = []; await pass(8000); out.push(told.join(), go.disabled);
      await fire("sales-sq-heard", { text: "These words came late.", done: true }); out.push(posts.length);
      await fire("sales-sq-listen", { on: false, say: "" }); out.push(go.textContent, says.className);
    """, told="'11:00'")  # fmt: skip
    assert out == ["Start listening", "Your Mac asks you for permission now.", "soft", "Stop listening", "notice ok", "One. Two.", "stop", True, 2, "Start listening", "soft"]


def test_the_page_that_comes_back_does_not_claim_to_listen():
    out = run_js("""
      await fire("sales-sq-listen", { on: true, say: "" }); gone.pageshow({ persisted: false }); out.push(els["listen-go"].textContent);
      gone.pageshow({ persisted: true }); out.push(els["listen-go"].textContent, els["listen-say"].textContent);
      told = []; els["listen-go"].on.click(); out.push(told.join());
    """, told="'11:00'")  # fmt: skip
    assert out == ["Stop listening", "Start listening", "", "start"]


def test_the_window_asks_before_it_ends_a_call(home):
    """The window learns it from /health. It stands there only during a call."""
    app = brain_app.create_app()
    door = TestClient(app, base_url="http://127.0.0.1:8791", client=("127.0.0.1", 5000))
    assert "in_call" not in door.get("/health").json()
    app.state.joiner._proc = object()  # a call runs
    try:
        assert door.get("/health").json()["in_call"] is True
    finally:
        app.state.joiner._proc = None
    quit_ = part("func applicationShouldTerminate(_ app", "func windowWillClose")
    assert quit_.index("server.inCall()") < quit_.index("server.senderWorks()") and "it leaves the call and saves the notes" in quit_
    assert quit_.index('withTitle: "Go back"') < quit_.index("withTitle: button") and 'json["in_call"] as? Bool == true' in SWIFT
    assert "timeout: .now() + 3" in SWIFT  # an app that hangs can still be closed
