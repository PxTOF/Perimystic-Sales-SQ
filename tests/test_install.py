"""The installer and the launcher. Nothing is downloaded or built here, and no real app or browser opens."""

from __future__ import annotations

import csv
import json
import os
import plistlib
import re
import shutil
import socket
import subprocess
import sys
import sysconfig
import time
import urllib.request
from pathlib import Path

import pytest

from brain import NAME, PORT, VERSION, db, exclusions, paths, scout

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ["install.sh", "Install.command", "Start.command", "sales-sq", "macapp/build.sh"]
BUNDLE = "Perimystic Sales SQ.app"
INSIDE = "Contents/MacOS/PerimysticSalesSQ"
MAC = pytest.mark.skipif(sys.platform != "darwin", reason="needs a Mac")
OUR_PYTHON = pytest.mark.skipif(
    sys.platform != "darwin" or bool(sysconfig.get_config_var("PYTHONFRAMEWORK")), reason="needs the Python of the installer"
)
APP = """
import json, os
from http.server import BaseHTTPRequestHandler, HTTPServer
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers()
        said = {"app": "perimystic-sales-sq", "version": "1", "home": os.environ["BRAIN_HOME"], "no_send": os.environ.get("BRAIN_NO_SEND")}
        self.wfile.write(json.dumps(said, separators=(",", ":")).encode())
    def log_message(self, *a): pass
print("home", os.environ["BRAIN_HOME"], flush=True)
HTTPServer(("127.0.0.1", int(os.environ["BRAIN_PORT"])), H).serve_forever()
"""
SENDER = "import os, time\nf = open(os.path.join(os.environ['BRAIN_HOME'], 'sender.lock'), 'a')\nprint('up', flush=True)\ntime.sleep(60)\n"
# Like the real app: it writes window.pid and starts the server with "sales-sq serve".
WINDOW = """#!/bin/bash
mkdir -p "$BRAIN_HOME" && echo $$ > "$BRAIN_HOME/window.pid"
/bin/bash "${0%/*}/../../../sales-sq" serve &
while :; do sleep 0.2; done
"""
# Like the real one: the app gets only the --env values, not the settings of the shell. Without a port it stays closed.
OPEN = """#!/bin/bash
here="${0%/*}"
printf '%s\\n' "$@" END >> "$here/open.log"
if [ -e "$here/open.fails" ]; then exit 1; fi
new="" app="" port="" given=()
while [ $# -gt 0 ]; do
  case "$1" in
    -n) new=1; shift ;;
    --env) given+=("$2"); case "$2" in BRAIN_PORT=*) port=1 ;; esac; shift 2 ;;
    *) app="$1"; shift ;;
  esac
done
if [ -z "$new" ]; then exit 0; fi
if [ -z "$port" ] || [ ! -x "$app/Contents/MacOS/PerimysticSalesSQ" ]; then exit 1; fi
env -i HOME="$HOME" PATH=/usr/bin:/bin:/usr/sbin:/sbin "${given[@]}" "$app/Contents/MacOS/PerimysticSalesSQ" >>"$here/app.out" 2>&1 </dev/null &
"""
BUILD = """#!/bin/bash
here="$(cd "${0%/*}" && pwd)"
echo built >> "$here/built.log"
if [ -e "$here/fails" ]; then echo "no tools here"; exit 1; fi
mkdir -p "$here/../Perimystic Sales SQ.app/Contents/MacOS"
cp "$here/window" "$here/../Perimystic Sales SQ.app/Contents/MacOS/PerimysticSalesSQ"
"""


@pytest.mark.parametrize("name", SCRIPTS)
def test_scripts(name):
    file = ROOT / name
    text = file.read_text(encoding="utf-8")
    assert text.startswith("#!/bin/bash\n") and os.access(file, os.X_OK)
    done = subprocess.run(["/bin/bash", "-n", str(file)], capture_output=True, text=True, check=False)
    assert (done.returncode, done.stderr) == (0, "")
    assert not re.search(r"/Users\b|\u2014|\u2013", text)
    ours = re.findall(NAME.split("-")[0] + r"-[\w-]+", text, re.I)
    assert set(ours) <= {"Perimystic-Sales-SQ-Data", NAME}
    assert not re.search(r"\.zshrc|\.bash_profile|\.zprofile|\bmapfile\b|declare -A|\$\{\w+,,\}", text)  # bash 3.2, no shell files


