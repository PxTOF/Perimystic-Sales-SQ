#!/bin/bash
# Installs Perimystic Sales SQ. Everything it downloads stays in this folder (.tools and .venv).
# Your own data goes to ~/Perimystic-Sales-SQ-Data. You can run it again at any time, your data stays.
set -euo pipefail

HELPER_NUMBER="0.14.0"  # the official release of 17 Dec, github.com/astral-sh/uv
HELPER_SHA256_APPLE="9f29a3f22aff771cb5695eb5e3f77e359177e6d09ea0278b0aa3928ec6b63fb1"
HELPER_SHA256_INTEL="07fdb9ee2c47f75a690aa112499a47795d16f4d4c6003e1fb039d129a7f75f45"
NEED_KB=1048576  # 1 GB

told=""
part=""
fail() { told=1; echo; echo "$1"; exit 1; }
finish() {
  code=$?
  if [ -n "$part" ]; then rm -rf "$part"; fi
  if [ "$code" -ne 0 ] && [ -z "$told" ]; then echo; echo "The install stopped before the end. Run it again."; fi
}
trap finish EXIT
trap 'exit 130' INT TERM HUP

[ "$(uname -s)" = "Darwin" ] || fail "This installer works only on a Mac."
[ "$(id -u)" -ne 0 ] || fail "Run this without sudo, as your normal user."
major="$(sw_vers -productVersion | cut -d. -f1)"
[ "$major" -ge 13 ] || fail "This needs macOS 13 or newer. Update your Mac first."

unset CDPATH
cd "$(dirname "${BASH_SOURCE[0]}")"
ROOT="$(pwd -P)"
TOOLS="$ROOT/.tools"
LOG="$ROOT/install.log"
for file in pyproject.toml uv.lock src/brain/app.py starter macapp/build.sh; do
  [ -e "$file" ] || fail "A part of the app is missing ($file). Download the whole folder again."
done
# An open app keeps its old program but would get the new pages, and that does not fit together.
case "$(/bin/bash "$ROOT/sales-sq" status 2>/dev/null || true)" in
  *"App: running"* | *"Sender: working"*) fail "Perimystic Sales SQ is open. Close it first, or type ./sales-sq stop in Terminal, in this folder. Then run Install again." ;;
esac
{ mkdir -p "$TOOLS" && : > "$LOG"; } 2>/dev/null || fail "This folder cannot be written to. Move it to your home folder and try again."

# The number before the "%" is the free space. The name of the disk may hold spaces.
free="$(df -Pk "$ROOT" | awk 'NR==2 { for (i = 2; i <= NF; i++) if ($i ~ /^[0-9]+%$/) { print $(i-1); exit } }')"
[ "${free:-0}" -ge "$NEED_KB" ] || fail "There is too little free space. Make 1 GB free and try again."

# The app window is built on this Mac, so look for the tools of Apple before the long downloads.
/bin/bash "$ROOT/macapp/build.sh" --check || { told=1; exit 1; }

# Settings of another Python or uv on this Mac do not count here.
for name in ${!UV_@} ${!PYTHON@}; do unset "$name"; done
unset VIRTUAL_ENV CONDA_PREFIX
export UV_CACHE_DIR="$TOOLS/cache" UV_PYTHON_INSTALL_DIR="$TOOLS/python" UV_PYTHON_PREFERENCE="only-managed"
export UV_PYTHON_INSTALL_BIN=0 UV_PROJECT_ENVIRONMENT="$ROOT/.venv" UV_NO_PROGRESS=1
export XDG_CONFIG_HOME="$TOOLS/config" PYTHONDONTWRITEBYTECODE=1

# Says in one sentence why a download or an install step failed.
problem() {
  if grep -qi "no space left" "$LOG"; then fail "The disk is full. Make 1 GB free and try again."; fi
  if ! curl -fsS -m 15 -o /dev/null https://pypi.org/simple/pip/ 2>/dev/null; then
    fail "There is no internet, or it blocks the download. Check your internet and try again."
  fi
  fail "$1 Try again in some minutes. If it fails again, look in the file install.log."
}

echo "Installing Perimystic Sales SQ. This takes a few minutes."

echo "Step 1 of 5: getting the install helper."
if [ "$("$TOOLS/uv" --version 2>/dev/null | cut -d' ' -f2)" != "$HELPER_NUMBER" ]; then
  if [ "$(uname -m)" = "arm64" ] || [ "$(sysctl -n hw.optional.arm64 2>/dev/null || true)" = "1" ]; then
    kind="aarch64-apple-darwin"; want="$HELPER_SHA256_APPLE"
  else
    kind="x86_64-apple-darwin"; want="$HELPER_SHA256_INTEL"
  fi
  part="$(mktemp -d "$TOOLS/part.XXXXXX")"
  curl -fsSL --proto '=https' --proto-redir '=https' --tlsv1.2 --retry 3 --connect-timeout 20 -m 600 -o "$part/uv.tar.gz" \
    "https://github.com/astral-sh/uv/releases/download/$HELPER_NUMBER/uv-$kind.tar.gz" 2>>"$LOG" || problem "The install helper did not download."
  have="$(shasum -a 256 "$part/uv.tar.gz" | cut -d' ' -f1)"
  [ "$have" = "$want" ] || fail "The download is not the right file, so it was thrown away. Try again on another internet connection."
  tar -xzf "$part/uv.tar.gz" -C "$part" 2>>"$LOG" || problem "The install helper could not be opened."
  mv -f "$part/uv-$kind/uv" "$TOOLS/uv"
  rm -rf "$part"
  part=""
fi

echo "Step 2 of 5: getting Python. It stays in this folder."
"$TOOLS/uv" python install 3.12 >>"$LOG" 2>&1 || problem "Python did not install."

echo "Step 3 of 5: getting the parts of the app."
if [ -e "$ROOT/.venv" ] && ! "$ROOT/.venv/bin/python" -c "" 2>/dev/null; then
  rm -rf "$ROOT/.venv"  # the folder was moved, so it is made new
fi
"$TOOLS/uv" sync --frozen --no-dev --python 3.12 >>"$LOG" 2>&1 || problem "The parts of the app did not install."

echo "Step 4 of 5: making your private data folder."
export PYTHONPATH="$ROOT/src"
"$ROOT/.venv/bin/python" -c "from brain import db; db.first_run()" >>"$LOG" 2>&1 \
  || fail "Your data folder could not be made. Look in the file install.log."
"$ROOT/.venv/bin/python" -c "import brain.app" >>"$LOG" 2>&1 \
  || fail "The app was installed but does not open. Download the whole folder again and run the installer again."

echo "Step 5 of 5: building the Mac app. This takes about a minute."
/bin/bash "$ROOT/macapp/build.sh" >>"$LOG" 2>&1 \
  || fail "The Mac app could not be built. Update the Command Line Tools of Apple in System Settings, General, Software Update. Then run Install again. The reason is in the file install.log."

echo
echo "Perimystic Sales SQ is installed."
echo "To start it at any time, double-click Start.command. The app opens in its own Mac window and asks about your company."
