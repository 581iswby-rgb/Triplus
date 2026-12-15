#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
SRC="$SCRIPT_DIR/TriplusHUD.swift"
OUT_APP="${1:-$REPO_ROOT/dist/TriplusHUD.app}"

if ! command -v swiftc >/dev/null 2>&1; then
  echo "Error: swiftc not found. Install Xcode Command Line Tools first: xcode-select --install" >&2
  exit 1
fi

rm -rf "$OUT_APP"
mkdir -p "$OUT_APP/Contents/MacOS" "$OUT_APP/Contents/Resources/pylib"

# Bundle pure-stdlib triplus Python package inside the .app so it is 100% self-contained & relocatable
cp -R "$REPO_ROOT/src/triplus" "$OUT_APP/Contents/Resources/pylib/"
find "$OUT_APP/Contents/Resources/pylib" -name "__pycache__" -type d -exec rm -rf {} +

cat > "$OUT_APP/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleDevelopmentRegion</key>
  <string>en</string>
  <key>CFBundleExecutable</key>
  <string>TriplusHUD</string>
  <key>CFBundleIdentifier</key>
  <string>io.github.triplus.hud</string>
  <key>CFBundleInfoDictionaryVersion</key>
  <string>6.0</string>
  <key>CFBundleName</key>
  <string>TriplusHUD</string>
  <key>CFBundleDisplayName</key>
  <string>Triplus HUD</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>CFBundleShortVersionString</key>
  <string>1.0.0</string>
  <key>CFBundleVersion</key>
  <string>1</string>
  <key>LSMinimumSystemVersion</key>
  <string>14.0</string>
  <key>LSUIElement</key>
  <true/>
  <key>NSHighResolutionCapable</key>
  <true/>
</dict>
</plist>
PLIST

swiftc \
  -O \
  -framework AppKit \
  -framework SwiftUI \
  -framework Combine \
  "$SRC" \
  -o "$OUT_APP/Contents/MacOS/TriplusHUD"

codesign --force --deep --sign - "$OUT_APP" >/dev/null 2>&1 || true
echo "Built self-contained TriplusHUD.app: $OUT_APP"
file "$OUT_APP/Contents/MacOS/TriplusHUD"