def test_the_download_is_pinned():
    text = (ROOT / "install.sh").read_text(encoding="utf-8")
    sums = re.findall(r'^HELPER_SHA256_\w+="([0-9a-f]{64})"$', text, re.M)
    assert len(set(sums)) == 2
    assert re.search(r'^HELPER_NUMBER="\d+\.\d+\.\d+"', text, re.M)
    assert set(re.findall(r"https://([\w.]+)", text)) == {"github.com", "pypi.org"} and "http://" not in text
    assert "--frozen" in text and '[ "$have" = "$want" ]' in text
    assert text.index('[ "$have" = "$want" ]') < text.index("tar -xzf")  # checked before it is opened


def test_first_run_keeps_what_is_there(home):
    lines = paths.exclusions().read_text(encoding="utf-8").splitlines()
    assert lines == [",".join(exclusions.HEADER)]
    exclusions.add(brand="Never Us")
    note = next(iter(paths.knowledge().iterdir()), paths.knowledge() / "mine.md")
    note.write_text("mine", encoding="utf-8")
    db.first_run()
    assert [r["brand"] for r in exclusions.read()] == ["Never Us"] and note.read_text(encoding="utf-8") == "mine"
    assert home.stat().st_mode & 0o777 == 0o700


def test_a_lost_list_is_not_replaced_by_an_empty_one(home):
    paths.exclusions().unlink()
    db.first_run()
    assert not paths.exclusions().exists()
    paths.database().unlink()  # a new data folder gets its starter file
    db.first_run()
    assert exclusions.read() == []


@pytest.mark.parametrize("left", ["settings.json", "connect.json"])
def test_a_lost_list_is_not_replaced_while_a_backup_is_put_back(home, left):
    for file in home.glob("brain.db*"):
        file.unlink()
    paths.exclusions().unlink()
    (home / left).write_text("{}", encoding="utf-8")
    db.first_run()
    assert not paths.exclusions().exists()


def test_starter_file_imports(conn):
    text = (ROOT / "starter" / "brands-example.csv").read_text(encoding="utf-8")
    rows = list(csv.DictReader(text.splitlines()))
    assert tuple(rows[0]) == scout.COLUMNS
    assert scout.import_csv(conn, text) == {"added": len(rows), "skipped": []}
    assert all(r["website"].endswith(".example.com") for r in rows)


def test_the_steps_count_up():
    text = (ROOT / "install.sh").read_text(encoding="utf-8")
    steps = re.findall(r"Step (\d+) of (\d+)", text)
    assert steps == [(str(n), str(len(steps))) for n in range(1, len(steps) + 1)] and len(steps) == 5
    last = text[text.index("Step 5 of 5") :]
    assert re.search(r'macapp/build\.sh"(?! --check)[^\n]*(?:\\\n[^\n]*)?\|\| fail ', last)  # no app, no install
    assert text.index("build.sh\" --check") < text.index("Step 1 of 5")


# The Mac app -----------------------------------------------------------------------------------------------------------


def program(file, text):
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text, encoding="utf-8")
    file.chmod(0o755)
    return file


