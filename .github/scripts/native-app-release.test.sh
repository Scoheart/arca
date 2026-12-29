#!/usr/bin/env bash
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/source/apps/macos/Artwork/agents" "$TMP/source/apps/macos/Artwork/emblems" \
  "$TMP/source/packages/data" "$TMP/source/packages/provider-icons/assets" "$TMP/build" \
  "$TMP/volume"

printf '4.14.0\n' >"$TMP/source/version.txt"
printf '// swift-tools-version: 6.2\n' >"$TMP/source/apps/macos/Package.swift"
for file in agents agent-catalog agent-launchers instruction-files provider-templates provider-models provider-runtime servers gateway-directory; do printf '{}\n' >"$TMP/source/packages/data/$file.json"; done
printf '{"sha256":"%064d","protocols":[{"id":"openai-responses"}],"providers":[{"id":"demo"}]}\n' 0 >"$TMP/source/packages/data/provider-templates.json"
printf '{"demo":{"catalog":[{"id":"model","name":"Model"}]}}\n' >"$TMP/source/packages/data/provider-models.json"
printf '{"demo":{"discovery":"static"}}\n' >"$TMP/source/packages/data/provider-runtime.json"
printf '{"servers":[{"server":{"name":"demo"}}],"metadata":{"count":1}}\n' >"$TMP/source/packages/data/servers.json"
for file in aliases surfaces; do printf '{}\n' >"$TMP/source/apps/macos/Artwork/agents/$file.json"; done
printf '{}\n' >"$TMP/source/packages/provider-icons/aliases.json"
printf 'native agent icon\n' >"$TMP/source/apps/macos/Artwork/agents/demo.png"
printf 'provider icon\n' >"$TMP/source/packages/provider-icons/assets/demo.png"
printf '<svg/>\n' >"$TMP/source/apps/macos/Artwork/agents/demo.svg"
printf '<svg/>\n' >"$TMP/source/apps/macos/Artwork/emblems/demo.svg"
printf 'icns\n' >"$TMP/source/apps/macos/Artwork/AgentGateway.icns"

cat >"$TMP/GatewayMac.swift" <<'SWIFT'
print("GatewayMac")
SWIFT
cat >"$TMP/agent-gateway.swift" <<'SWIFT'
print("agent-gateway 4.14.0")
SWIFT
swiftc -O -o "$TMP/build/GatewayMac" "$TMP/GatewayMac.swift"
swiftc -O -o "$TMP/build/agent-gateway" "$TMP/agent-gateway.swift"

cli="$TMP/native-cli"
bash "$ROOT/.github/scripts/assemble-native-cli.sh" "$TMP/source" "$TMP/build" "$cli"
test -x "$cli/bin/agent-gateway"
test -s "$cli/Resources/version.txt"
test -s "$cli/Resources/agents.json"
test -s "$cli/Resources/instruction-files.json"
test -s "$cli/Resources/provider-templates.json"
test -s "$cli/Resources/provider-models.json"
test -s "$cli/Resources/provider-runtime.json"
test -s "$cli/Resources/aliases.json"
test -s "$cli/Resources/agents/demo.svg"
test -s "$cli/Resources/providers/demo.png"
for resource in agents agent-catalog agent-launchers instruction-files provider-templates provider-models provider-runtime servers gateway-directory; do
  cmp "$TMP/source/packages/data/$resource.json" "$cli/Resources/$resource.json"
done
test "$("$cli/bin/agent-gateway" --version)" = 'agent-gateway 4.14.0'
if bash "$ROOT/.github/scripts/assemble-native-cli.sh" "$TMP/source" "$TMP/build" "$cli" >/dev/null 2>&1; then
  echo 'native CLI assembler replaced an existing output directory' >&2
  exit 1
fi

app="$TMP/Agent Gateway.app"
bash "$ROOT/.github/scripts/assemble-native-app.sh" "$TMP/source" "$TMP/build" "$app"
test -s "$app/Contents/Resources/instruction-files.json"
test -s "$app/Contents/Resources/provider-templates.json"
test -s "$app/Contents/Resources/provider-models.json"
test -s "$app/Contents/Resources/provider-runtime.json"
for resource in agents agent-catalog agent-launchers instruction-files provider-templates provider-models provider-runtime servers gateway-directory; do
  cmp "$TMP/source/packages/data/$resource.json" "$app/Contents/Resources/$resource.json"
done
codesign --force --sign - --timestamp=none "$app/Contents/MacOS/agent-gateway"
codesign --force --sign - --timestamp=none "$app"
host_arch=$(uname -m)
case "$host_arch" in arm64|aarch64) expected_arch=arm64 ;; x86_64) expected_arch=x86_64 ;; *) echo "unsupported test architecture: $host_arch" >&2; exit 1 ;; esac

# Deliberately set these names to invalid commands: production verification
# must use platform tools and must not accept environment-selected checks.
CODESIGN=/usr/bin/false LIPO=/usr/bin/false \
  bash "$ROOT/.github/scripts/verify-native-app.sh" "$app" 4.14.0 "$expected_arch"
if bash "$ROOT/.github/scripts/verify-native-app.sh" "$app" 4.14.1 "$expected_arch" >/dev/null 2>&1; then
  echo 'native verifier accepted an unexpected version' >&2
  exit 1
fi

dmg="$TMP/Agent Gateway.dmg"
bash "$ROOT/.github/scripts/build-native-dmg.sh" "$app" "$dmg"
if bash "$ROOT/.github/scripts/build-native-dmg.sh" "$app" "$dmg" >/dev/null 2>&1; then
  echo 'native disk image builder replaced an existing output' >&2
  exit 1
fi
inspect="$TMP/inspect"
mkdir -p "$inspect"
hdiutil attach -quiet -readonly -nobrowse -noautoopen -mountpoint "$inspect" "$dmg"
test -s "$inspect/Agent Gateway.app/Contents/Info.plist"
test -s "$inspect/Agent Gateway.app/Contents/Resources/instruction-files.json"
test -s "$inspect/Agent Gateway.app/Contents/Resources/provider-templates.json"
test -s "$inspect/Agent Gateway.app/Contents/Resources/provider-models.json"
test -L "$inspect/Applications"
test "$(readlink "$inspect/Applications")" = /Applications
bash "$ROOT/.github/scripts/verify-native-app.sh" "$inspect/Agent Gateway.app" 4.14.0 "$expected_arch"
hdiutil detach "$inspect" >/dev/null

echo 'Native Agent Gateway app and disk image packaging tests passed.'
