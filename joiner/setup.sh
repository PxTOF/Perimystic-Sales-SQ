#!/bin/bash
# Gets the parts that the call assistant needs. All of them are free and need no account.
# Everything it downloads stays in this folder (.tools, joiner/node_modules and joiner/models). You can run it again at any time.
# With --check it only looks. It says "ready" or what is missing, in one line, and downloads nothing.
set -euo pipefail

NODE_NUMBER="26.15.1"  # the long term release of 17 Dec 2026, nodejs.org
NODE_SHA256_APPLE="61736b6519adcc3142aba5a7cffe0763cd750f96b58a27ea4c95f109d9fe6515"
NODE_SHA256_INTEL="e03baed9ebdf74d98987bff133984d3546458ace517fe6669c6e995ff0c61a32"
WORDS="sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01"
WORDS_URL="https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models/$WORDS.tar.bz2"
WORDS_SHA256="f170013b4716e41b62b9bfd809687c207cef798ef9bc6534d524e17af9b6561a"
SPEECH_URL="https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx"
SPEECH_SHA256="9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6"
TURN_URL="https://huggingface.co/pipecat-ai/smart-turn-v3/resolve/f766f81d3cfdf7737ac64aad813d91bbfd56bf93/smart-turn-v3.2-cpu.onnx"
TURN_SHA256="2bb026316b14a660486a75b1733cd3fbab8c2fd0314dc9af7be49f8cca967e4f"
# The files of the models that are used, and what must be in them.
MODELS="1e721676515bcd42a186979733981213c66c80db680e1cc582dfedf3be76e678  kws/$WORDS/encoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx
e40ff43297abe815e8898494c17e71bba2152d9d40fa3eb803f75d0f7533329a  kws/$WORDS/decoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx
eae9da0c7e1e6c6a3f4cc42d167899c388f6c6701b94cb96320e4f55df79624c  kws/$WORDS/joiner-epoch-12-avg-2-chunk-16-left-64.int8.onnx
fd2ded4050a55d2b1578870ba8697d02371980217806b7558bd0a5cc60f3ba53  kws/$WORDS/tokens.txt
c8a2a0129c4ab8e463164c142f82d25649661b122c8cd0b7aab5c9e80b90ad24  kws/$WORDS/bpe.model
$SPEECH_SHA256  vad/silero_vad.onnx
$TURN_SHA256  turn/smart-turn-v3.2-cpu.onnx"
NEED_KB=1048576  # 1 GB
CHROME="/Applications/Google Chrome.app"

told=""
part=""
lock=""
fail() { told=1; echo; echo "$1"; exit 1; }
finish() {
  code=$?
  if [ -n "$part" ]; then rm -rf "$part"; fi
  if [ -n "$lock" ]; then rm -rf "$lock"; fi
  if [ "$code" -ne 0 ] && [ -z "$told" ]; then echo; echo "The setup stopped before the end. Run it again."; fi
}
trap finish EXIT
trap 'exit 130' INT TERM HUP

[ "$(uname -s)" = "Darwin" ] || fail "The call assistant works only on a Mac."

unset CDPATH
JOINER="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
ROOT="$(dirname "$JOINER")"
TOOLS="$ROOT/.tools"
LOG="$TOOLS/meet-setup.log"
NODE="$TOOLS/node/bin/node"
HELPER="$TOOLS/meetspeech"
SOURCE="$JOINER/native/meetspeech"
unset NODE_OPTIONS NODE_PATH

if [ "$(uname -m)" = "arm64" ] || [ "$(sysctl -n hw.optional.arm64 2>/dev/null || true)" = "1" ]; then chip="arm64"; else chip="x64"; fi

new_enough() {  # macOS 13.5, because Node needs it
  local major minor rest
  IFS=. read -r major minor rest <<< "$(sw_vers -productVersion)"
  [ "$major" -gt 13 ] || { [ "$major" -eq 13 ] && [ "${minor:-0}" -ge 5 ]; }
}
sum() { shasum -a 256 "$1" | cut -d' ' -f1; }
have_node() { [ "$("$NODE" --version 2>/dev/null || true)" = "v$NODE_NUMBER" ]; }
packages_mark() { echo "$(sum "$JOINER/package-lock.json") $chip"; }
have_packages() { [ "$(cat "$JOINER/node_modules/.sales-sq" 2>/dev/null || true)" = "$(packages_mark)" ]; }
have_models() { [ -d "$JOINER/models" ] && (cd "$JOINER/models" && printf '%s\n' "$MODELS" | shasum -a 256 -c - >/dev/null 2>&1); }
helper_mark() { cat "$SOURCE/main.swift" "$SOURCE/Info.plist" | shasum -a 256 | cut -d' ' -f1; }
have_helper() { [ -x "$HELPER" ] && [ "$(sed -n 1p "$HELPER.built" 2>/dev/null || true)" = "$(helper_mark)" ]; }

