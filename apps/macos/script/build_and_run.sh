#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
app="$PWD/dist/Agent Gateway Dev.app"
mode=${1:-run}
case "$mode" in --verify|--build-only|--debug|--logs|--telemetry|run) ;; *) echo "Usage: $0 [--verify|--build-only|--debug|--logs|--telemetry]" >&2; exit 2;; esac
scratch="${GATEWAY_SWIFT_SCRATCH_PATH:-${TMPDIR:-/tmp}/gateway-native-dev}"
swift build --scratch-path "$scratch" --jobs 4
bin="$(swift build --scratch-path "$scratch" --show-bin-path)"
contents="$app/Contents"
assets="$contents/Resources"
mkdir -p "$contents/MacOS" "$assets/emblems" "$assets/agents" "$assets/providers"
if [[ "$mode" != --build-only ]]; then
  while read -r id; do
    if [[ "$(ps -p "$id" -o comm=)" == "$contents/MacOS/GatewayMac" ]]; then kill -TERM "$id"; fi
  done < <(pgrep -x GatewayMac || true)
fi
for exe in GatewayMac agent-gateway; do
  install -m 755 "$bin/$exe" "$contents/MacOS/$exe"
done
cp ../../packages/data/{agents,agent-catalog,agent-launchers,instruction-files,provider-templates,provider-models,provider-runtime,servers,gateway-directory}.json "$assets/"
cp Artwork/agents/{aliases,surfaces}.json ../../version.txt "$assets/"
# An obsolete vector would otherwise keep winning over a packaged PNG.
rm -f "$assets/agents/"*.svg "$assets/emblems/"*.svg
cp Artwork/agents/*.{png,svg,ico} "$assets/agents/"
# Native vector renditions for small bitmaps and masks that AppKit rasterizes at 1x.
cp Artwork/agents/*.svg "$assets/agents/"
cp Artwork/emblems/*.svg "$assets/emblems/"
cp ../../packages/provider-icons/assets/*.{png,svg,ico} "$assets/providers/"
cp ../../packages/provider-icons/aliases.json "$assets/providers/"
cp Artwork/AgentGateway.icns "$assets/AgentGateway.icns"
version="$(tr -d '[:space:]' < ../../version.txt)"
cat >"$contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0"><dict>
<key>CFBundleExecutable</key><string>GatewayMac</string>
<key>CFBundleIdentifier</key><string>com.scoheart.agent-gateway.dev</string>
<key>CFBundleName</key><string>Agent Gateway Dev</string>
<key>CFBundleDisplayName</key><string>Agent Gateway Dev</string>
<key>CFBundleIconFile</key><string>AgentGateway</string>
<key>CFBundleShortVersionString</key><string>$version</string>
<key>CFBundleVersion</key><string>1</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>LSMinimumSystemVersion</key><string>26.0</string>
<key>NSPrincipalClass</key><string>NSApplication</string>
</dict></plist>
PLIST
codesign --force --sign - "$contents/MacOS/agent-gateway"
if [[ -n "${GATEWAY_RUNTIME_ARCHIVE:-}" ]]; then
  install -m 644 "$GATEWAY_RUNTIME_ARCHIVE" "$assets/Runtime.tar.gz"
else
  rm -f "$assets/Runtime.tar.gz"
fi
codesign --force --sign - "$app"
codesign --verify --deep --strict "$app"
case "$mode" in
  --build-only) exit 0 ;;
  --debug) exec lldb "$contents/MacOS/GatewayMac" ;;
esac
/usr/bin/open -n "$app"
case "$mode" in
  --verify) sleep 2; pgrep -x GatewayMac ;;
  --logs) /usr/bin/log stream --info --style compact --predicate 'process == "GatewayMac"' ;;
  --telemetry) /usr/bin/log stream --info --style compact --predicate 'subsystem == "com.scoheart.agent-gateway.dev"' ;;
esac
