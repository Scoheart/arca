#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 3 ]]; then
  echo "usage: assemble-native-app.sh <repository-root> <swift-build-bin> <output.app>" >&2
  exit 64
fi

root=$(cd "$1" && pwd)
bin=$2
app=$3
version=$(tr -d '[:space:]' <"$root/version.txt")
[[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || {
  echo "invalid Agent Gateway version: $version" >&2
  exit 1
}
[[ -x "$bin/GatewayMac" && -x "$bin/agent-gateway" ]] || {
  echo "Swift release products are missing from $bin" >&2
  exit 1
}
[[ -f "$root/apps/macos/Package.swift" ]] || {
  echo 'Swift app source is missing from the release tag.' >&2
  exit 1
}

contents="$app/Contents"
resources="$contents/Resources"
[[ ! -e "$app" ]] || {
  echo "refusing to replace an existing app bundle: $app" >&2
  exit 1
}
mkdir -p "$contents/MacOS" "$resources/agents" "$resources/emblems" "$resources/providers"
install -m 755 "$bin/GatewayMac" "$contents/MacOS/GatewayMac"
install -m 755 "$bin/agent-gateway" "$contents/MacOS/agent-gateway"

for name in agents agent-catalog agent-launchers instruction-files provider-templates provider-models provider-runtime servers gateway-directory; do
  install -m 644 "$root/packages/data/$name.json" "$resources/$name.json"
done
install -m 644 "$root/apps/macos/Artwork/agents/aliases.json" "$resources/aliases.json"
install -m 644 "$root/apps/macos/Artwork/agents/surfaces.json" "$resources/surfaces.json"
install -m 644 "$root/packages/provider-icons/aliases.json" "$resources/providers/aliases.json"
install -m 644 "$root/version.txt" "$resources/version.txt"
install -m 644 "$root/apps/macos/Artwork/AgentGateway.icns" "$resources/AgentGateway.icns"
cp -R "$root/apps/macos/Artwork/agents/." "$resources/agents/"
cp -R "$root/packages/provider-icons/assets/." "$resources/providers/"
cp -R "$root/apps/macos/Artwork/emblems/." "$resources/emblems/"

cat >"$contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleExecutable</key><string>GatewayMac</string>
<key>CFBundleIdentifier</key><string>com.scoheart.agent-gateway</string>
<key>CFBundleName</key><string>Agent Gateway</string>
<key>CFBundleDisplayName</key><string>Agent Gateway</string>
<key>CFBundleIconFile</key><string>AgentGateway</string>
<key>CFBundleShortVersionString</key><string>$version</string>
<key>CFBundleVersion</key><string>$version</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>LSMinimumSystemVersion</key><string>26.0</string>
<key>NSPrincipalClass</key><string>NSApplication</string>
<key>NSHighResolutionCapable</key><true/>
</dict></plist>
PLIST