if [ "${1:-}" = "--check" ]; then
  missing=""
  miss() { missing="${missing:+$missing, }$1"; }
  new_enough || miss "macOS 13.5 or newer"
  [ -d "$CHROME" ] || miss "Google Chrome"
  have_node || miss "Node"
  have_packages || miss "the packages"
  have_models || miss "the listening models"
  have_helper || miss "the voice helper"
  told=1
  if [ -z "$missing" ]; then echo "ready"; exit 0; fi
  echo "Missing: $missing."
  exit 1
fi
[ $# -eq 0 ] || fail "Run this alone, or with --check."

[ "$(id -u)" -ne 0 ] || fail "Run this without sudo, as your normal user."
new_enough || fail "The call assistant needs macOS 13.5 or newer. Update your Mac first."
for file in package.json package-lock.json bin/check-parts.mjs native/meetspeech/main.swift native/meetspeech/Info.plist; do
  [ -f "$JOINER/$file" ] || fail "A part of the app is missing (joiner/$file). Download the whole folder again."
done
[ -d "$CHROME" ] || fail "Google Chrome is not in your Applications folder. Get it for free at google.com/chrome, move it to Applications, then try again."
if ! xcode-select -p >/dev/null 2>&1 || ! xcrun --find swiftc >/dev/null 2>&1; then
  fail "Your Mac needs the free Command Line Tools of Apple. Open the app Terminal, type xcode-select --install and press Return. Wait until it is done, then try again."
fi
mkdir -p "$TOOLS" 2>/dev/null || fail "This folder cannot be written to. Move it to your home folder and try again."

# Only one setup at a time.
if ! mkdir "$TOOLS/meet-setup.lock" 2>/dev/null; then
  other="$(cat "$TOOLS/meet-setup.lock/pid" 2>/dev/null || true)"
  case "$(ps -ww -p "${other:-0}" -o command= 2>/dev/null || true)" in
    *setup.sh*) fail "The setup is running already. Wait until it is done." ;;
  esac
  rm -rf "$TOOLS/meet-setup.lock" "$TOOLS"/meet-part.*  # left over from a setup that was stopped
  mkdir "$TOOLS/meet-setup.lock" 2>/dev/null || fail "The setup is running already. Wait until it is done."
fi
lock="$TOOLS/meet-setup.lock"
echo "$$" > "$lock/pid"
: > "$LOG" || fail "This folder cannot be written to. Move it to your home folder and try again."

# The number before the "%" is the free space. The name of the disk may hold spaces.
free="$(df -Pk "$ROOT" | awk 'NR==2 { for (i = 2; i <= NF; i++) if ($i ~ /^[0-9]+%$/) { print $(i-1); exit } }')"
[ "${free:-0}" -ge "$NEED_KB" ] || fail "There is too little free space. Make 1 GB free and try again."

# Settings of another npm on this Mac do not count here.
for name in ${!npm_config_@} ${!NPM_CONFIG_@}; do unset "$name"; done
export npm_config_userconfig=/dev/null npm_config_cache="$TOOLS/npm-cache"
export npm_config_registry="https://registry.npmjs.org/" npm_config_update_notifier=false

# Says in one sentence why a download or a step failed.
problem() {
  if grep -qi "no space left\|ENOSPC" "$LOG"; then fail "The disk is full. Make 1 GB free and try again."; fi
  if ! curl -fsS -m 15 -o /dev/null "https://registry.npmjs.org/-/ping" 2>/dev/null; then
    fail "There is no internet, or it blocks the download. Check your internet and try again."
  fi
  fail "$1 Try again in some minutes. If it fails again, look in the file .tools/meet-setup.log."
}
download() {  # the address $1 to the file $2, which must have the checksum $3
  curl -fsSL --proto '=https' --proto-redir '=https' --tlsv1.2 --retry 3 --connect-timeout 20 -m 1200 -o "$2" "$1" 2>>"$LOG" \
    || problem "A download did not work."
  [ "$(sum "$2")" = "$3" ] || fail "The download is not the right file, so it was thrown away. Try again on another internet connection."
}
fresh() { part="$(mktemp -d "$TOOLS/meet-part.XXXXXX")"; }  # on the same disk, so the swap at the end is quick
done_with() { rm -rf "$part"; part=""; }

echo "Step 1 of 5: getting Node, the program that joins the call. It stays in this folder."
if ! have_node; then
  fresh
  if [ "$chip" = "arm64" ]; then want="$NODE_SHA256_APPLE"; else want="$NODE_SHA256_INTEL"; fi
  name="node-v$NODE_NUMBER-darwin-$chip"
  download "https://nodejs.org/dist/v$NODE_NUMBER/$name.tar.gz" "$part/node.tar.gz" "$want"
  tar -xzf "$part/node.tar.gz" -C "$part" "$name/bin" "$name/lib" "$name/LICENSE" 2>>"$LOG" || problem "Node could not be opened."
  rm -rf "$TOOLS/node"
  mv "$part/$name" "$TOOLS/node"
  done_with
  have_node || fail "Node was downloaded but does not start on this Mac. Look in the file .tools/meet-setup.log."
