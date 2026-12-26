#!/usr/bin/env bash
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/source/apps/macos/Artwork/agents" "$TMP/source/apps/macos/Artwork/emblems" \
  "$TMP/source/apps/desktop/src/assets/agents" "$TMP/source/apps/desktop/src-tauri/icons" \
  "$TMP/source/packages/data" "$TMP/source/packages/provider-icons/assets" "$TMP/build" \
  "$TMP/fake-bin" "$TMP/volume/Arca.app"

printf '4.14.0\n' >"$TMP/source/version.txt"
printf '// swift-tools-version: 6.2\n' >"$TMP/source/apps/macos/Package.swift"
for file in agents agent-catalog agent-launchers servers; do printf '{}\n' >"$TMP/source/packages/data/$file.json"; done
for file in aliases surfaces; do printf '{}\n' >"$TMP/source/apps/desktop/src/assets/agents/$file.json"; done
printf '{}\n' >"$TMP/source/packages/provider-icons/aliases.json"
printf 'native agent icon\n' >"$TMP/source/apps/desktop/src/assets/agents/demo.png"
printf 'provider icon\n' >"$TMP/source/packages/provider-icons/assets/demo.png"
printf '<svg/>\n' >"$TMP/source/apps/macos/Artwork/agents/demo.svg"
printf '<svg/>\n' >"$TMP/source/apps/macos/Artwork/emblems/demo.svg"
printf 'icns\n' >"$TMP/source/apps/desktop/src-tauri/icons/icon.icns"

cat >"$TMP/ArcaMac.swift" <<'SWIFT'
print("ArcaMac")
SWIFT
cat >"$TMP/arca.swift" <<'SWIFT'
print("arca 4.14.0")
SWIFT
swiftc -O -o "$TMP/build/ArcaMac" "$TMP/ArcaMac.swift"
swiftc -O -o "$TMP/build/arca" "$TMP/arca.swift"

app="$TMP/Agent Gateway.app"
bash "$ROOT/.github/scripts/assemble-native-app.sh" "$TMP/source" "$TMP/build" "$app"
codesign --force --sign - --timestamp=none "$app/Contents/MacOS/arca"
codesign --force --sign - --timestamp=none "$app"
host_arch=$(uname -m)
case "$host_arch" in arm64|aarch64) expected_arch=arm64 ;; x86_64) expected_arch=x86_64 ;; *) echo "unsupported test architecture: $host_arch" >&2; exit 1 ;; esac

# Deliberately set these names to invalid commands: production verification
# must use the platform tools and must not accept environment-selected checks.
CODESIGN=/usr/bin/false LIPO=/usr/bin/false \
  bash "$ROOT/.github/scripts/verify-native-app.sh" "$app" 4.14.0 "$expected_arch"
if bash "$ROOT/.github/scripts/verify-native-app.sh" "$app" 4.14.1 "$expected_arch" >/dev/null 2>&1; then
  echo 'native verifier accepted an unexpected version' >&2
  exit 1
fi

printf 'old Tauri application\n' >"$TMP/volume/Arca.app/Contents.txt"
source_dmg="$TMP/source.dmg"
hdiutil create -quiet -ov -format UDZO -volname 'Arca Test' -srcfolder "$TMP/volume" "$source_dmg"
bash "$ROOT/.github/scripts/build-dual-app-dmg.sh" "$source_dmg" "$app"
inspect="$TMP/inspect"
mkdir -p "$inspect"
hdiutil attach -quiet -readonly -nobrowse -noautoopen -mountpoint "$inspect" "$source_dmg"
test -s "$inspect/Arca.app/Contents.txt"
test -s "$inspect/Agent Gateway.app/Contents/Info.plist"
test -L "$inspect/Applications"
test "$(readlink "$inspect/Applications")" = /Applications
bash "$ROOT/.github/scripts/verify-native-app.sh" "$inspect/Agent Gateway.app" 4.14.0 "$expected_arch"
hdiutil detach "$inspect" >/dev/null

echo 'Native app release packaging tests passed.'