def apple(folder, select=0, find=0):
    """Pretend tools of Apple. Everything but the two questions fails, so nothing is ever compiled or signed."""
    program(folder / "xcode-select", f'#!/bin/bash\necho "xcode-select $*" >> "${{0%/*}}/asked"\n[ "$*" = "-p" ] && exit {select}\nexit 1\n')
    program(folder / "xcrun", f'#!/bin/bash\necho "xcrun $*" >> "${{0%/*}}/asked"\n[ "$*" = "--find swiftc" ] && exit {find}\nexit 1\n')
    for name in ("swiftc", "codesign", "iconutil", "lipo", "curl"):
        program(folder / name, f'#!/bin/bash\necho "{name}" >> "${{0%/*}}/asked"\nexit 1\n')
    return {"PATH": f"{folder}:/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(folder.parent)}


@MAC
@pytest.mark.parametrize("select,find,words", [(0, 0, ["--check"]), (1, 0, ["--check"]), (0, 1, ["--check"]), (1, 1, []), (0, 1, [])])
def test_build_asks_for_the_tools(tmp_path, select, find, words):
    shutil.copytree(ROOT / "macapp", tmp_path / "sales sq" / "macapp")
    env = apple(tmp_path / "bin", select, find)
    done = subprocess.run(
        ["/bin/bash", str(tmp_path / "sales sq" / "macapp" / "build.sh"), *words], env=env, capture_output=True, text=True, timeout=60, check=False
    )
    said = done.stdout + done.stderr
    assert done.returncode == (1 if select or find else 0), said
    if select or find:
        assert "xcode-select --install" in said and "Install.command" in said
    asked = (tmp_path / "bin" / "asked").read_text().splitlines()
    assert asked and set(asked) <= {"xcode-select -p", "xcrun --find swiftc"}  # nothing was built
    assert [f.name for f in (tmp_path / "sales sq").iterdir()] == ["macapp"]


@MAC
@pytest.mark.parametrize("said", ["App: running at http://127.0.0.1:8791\nSender: not working", "App: not running\nSender: working", "App: not running\nSender: not working"])
def test_no_install_under_an_open_app(tmp_path, said):
    root = tmp_path / "sales sq"
    shutil.copytree(ROOT / "macapp", root / "macapp")
    (root / "src" / "brain").mkdir(parents=True)
    (root / "starter").mkdir()
    for name in ("install.sh", "pyproject.toml", "uv.lock", "src/brain/app.py"):
        shutil.copy2(ROOT / name, root / name)
    program(root / "sales-sq", f'#!/bin/bash\n[ "$*" = status ] && echo "{said}"\n')
    done = subprocess.run(["/bin/bash", str(root / "install.sh")], env=apple(tmp_path / "bin", select=1), capture_output=True, text=True, timeout=60, check=False)
    is_open = said.count("not") < 2
    assert done.returncode == 1 and ("Perimystic Sales SQ is open" in done.stdout) is is_open and ("xcode-select --install" in done.stdout + done.stderr) is not is_open


@MAC
def test_no_download_without_the_tools(tmp_path):
    root = tmp_path / "sales sq"
    shutil.copytree(ROOT / "macapp", root / "macapp")
    (root / "src" / "brain").mkdir(parents=True)
    (root / "starter").mkdir()
    for name in ("install.sh", "pyproject.toml", "uv.lock", "src/brain/app.py"):
        shutil.copy2(ROOT / name, root / name)
    env = apple(tmp_path / "bin", select=1)
    done = subprocess.run(["/bin/bash", str(root / "install.sh")], env=env, capture_output=True, text=True, timeout=60, check=False)
    assert done.returncode == 1 and "xcode-select --install" in done.stdout + done.stderr
    assert "Step 1" not in done.stdout and "curl" not in (tmp_path / "bin" / "asked").read_text()


def test_the_app_bundle():
    info = plistlib.loads((ROOT / "macapp" / "Info.plist").read_bytes())
    assert info["CFBundleShortVersionString"] == VERSION and info["LSMinimumSystemVersion"] == "13.0"
    assert info["CFBundleExecutable"] == Path(INSIDE).name
    assert "*.app" in [line.rstrip("/") for line in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()]


def test_the_window_code():
    text = (ROOT / "macapp" / "main.swift").read_text(encoding="utf-8")
    assert f'"{NAME}"' in text and re.search(rf"\b{PORT}\b", text) and '"Perimystic Sales SQ"' in text
    start = text.index("func openOutside(")
    end = depth = 0
    for end in range(text.index("{", start), len(text)):
        depth += {"{": 1, "}": -1}.get(text[end], 0)
        if not depth:
            break
    assert "NSWorkspace.shared.open" in text[start:end]
    assert "NSWorkspace.shared.open" not in text[:start] + text[end:]  # one guarded door to the browser
    assert "/usr/bin/open" not in text


@pytest.mark.parametrize("name", SCRIPTS)
def test_nothing_opens_a_browser(name):
    text = (ROOT / name).read_text(encoding="utf-8")
    assert not re.search(r"""\bopen\s+(?:-\S+\s+)*(?:["']\$\{?URL|["']?https?:)""", text)
    assert not re.search(r"in your browser|Safari|Google Chrome|webbrowser", text)


# The launcher ----------------------------------------------------------------------------------------------------------


@pytest.fixture
def copy(tmp_path):
    """The launcher in a folder with a space, next to a pretend app."""
    root = tmp_path / "my apps" / "sales sq"
    (root / "src" / "brain").mkdir(parents=True)
    (root / "src" / "brain" / "__init__.py").write_text("")
    (root / "src" / "brain" / "app.py").write_text(APP)
    (root / "src" / "brain" / "sender.py").write_text(SENDER)
    shutil.copy2(ROOT / "sales-sq", root / "sales-sq")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    fake = tmp_path / "fake"
    program(fake / "open", OPEN)
    program(root / "macapp" / "build.sh", BUILD)
    program(root / "macapp" / "window", WINDOW)
    env = {"PATH": f"{fake}:/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(tmp_path), "BRAIN_NO_OPEN": "1", "BRAIN_PORT": str(port),
           "BRAIN_HOME": str(tmp_path / "my data")}  # fmt: skip

    def run(*words, **more):
        # Output goes to a file: the app in the background must not keep a pipe of this test open.
        return subprocess.run(["/bin/bash", str(root / "sales-sq"), *words], env=env | more, capture_output=True, text=True, timeout=60, check=False, cwd=tmp_path)  # fmt: skip

    def opened():
        """What the pretend open was asked, one list for each call."""
        log = fake / "open.log"
        return [call.splitlines() for call in log.read_text().split("END\n")[:-1]] if log.exists() else []

    def python():
        (root / ".venv" / "bin").mkdir(parents=True)
        (root / ".venv" / "bin" / "python").symlink_to(Path(sys.executable).resolve())
        return root / ".venv" / "bin" / "python"

    run.root, run.env, run.port, run.data, run.fake = root, env, port, tmp_path / "my data", fake
    run.opened, run.python, run.built = opened, python, root / "macapp" / "built.log"
    try:
        yield run
    finally:
        subprocess.run(["/usr/bin/pkill", "-9", "-f", re.escape(str(root))], check=False)  # every process has this folder in its command


def health(port):
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f"http://127.0.0.1:{port}/health", timeout=5) as said:
        return json.load(said)