fi

echo "Step 2 of 5: getting the packages."
if ! have_packages; then
  fresh
  cp "$JOINER/package.json" "$JOINER/package-lock.json" "$part/"
  # Only what stands in the lock file, each with its checksum. No package may run a script of its own.
  (cd "$part" && PATH="$TOOLS/node/bin:$PATH" "$NODE" "$TOOLS/node/lib/node_modules/npm/bin/npm-cli.js" ci --ignore-scripts --omit=dev --no-audit --no-fund) \
    >>"$LOG" 2>&1 || problem "The packages did not download."
  for kind in "$part"/node_modules/onnxruntime-node/bin/napi-v*/*/*; do  # the parts for Windows, Linux and the other chip
    case "$kind" in */darwin/"$chip") ;; *) rm -rf "$kind" ;; esac
  done
  packages_mark > "$part/node_modules/.sales-sq"
  if [ -e "$JOINER/node_modules" ]; then mv "$JOINER/node_modules" "$part/old"; fi
  mv "$part/node_modules" "$JOINER/node_modules"
  done_with
  rm -rf "$TOOLS/npm-cache"  # not needed any more, and it is big. After a failed download it stays and helps the next try
fi

echo "Step 3 of 5: getting the listening models. They hear \"stop\" and the end of a sentence, on this Mac."
if ! have_models; then
  fresh
  mkdir -p "$part/models/kws" "$part/models/vad" "$part/models/turn"
  download "$WORDS_URL" "$part/words.tar.bz2" "$WORDS_SHA256"
  download "$SPEECH_URL" "$part/models/vad/silero_vad.onnx" "$SPEECH_SHA256"
  download "$TURN_URL" "$part/models/turn/smart-turn-v3.2-cpu.onnx" "$TURN_SHA256"
  end="epoch-12-avg-2-chunk-16-left-64.int8.onnx"
  tar -xjf "$part/words.tar.bz2" -C "$part/models/kws" "$WORDS/encoder-$end" "$WORDS/decoder-$end" "$WORDS/joiner-$end" \
    "$WORDS/tokens.txt" "$WORDS/bpe.model" "$WORDS/README.md" 2>>"$LOG" || problem "The listening models could not be opened."
  if [ -e "$JOINER/models" ]; then mv "$JOINER/models" "$part/old"; fi
  mv "$part/models" "$JOINER/models"
  done_with
  have_models || fail "The listening models are not the right ones. Try again."
fi

echo "Step 4 of 5: building the voice helper. This takes about a minute."
sdk="$(xcrun --show-sdk-version 2>>"$LOG" || true)"
if ! have_helper || [ "$(sed -n 2p "$HELPER.built")" != "$sdk" ]; then
  fresh
  # The transcriber of Apple is only in the developer tools for macOS 26 and newer. The voice needs no more than macOS 13.
  with=()
  case "${sdk%%.*}" in "" | *[!0-9]*) ;; *) if [ "${sdk%%.*}" -ge 26 ]; then with=(-D HAS_TRANSCRIBER); fi ;; esac
  if [ "$chip" = "arm64" ]; then target="arm64"; else target="x86_64"; fi
  build() {
    xcrun swiftc -O -module-cache-path "$part/cache" -target "$target-apple-macosx13.0" "$@" "$SOURCE/main.swift" -o "$part/meetspeech" \
      -Xlinker -sectcreate -Xlinker __TEXT -Xlinker __info_plist -Xlinker "$SOURCE/Info.plist" >>"$LOG" 2>&1
  }
  build ${with[@]+"${with[@]}"} || build \
    || fail "The voice helper could not be built. Update the Command Line Tools of Apple in System Settings, General, Software Update. Then try again."
  codesign --force --sign - --identifier local.salessq.meetspeech "$part/meetspeech" >>"$LOG" 2>&1 \
    || fail "The voice helper could not be signed. Look in the file .tools/meet-setup.log."
  rm -f "$HELPER.built"
  mv -f "$part/meetspeech" "$HELPER"
  printf '%s\n%s\n' "$(helper_mark)" "$sdk" > "$HELPER.built"
  done_with
fi

echo "Step 5 of 5: trying all parts one time. Nothing is played and nothing is opened."
said="$("$NODE" "$JOINER/bin/check-parts.mjs" "$JOINER/models" "$HELPER" 2>>"$LOG")" || {
  echo "$said" >> "$LOG"
  case "$said" in
    "no voice"*) fail "This Mac has no English voice. Add one in System Settings, Accessibility, Spoken Content, System Voice. Then try again." ;;
    *) fail "The parts are here but one of them does not work on this Mac. The reason is in the file .tools/meet-setup.log." ;;
  esac
}
echo "$said"
echo "Ready."
