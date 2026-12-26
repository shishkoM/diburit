#!/bin/bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
APP_NAME="DiburitBluetoothProbe"
APP="$ROOT/$APP_NAME.app"
BIN="$APP/Contents/MacOS"
RES="$APP/Contents/Resources"

echo "Building $APP_NAME for Apple Silicon..."
rm -rf "$APP"
mkdir -p "$BIN" "$RES"
cp "$ROOT/Info.plist" "$APP/Contents/Info.plist"

xcrun swiftc \
  -parse-as-library \
  -target arm64-apple-macos12.0 \
  -framework SwiftUI \
  -framework AppKit \
  -framework IOBluetooth \
  "$ROOT/Sources/BluetoothProbeApp.swift" \
  -o "$BIN/$APP_NAME"

chmod +x "$BIN/$APP_NAME"
codesign --force --deep --sign - "$APP" >/dev/null 2>&1 || true

echo
echo "Build completed: $APP"
echo "Run with: open \"$APP\""