def alive(pid):
    state = subprocess.run(["/bin/ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True, check=False).stdout.strip()
    return bool(state) and not state.startswith("Z")


def test_help_and_wrong_words(copy):
    assert "own window" in copy("help").stdout and "browser" not in copy("help").stdout
    assert "sales-sq stop" in copy("help").stdout and copy("help").returncode == 0
    assert copy("dance").returncode == 2
    assert copy("status", BRAIN_PORT="abc").returncode == 1
    done = copy("start")
    assert done.returncode == 1 and "Install.command" in done.stdout
    assert "Install.command" in copy("test").stdout


def test_same_name_and_port_as_the_app():
    text = (ROOT / "sales-sq").read_text(encoding="utf-8")
    assert f'"app":"{NAME}"' in text and f"PORT:-{PORT}" in text


@OUR_PYTHON
def test_start_and_stop(copy, tmp_path):
    python = copy.python()
    with socket.socket() as other:
        other.bind(("127.0.0.1", copy.port))
        other.listen()
        busy = copy("start")
    assert busy.returncode == 1 and "Another program uses port" in busy.stdout
    sender = None
    try:
        first = copy("start")
        assert first.returncode == 0, first.stdout + first.stderr
        assert f"http://127.0.0.1:{copy.port}" in first.stdout
        pid = (tmp_path / "my data" / "app.pid").read_text().split()[0]
        assert copy("start").returncode == 0 and (tmp_path / "my data" / "app.pid").read_text().split()[0] == pid  # not two times
        assert "App: running" in copy("status").stdout and "Sender: not working" in copy("status").stdout
        assert "Another copy" in copy("start", BRAIN_HOME=str(tmp_path / "second")).stdout
        assert "home " + str(tmp_path / "my data") in (tmp_path / "my data" / "logs" / "app.log").read_text()
        sender = subprocess.Popen(
            [str(python), "-m", "brain.sender"], env=copy.env | {"PYTHONPATH": str(copy.root / "src")}, stdout=subprocess.PIPE, text=True
        )
        assert sender.stdout.readline() == "up\n"
        assert "Sender: working" in copy("status").stdout
        assert "Sender: not working" in copy("status", BRAIN_HOME=str(tmp_path / "second")).stdout
        done = copy("stop")
        assert "The app is stopped." in done.stdout and "Note: the Sender" in done.stdout
        assert sender.wait(10) != 0
    finally:
        copy("stop")
        if sender:
            sender.kill()
            sender.wait()
            sender.stdout.close()
    assert not copy.opened() and not copy.built.exists()  # BRAIN_NO_OPEN
    assert "App: not running" in copy("status").stdout
    assert "was not running" in copy("stop").stdout


@MAC
def test_stop_never_ends_a_stranger(copy, tmp_path):
    stranger = subprocess.Popen(["/bin/sleep", "30"])
    try:
        (tmp_path / "my data").mkdir()
        (tmp_path / "my data" / "app.pid").write_text(f"{stranger.pid}\n{copy.port}\n")
        assert "was not running" in copy("stop").stdout
        assert stranger.poll() is None
    finally:
        stranger.kill()
        stranger.wait()


@MAC
def test_stop_closes_only_our_window(copy):
    window = program(copy.root / BUNDLE / INSIDE, "#!/bin/bash\nwhile :; do sleep 0.2; done\n")
    copy.data.mkdir()
    ours = subprocess.Popen([str(window)])
    stranger = subprocess.Popen(["/bin/sleep", "60"])
    try:
        (copy.data / "window.pid").write_text(f"{stranger.pid}\n")
        assert "was not running" in copy("stop").stdout
        assert stranger.poll() is None and ours.poll() is None
        (copy.data / "window.pid").write_text(f"{ours.pid}\n")
        assert copy("stop").returncode == 0
        assert ours.wait(10) != 0 and stranger.poll() is None
    finally:
        for process in (ours, stranger):
            process.kill()
            process.wait()


@OUR_PYTHON
def test_start_opens_the_window(copy):
    copy.python()
    first = copy("start", BRAIN_NO_OPEN="", BRAIN_NO_SEND="1")
    assert first.returncode == 0, first.stdout + first.stderr
    assert "Perimystic Sales SQ is open in its own window." in first.stdout and "http" not in first.stdout
    assert copy.built.read_text() == "built\n"  # it was missing
    (call,) = copy.opened()
    given = {call[n + 1] for n, word in enumerate(call) if word == "--env"}
    assert given == {f"BRAIN_HOME={copy.data}", f"BRAIN_PORT={copy.port}", "BRAIN_NO_SEND=1"}
    assert "-n" in call and str(copy.root.resolve() / BUNDLE) in call
    said = health(copy.port)
    assert (said["home"], said["no_send"]) == (str(copy.data), "1")
    window, server = ((copy.data / name).read_text().split()[0] for name in ("window.pid", "app.pid"))

    again = copy("start", BRAIN_NO_OPEN="", BRAIN_NO_SEND="1")  # it may already run without that setting
    assert again.returncode == 1 and "./sales-sq stop" in again.stdout + again.stderr and len(copy.opened()) == 1
    assert copy("start", BRAIN_NO_OPEN="").returncode == 0
    call = copy.opened()[1]
    assert "-n" not in call and str(copy.root.resolve() / BUNDLE) in call and "BRAIN_NO_SEND" not in " ".join(call)
    assert copy.built.read_text() == "built\n" and (copy.data / "app.pid").read_text().split()[0] == server
    assert "http" not in (copy.fake / "open.log").read_text()

    assert alive(window) and alive(server)
    assert "The app is stopped." in copy("stop").stdout
    assert not alive(window) and not alive(server)
    assert "App: not running" in copy("status").stdout


@OUR_PYTHON
def test_a_short_data_path_reaches_the_window(copy, tmp_path):
    copy.python()
    done = copy("start", BRAIN_NO_OPEN="", BRAIN_HOME="short data")
    assert done.returncode == 0, done.stdout + done.stderr
    assert health(copy.port)["home"] == str(tmp_path / "short data")
    copy("stop", BRAIN_HOME="short data")


@OUR_PYTHON
def test_no_send_with_only_the_window_or_only_the_app(copy):
    copy.python()
    window = subprocess.Popen([str(program(copy.root / BUNDLE / INSIDE, "#!/bin/bash\nwhile :; do sleep 0.2; done\n"))])
    try:
        copy.data.mkdir()
        (copy.data / "window.pid").write_text(f"{window.pid}\n")
        done = copy("start", BRAIN_NO_OPEN="", BRAIN_NO_SEND="1")
        assert done.returncode == 1 and "./sales-sq stop" in done.stdout + done.stderr
    finally:
        window.kill()
        window.wait()
    assert copy("start").returncode == 0
    done = copy("start", BRAIN_NO_OPEN="", BRAIN_NO_SEND="1")
    assert done.returncode == 1 and "./sales-sq stop" in done.stdout + done.stderr
    assert not copy.opened()
    copy("stop")


@OUR_PYTHON
def test_start_opens_nothing_when_it_cannot(copy):
    assert copy("start", BRAIN_NO_OPEN="").returncode == 1  # not installed
    copy.python()
    with socket.socket() as other:
        other.bind(("127.0.0.1", copy.port))
        other.listen()
        busy = copy("start", BRAIN_NO_OPEN="")
    assert busy.returncode == 1 and "Another program uses port" in busy.stdout
    assert not copy.built.exists()
    (copy.root / "macapp" / "fails").touch()
    assert copy("start", BRAIN_NO_OPEN="").returncode == 1
    assert copy.built.read_text() == "built\n" and not copy.opened()
    (copy.root / "macapp" / "fails").unlink()
    (copy.fake / "open.fails").touch()
    done = copy("start", BRAIN_NO_OPEN="")
    assert done.returncode == 1 and done.stdout.strip() and "http" not in done.stdout + done.stderr
    assert len(copy.opened()) == 1 and "http" not in (copy.fake / "open.log").read_text()


@OUR_PYTHON
def test_serve(copy, tmp_path):
    copy.python()
    with socket.socket() as other:
        other.bind(("127.0.0.1", copy.port))
        other.listen()
        assert copy("serve").returncode == 1
    with open(tmp_path / "serve.log", "w") as log:
        served = subprocess.Popen(["/bin/bash", str(copy.root / "sales-sq"), "serve"], env=copy.env, stdout=log, stderr=log)
    try:
        for _ in range(100):
            if "App: running" in copy("status").stdout or served.poll() is not None:
                break
            time.sleep(0.1)
        assert served.poll() is None, (tmp_path / "serve.log").read_text()
        assert (copy.data / "app.pid").read_text().split() == [str(served.pid), str(copy.port)]  # the same process
        assert health(copy.port)["home"] == str(copy.data)
        assert copy("serve").returncode == 1 and served.poll() is None
        assert "The app is stopped." in copy("stop").stdout
        assert served.wait(10) != 0 and not copy.opened()
    finally:
        served.kill()
        served.wait()


# A pretend program that says what it got.
GOT = """
import json, os, sys
mask = os.umask(0)
env = {name: os.environ.get(name) for name in ("BRAIN_HOME", "PYTHONPATH", "PYTHONDONTWRITEBYTECODE")}
print(json.dumps({"program": os.path.basename(__file__), "words": sys.argv[1:], "stdin": sys.stdin.read(), "mask": mask, **env}))
sys.exit(2)
"""


@pytest.mark.parametrize("word", ["agent", "mcp"])
def test_the_commands_for_agents(copy, tmp_path, word):
    def run(*words, **more):
        return subprocess.run(["/bin/bash", "my apps/sales sq/sales-sq", word, *words], env=copy.env | more, input="two\nlines", capture_output=True,
                              text=True, timeout=60, check=False, cwd=tmp_path)  # fmt: skip

    assert re.search(rf"^  \./sales-sq {word} +\w", copy("help").stdout, re.M)
    done = run("status")
    assert done.returncode == 1 and "Install.command" in done.stdout  # not installed
    copy.python()
    (copy.root / "src" / "brain" / f"{word}.py").write_text(GOT)
    done = run("answer", "--boxes", '{"offer": "two  words"}', "", "*")
    assert done.returncode == 2 and done.stderr == ""  # the code of the program itself
    assert json.loads(done.stdout) == {
        "program": f"{word}.py", "words": ["answer", "--boxes", '{"offer": "two  words"}', "", "*"], "stdin": "two\nlines", "mask": 0o077,
        "BRAIN_HOME": str(copy.data), "PYTHONPATH": str(copy.root.resolve() / "src"), "PYTHONDONTWRITEBYTECODE": "1",
    }  # fmt: skip
    done = run(BRAIN_HOME="short data")
    assert json.loads(done.stdout)["words"] == [] and json.loads(done.stdout)["BRAIN_HOME"] == str(tmp_path / "short data")
    assert not copy.data.exists() and not (tmp_path / "short data").exists() and not copy.opened() and not copy.built.exists()


def test_the_daily_work_rests_while_the_app_is_open_and_after_a_stop(copy):
    """The helper of the switch in Settings starts this each half hour."""
    copy.python()
    (copy.root / "src" / "brain" / "daily.py").write_text(GOT.replace("sys.stdin.read()", "''"))
    done = copy("daily")
    assert done.returncode == 2 and json.loads(done.stdout)["BRAIN_HOME"] == str(copy.data) and json.loads(done.stdout)["mask"] == 0o077
    copy("start")
    done = copy("daily")
    assert (done.returncode, done.stdout) == (0, "") and (copy.data / "helper.seen").exists()  # Settings sees that it works
    copy("stop")
    done = copy("daily")  # stop means stop, also for the helper
    assert (done.returncode, done.stdout) == (0, "")
    copy("start")
    assert not (copy.data / "stopped").exists()


@pytest.mark.skipif(not (ROOT / ".venv" / "bin" / "python").exists(), reason="needs the installed app")
def test_the_list_of_commands_is_what_the_program_says(tmp_path):
    """The only command that a test runs with the real launcher. It needs no data folder and makes none."""
    env = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(tmp_path), "BRAIN_HOME": str(tmp_path / "none")}
    done = subprocess.run(["/bin/bash", str(ROOT / "sales-sq"), "agent", "help"], env=env, capture_output=True, text=True, timeout=60, check=False)
    assert (done.returncode, done.stderr) == (0, "") and done.stdout == (ROOT / "connect" / "commands.json").read_text(encoding="utf-8")
    assert not (tmp_path / "none").exists()


def test_the_installer_does_not_clear_its_own_settings():
    """It clears every UV_ and PYTHON name of the user's Mac, so nothing set above that line may start like that."""
    above, cleared, _ = (ROOT / "install.sh").read_text(encoding="utf-8").partition("for name in ${!UV_@} ${!PYTHON@}")
    assert cleared
    assert not re.findall(r"^\s*(?:export )?((?:UV_|PYTHON)\w*)=", above, re.M)


def test_a_backup_comes_back_only_while_nothing_runs(copy, tmp_path):
    copy.python()
    (copy.root / "src" / "brain" / "backup.py").write_text(GOT)
    assert copy("restore").returncode == 2 and "Write the name of the zip file" in copy("restore").stdout
    copy.data.mkdir()
    done = copy("restore", "old data.zip")  # the name counts from the folder where you type it
    assert json.loads(done.stdout)["words"] == ["restore", str(tmp_path.resolve() / "old data.zip")] and (copy.data / "stopped").exists()
    copy("start")
    done = copy("restore", "old data.zip")
    assert done.returncode == 1 and "./sales-sq stop first" in done.stdout


def test_the_doctor_starts_the_check(copy):
    copy.python()
    (copy.root / "src" / "brain" / "checks.py").write_text(GOT)
    assert json.loads(copy("doctor").stdout)["program"] == "checks.py"
