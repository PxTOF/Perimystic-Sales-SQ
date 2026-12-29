#!/bin/bash
# Builds "Perimystic Sales SQ.app" into the app folder. Safe to run again at any time.
# With --check it only looks if the tools of Apple are there.
set -euo pipefail

if ! xcode-select -p >/dev/null 2>&1 || ! xcrun --find swiftc >/dev/null 2>&1; then
  echo
  echo "The Mac app cannot be built yet. Your Mac needs the free Command Line Tools of Apple."
  echo "1. Open the app Terminal, type this and press Return:  xcode-select --install"
  echo "2. Press Install in the window that opens and wait until it is done."
  echo "3. Double-click Install.command again."
  exit 1
fi
if [ "${1:-}" = "--check" ]; then exit 0; fi

unset CDPATH
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
ROOT="$(dirname "$SRC")"
NAME="Perimystic Sales SQ.app"
DEST="$ROOT/$NAME"
TMP="$(mktemp -d "$ROOT/.build.XXXXXX")"  # on the same disk, so the swap at the end is quick
trap 'rm -rf "$TMP"' EXIT

APP="$TMP/$NAME"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"

echo "Compiling the app"
for chip in arm64 x86_64; do
  xcrun swiftc -O -target "$chip-apple-macosx13.0" "$SRC/main.swift" -o "$TMP/$chip"
done
xcrun lipo -create "$TMP/arm64" "$TMP/x86_64" -output "$APP/Contents/MacOS/PerimysticSalesSQ"

echo "Drawing the icon"
xcrun swiftc "$SRC/icon.swift" -o "$TMP/icon"
"$TMP/icon" "$TMP/AppIcon.iconset"
iconutil -c icns "$TMP/AppIcon.iconset" -o "$APP/Contents/Resources/AppIcon.icns"

# The app looks for its folder next to itself first. This path helps when only the app was moved.
cp "$SRC/Info.plist" "$APP/Contents/Info.plist"
plutil -replace SalesSQFolder -string "$ROOT" "$APP/Contents/Info.plist"
plutil -lint -s "$APP/Contents/Info.plist"

echo "Signing"
codesign --force --sign - "$APP"
codesign --verify --strict "$APP"

# Swap in only after everything above worked. Put the old one back if the move fails.
if [ -e "$DEST" ]; then mv "$DEST" "$TMP/old.app"; fi
if ! mv "$APP" "$DEST"; then
  if [ -e "$TMP/old.app" ]; then mv "$TMP/old.app" "$DEST"; fi
  echo "Could not put the new app in place." >&2
  exit 1
fi
touch "$DEST"
echo "Built $NAME"
