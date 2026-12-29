"""The files of the call assistant: the setup, the lock file, the voice helper. Nothing is downloaded, built or opened here."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
JOINER = ROOT / "joiner"
SETUP = JOINER / "setup.sh"
SKIP = {"node_modules", "models", "test-out"}
MAC = pytest.mark.skipif(sys.platform != "darwin", reason="needs a Mac")
PARTS = ["Node", "the packages", "the listening models", "the voice helper"]


def files():
    for folder, inside, names in os.walk(JOINER):
        inside[:] = [d for d in inside if d not in SKIP]
        yield from (Path(folder) / n for n in names if n != ".DS_Store")


def program(file, text):
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text("#!/bin/bash\n" + text, encoding="utf-8")
    file.chmod(0o755)
    return file


@pytest.fixture
def copy(tmp_path):
    """A copy of the setup on a pretend Mac: every tool that could download or build only writes down that it was asked."""
    root = tmp_path / "sales sq"
    shutil.copytree(JOINER, root / "joiner", ignore=shutil.ignore_patterns(*SKIP))
    chrome = tmp_path / "Google Chrome.app"
    chrome.mkdir()
    text = SETUP.read_text(encoding="utf-8")
    assert text.count('CHROME="/Applications/Google Chrome.app"') == 1
    (root / "joiner" / "setup.sh").write_text(text.replace("/Applications/Google Chrome.app", str(chrome)), encoding="utf-8")
    tools = tmp_path / "bin"
    program(tools / "sw_vers", "echo 13.5\n")
    program(tools / "xcode-select", '[ "$*" = "-p" ]\n')
    program(tools / "xcrun", 'case "$*" in "--find swiftc") ;; "--show-sdk-version") echo 26.5 ;; *) exit 1 ;; esac\n')
    program(tools / "curl", 'echo "$*" >> "${0%/*}/asked"\nexit 1\n')
    program(tools / "codesign", "exit 1\n")
    return root


def run(root, *words, **more):
    env = {"PATH": f"{root.parent / 'bin'}:/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(root.parent), **more}
    done = subprocess.run(["/bin/bash", str(root / "joiner" / "setup.sh"), *words], env=env, capture_output=True, text=True, timeout=60, check=False)
    return done.returncode, (done.stdout + done.stderr).strip()


def asked(root):
    file = root.parent / "bin" / "asked"
    return file.read_text(encoding="utf-8").splitlines() if file.exists() else []


# What stands in the files ----------------------------------------------------------------------------------------------


def test_the_script_is_valid():
    text = SETUP.read_text(encoding="utf-8")
    assert text.startswith("#!/bin/bash\n") and os.access(SETUP, os.X_OK) and "set -euo pipefail" in text
    done = subprocess.run(["/bin/bash", "-n", str(SETUP)], capture_output=True, text=True, check=False)
    assert (done.returncode, done.stderr) == (0, "")
    assert not re.search(r"\bsudo (?!, )\w|\.zshrc|\.zprofile|\bmapfile\b|declare -A|\beval\b", text.replace("without sudo, as", ""))
    steps = re.findall(r'^echo "Step (\d) of (\d): ', text, re.M)
    assert steps == [(str(n), "5") for n in range(1, 6)] and text.rstrip().endswith('echo "Ready."')


def test_every_download_is_pinned():
    text = SETUP.read_text(encoding="utf-8")
    sums = re.findall(r'^\w+_SHA256\w*="([0-9a-f]{64})"$', text, re.M)
    assert len(sums) == len(set(sums)) == 5
    calls = re.findall(r"^\s*download (.+)$", text, re.M)
    assert len(calls) == 4 and all(re.search(r'"\$(want|WORDS_SHA256|SPEECH_SHA256|TURN_SHA256)"$', c) for c in calls)
    assert "http://" not in text
    assert set(re.findall(r"https://([\w.]+)", text)) == {"nodejs.org", "github.com", "huggingface.co", "registry.npmjs.org"}
    assert re.search(r"/smart-turn-v3/resolve/[0-9a-f]{40}/", text)  # one exact state, not "main"
    assert text.index('[ "$(sum "$2")" = "$3" ]') < text.index("tar -x")
    assert "ci --ignore-scripts" in text and not re.search(r"npm (install|i) |npx ", text)


def test_the_lock_file_fits():
    package, lock = (json.loads((JOINER / n).read_text(encoding="utf-8")) for n in ("package.json", "package-lock.json"))
    assert package["private"] is True and package["license"] == "MIT"
    assert set(package["dependencies"]) == {"playwright-core", "sherpa-onnx-node", "@micdrop/smart-turn", "onnxruntime-node"}
    assert all(re.fullmatch(r"\d+\.\d+\.\d+", v) for v in package["dependencies"].values())  # one exact version
    assert lock["packages"][""]["dependencies"] == package["dependencies"]
    parts = {k: v for k, v in lock["packages"].items() if k}
    assert all(v["resolved"].startswith("https://registry.npmjs.org/") and v["integrity"].startswith("sha512-") for v in parts.values())
    for name, version in package["dependencies"].items():
        assert parts[f"node_modules/{name}"]["version"] == version
    listed = (JOINER / "THIRD-PARTY.md").read_text(encoding="utf-8")
    for key, part in parts.items():
        assert re.search(rf"^\| {re.escape(key.removeprefix('node_modules/'))} \| {re.escape(part['version'])} \| {re.escape(part['license'])} \|", listed, re.M), key
    assert re.search(r'^NODE_NUMBER="([\d.]+)"', SETUP.read_text(encoding="utf-8"), re.M).group(1) in listed


def test_nothing_private_is_in_the_folder():
    seen = 0
    for file in files():
        text = file.read_text(encoding="utf-8")
        seen += 1
        assert not re.search(r"/Users/|~/[A-Z]", text, re.I), file
        ours = re.findall(r"perimystic[\w -]{0,9}", text, re.I)
        assert all(re.match(r"perimystic[ -]sales[ -]sq", w, re.I) for w in ours), (file, ours)
        # a key: known beginnings, a private key, or a long value behind a word like "token"
        assert not re.search(r"\b(gsk_|sk-|AIza|ghp_|github_pat_|xox[abp]-|hf_)[\w-]{10,}|BEGIN [A-Z ]*PRIVATE KEY", text), file
        assert not re.search(r"(api_?key|token|secret|password)['\"]?\s*[:=]\s*['\"][\w-]{12,}", text, re.I), file
        mails = re.findall(r"[\w.+-]+@([\w.-]+\.[a-z]{2,})\b", text)
        assert all(re.search(r"(^|\.)example\.(com|org)$", m) for m in mails), (file, mails)
    assert seen > 6


def test_the_helper_has_a_neutral_name_and_is_honest():
    swift = (JOINER / "native" / "meetspeech" / "main.swift").read_text(encoding="utf-8")
    plist = (JOINER / "native" / "meetspeech" / "Info.plist").read_text(encoding="utf-8")
    assert "<string>local.salessq.meetspeech</string>" in plist and "Microphone" not in plist
    assert "import Network" not in swift and "URLSession" not in swift and "http" not in swift
    # Everything that only macOS 26 knows stands behind both checks.
    inside = False
    for line in swift.splitlines():
        if line.startswith("#if HAS_TRANSCRIBER"):
            inside = True
        elif line.startswith(("#else", "#endif")):
            inside = False
        code = line.split("//")[0]
        assert inside or not re.search(r"SpeechTranscriber|SpeechAnalyzer|AnalyzerInput|AnalysisContext", code), line
    assert "@available(macOS 26.0, *)\nfunc runSTT" in swift and "needs macOS 26" in swift


def test_git_leaves_the_parts_out():
    lines = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert {"joiner/node_modules/", "joiner/models/", ".tools/"} <= set(lines)


# What the setup does ---------------------------------------------------------------------------------------------------


@MAC
def test_check_says_what_is_missing_in_one_line(copy):
    before = sorted(copy.rglob("*"))
    assert run(copy, "--check") == (1, f"Missing: {', '.join(PARTS)}.")
    (copy.parent / "Google Chrome.app").rmdir()
    program(copy.parent / "bin" / "sw_vers", "echo 13.4.1\n")
    assert run(copy, "--check") == (1, f"Missing: macOS 13.5 or newer, Google Chrome, {', '.join(PARTS)}.")
    assert sorted(copy.rglob("*")) == before and asked(copy) == []  # it only looks


@MAC
def test_check_sees_a_changed_part(copy):
    """Every part is a pretend one, with the mark that the setup gives it."""
    number = re.search(r'^NODE_NUMBER="([\d.]+)"', SETUP.read_text(encoding="utf-8"), re.M).group(1)
    program(copy / ".tools" / "node" / "bin" / "node", f"echo v{number}\n")
    assert run(copy, "--check")[1] == f"Missing: {', '.join(PARTS[1:])}."
    script = copy / "joiner" / "setup.sh"
    text = re.sub(r'(?s)^MODELS=".*?"$', 'MODELS="$(printf hi | shasum -a 256 | cut -d" " -f1)  vad/one.onnx"', script.read_text(encoding="utf-8"), flags=re.M)
    script.write_text(text, encoding="utf-8")
    (copy / "joiner" / "models" / "vad").mkdir(parents=True)
    (copy / "joiner" / "models" / "vad" / "one.onnx").write_text("hi", encoding="utf-8")
    assert run(copy, "--check")[1] == f"Missing: {', '.join([PARTS[1], PARTS[3]])}."
    # The marks, made with the lines of the script itself.
    marks = re.search(r"(?s)^sum\(\).*?^have_helper[^\n]*$", text, re.M).group(0)
    head = re.search(r"(?s)^JOINER=.*?^SOURCE=[^\n]*$", text, re.M).group(0).replace("${BASH_SOURCE[0]}", str(script))
    chip = re.search(r"^if \[ \"\$\(uname -m\)\".*$", text, re.M).group(0)
    program(copy / "mark.sh", f'{head}\n{chip}\n{marks}\nmkdir -p "$JOINER/node_modules"\npackages_mark > "$JOINER/node_modules/.sales-sq"\n'
            'cp "$NODE" "$HELPER"\nhelper_mark > "$HELPER.built"\n')  # fmt: skip
    subprocess.run(["/bin/bash", str(copy / "mark.sh")], check=True, timeout=30)
    assert run(copy, "--check") == (0, "ready")
    (copy / "joiner" / "models" / "vad" / "one.onnx").write_text("changed", encoding="utf-8")
    assert run(copy, "--check") == (1, "Missing: the listening models.")
    with (copy / "joiner" / "native" / "meetspeech" / "main.swift").open("a", encoding="utf-8") as f:
        f.write("// new\n")
    assert run(copy, "--check") == (1, "Missing: the listening models, the voice helper.")
    assert asked(copy) == []


@MAC
@pytest.mark.parametrize("tool,said", [("chrome", "google.com/chrome"), ("select", "xcode-select --install"), ("old", "macOS 13.5 or newer")])
def test_it_looks_before_it_downloads(copy, tool, said):
    if tool == "chrome":
        (copy.parent / "Google Chrome.app").rmdir()
    if tool == "select":
        program(copy.parent / "bin" / "xcode-select", "exit 1\n")
    if tool == "old":
        program(copy.parent / "bin" / "sw_vers", "echo 12.7\n")
    code, text = run(copy)
    assert code == 1 and said in text and "Step 1" not in text
    assert asked(copy) == [] and not (copy / ".tools").exists()


@MAC
def test_no_internet_is_said_in_plain_words(copy):
    code, text = run(copy)
    assert code == 1 and text.startswith("Step 1 of 5: ") and "There is no internet" in text and "Step 2" not in text
    assert "https://nodejs.org/dist/" in asked(copy)[0]
    assert sorted(f.name for f in (copy / ".tools").iterdir()) == ["meet-setup.log"]  # nothing is left over


@MAC
def test_a_wrong_download_is_thrown_away(copy):
    program(copy.parent / "bin" / "curl", 'while [ $# -gt 0 ]; do [ "$1" = "-o" ] && echo wrong > "$2"; shift; done\n')
    code, text = run(copy)
    assert code == 1 and "not the right file" in text
    assert sorted(f.name for f in (copy / ".tools").iterdir()) == ["meet-setup.log"]


@MAC
def test_only_one_setup_at_a_time(copy):
    lock = copy / ".tools" / "meet-setup.lock"
    lock.mkdir(parents=True)
    other = subprocess.Popen(["/bin/bash", "-c", "sleep 30; true", "setup.sh"])
    try:
        (lock / "pid").write_text(f"{other.pid}\n", encoding="utf-8")
        code, text = run(copy)
        assert code == 1 and "running already" in text and "Step 1" not in text and lock.exists()
    finally:
        other.kill()
        other.wait()
    (copy / ".tools" / "meet-part.old").mkdir()  # that setup is gone, so the next one cleans up and starts
    code, text = run(copy)
    assert "Step 1 of 5" in text and not lock.exists() and not (copy / ".tools" / "meet-part.old").exists()


# The launcher ----------------------------------------------------------------------------------------------------------


def test_the_launcher_has_both_commands(tmp_path):
    root = tmp_path / "sales sq"
    (root / "joiner").mkdir(parents=True)
    shutil.copy2(ROOT / "sales-sq", root / "sales-sq")
    program(root / "joiner" / "setup.sh", 'echo "setup $*"\n')

    def say(*words):
        env = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(tmp_path), "BRAIN_HOME": str(tmp_path / "home"), "NODE_OPTIONS": "--no"}
        done = subprocess.run(["/bin/bash", str(root / "sales-sq"), *words], env=env, capture_output=True, text=True, timeout=30, check=False)
        return done.returncode, done.stdout.strip()

    assert "meet-setup" in say("help")[1] and "test-calls" in say("help")[1]
    assert say("meet-setup") == (0, "setup") and say("meet-setup", "--check") == (0, "setup --check")
    assert say("meet-setup", "--other")[0] == 2
    code, text = say("test-calls")
    assert code == 1 and "meet-setup first" in text
    program(root / ".tools" / "node" / "bin" / "node", 'echo "$* | ${BRAIN_NO_SEND:-} ${BRAIN_HOME:-none} ${NODE_OPTIONS:-none}"\n')
    (root / "joiner" / "node_modules").mkdir()
    (root / "joiner" / "test").mkdir()
    (root / "joiner" / "test" / "one.test.mjs").touch()
    assert say("test-calls") == (0, "--test --test-concurrency=2 test/one.test.mjs | 1 none none")
