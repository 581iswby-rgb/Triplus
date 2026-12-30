#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
SRC="$SCRIPT_DIR/TriplusHUD.swift"
OUT_APP="${1:-$REPO_ROOT/dist/TriplusHUD.app}"

WIDGET_SRC="$SCRIPT_DIR/../TriplusWidget/TriplusWidget.swift"
APPEX="$OUT_APP/Contents/PlugIns/TriplusWidgetExtension.appex"
IDENTITY="${TRIPLUS_CODESIGN_IDENTITY:--}"
GROUP="${TRIPLUS_APP_GROUP:-}"
if [[ -n "$GROUP" && ! "$GROUP" =~ ^[A-Za-z0-9.-]+$ ]]; then
  echo "Invalid TRIPLUS_APP_GROUP" >&2
  exit 1
fi

if ! command -v swiftc >/dev/null 2>&1; then
  echo "Error: swiftc not found. Install Xcode Command Line Tools first: xcode-select --install" >&2
  exit 1
fi

rm -rf "$OUT_APP"
mkdir -p "$APPEX/Contents/MacOS" "$OUT_APP/Contents/MacOS" "$OUT_APP/Contents/Resources/pylib"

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
  <string>1.2.0</string>
  <key>CFBundleVersion</key>
  <string>5</string>
  <key>LSMinimumSystemVersion</key>
  <string>14.0</string>
  <key>LSUIElement</key>
  <true/>
  <key>NSHighResolutionCapable</key>
  <true/>
  <key>NSAppTransportSecurity</key>
  <dict>
    <key>NSAllowsLocalNetworking</key>
    <true/>
  </dict>
</dict>
</plist>
PLIST

cat > "$APPEX/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleDevelopmentRegion</key><string>en</string>
  <key>CFBundleExecutable</key><string>TriplusWidgetExtension</string>
  <key>CFBundleIdentifier</key><string>io.github.triplus.hud.widget</string>
  <key>CFBundleInfoDictionaryVersion</key><string>6.0</string>
  <key>CFBundleName</key><string>TriplusWidgetExtension</string>
  <key>CFBundleDisplayName</key><string>Triplus</string>
  <key>CFBundlePackageType</key><string>XPC!</string>
  <key>CFBundleShortVersionString</key><string>1.2.0</string>
  <key>CFBundleVersion</key><string>5</string>
  <key>CFBundleSupportedPlatforms</key><array><string>MacOSX</string></array>
  <key>LSMinimumSystemVersion</key><string>14.0</string>
  <key>NSExtension</key>
  <dict>
    <key>NSExtensionPointIdentifier</key><string>com.apple.widgetkit-extension</string>
  </dict>
</dict>
</plist>
PLIST

BUILD_TMP="$(mktemp -d)"
trap 'rm -rf "$BUILD_TMP"' EXIT
GROUP_ENTITLEMENT=""
if [[ -n "$GROUP" ]]; then
  for bundle in "$OUT_APP" "$APPEX"; do
    plutil -insert TriplusAppGroup -string "$GROUP" "$bundle/Contents/Info.plist"
  done
  GROUP_ENTITLEMENT="<key>com.apple.security.application-groups</key><array><string>$GROUP</string></array>"
fi
for target in widget host; do
  sandbox=false
  if [[ "$target" == widget ]]; then sandbox=true; fi
  cat > "$BUILD_TMP/$target.entitlements" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>com.apple.security.app-sandbox</key><$sandbox/>
  $GROUP_ENTITLEMENT
</dict></plist>
PLIST
done

flags=(-O -parse-as-library -warnings-as-errors -target "$(uname -m)-apple-macosx14.0"
       -module-cache-path "${TMPDIR:-/tmp}/triplus-modules" -framework WidgetKit -framework SwiftUI -framework Foundation)
swiftc "${flags[@]}" -application-extension -D WIDGET_EXTENSION "$WIDGET_SRC" \
  -Xlinker -e -Xlinker _NSExtensionMain \
  -o "$APPEX/Contents/MacOS/TriplusWidgetExtension"
swiftc "${flags[@]}" -framework AppKit -framework WebKit -framework Combine "$SRC" "$WIDGET_SRC" \
  -o "$OUT_APP/Contents/MacOS/TriplusHUD"

codesign --force --sign "$IDENTITY" --entitlements "$BUILD_TMP/widget.entitlements" "$APPEX"
codesign --force --sign "$IDENTITY" --entitlements "$BUILD_TMP/host.entitlements" "$OUT_APP"
codesign --verify --deep --strict "$OUT_APP"
echo "Built self-contained TriplusHUD.app: $OUT_APP"
file "$OUT_APP/Contents/MacOS/TriplusHUD"
