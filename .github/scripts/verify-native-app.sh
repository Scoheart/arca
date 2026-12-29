#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 3 ]]; then
  echo "usage: verify-native-app.sh <Agent Gateway.app> <version> <architecture>" >&2
  exit 64
fi

app=$1
version=$2
expected_arch=$3
contents="$app/Contents"
plist="$contents/Info.plist"
plist_buddy=/usr/libexec/PlistBuddy
codesign_tool=/usr/bin/codesign
lipo_tool=/usr/bin/lipo

[[ -d "$app" && -f "$plist" ]] || { echo "missing native app bundle: $app" >&2; exit 1; }
[[ "$expected_arch" == arm64 || "$expected_arch" == x86_64 ]] || {
  echo "unsupported native app architecture: $expected_arch" >&2
  exit 1
}

short=$($plist_buddy -c 'Print :CFBundleShortVersionString' "$plist")
build=$($plist_buddy -c 'Print :CFBundleVersion' "$plist")
identifier=$($plist_buddy -c 'Print :CFBundleIdentifier' "$plist")
executable=$($plist_buddy -c 'Print :CFBundleExecutable' "$plist")
minimum=$($plist_buddy -c 'Print :LSMinimumSystemVersion' "$plist")
[[ "$short" == "$version" && "$build" == "$version" ]] || {
  echo "native app version mismatch: short=$short build=$build expected=$version" >&2
  exit 1
}
[[ "$identifier" == 'com.scoheart.agent-gateway' && "$executable" == GatewayMac && "$minimum" == 26.0 ]] || {
  echo "native app identity or minimum system version is invalid" >&2
  exit 1
}
resource_version=$(tr -d '[:space:]' <"$contents/Resources/version.txt")
[[ "$resource_version" == "$version" ]] || {
  echo "native app resource version mismatch: $resource_version" >&2
  exit 1
}

for binary in GatewayMac agent-gateway; do
  path="$contents/MacOS/$binary"
  [[ -x "$path" ]] || { echo "missing native app executable: $path" >&2; exit 1; }
  archs=$($lipo_tool -archs "$path")
  [[ " $archs " == *" $expected_arch "* ]] || {
    echo "$binary lacks $expected_arch architecture: $archs" >&2
    exit 1
  }
done
[[ $("$contents/MacOS/agent-gateway" --version) == "agent-gateway $version" ]] || {
  echo 'Bundled native CLI version mismatch.' >&2
  exit 1
}

for resource in agents.json agent-catalog.json agent-launchers.json instruction-files.json provider-templates.json provider-models.json provider-runtime.json servers.json gateway-directory.json aliases.json surfaces.json version.txt AgentGateway.icns providers/aliases.json; do
  [[ -s "$contents/Resources/$resource" ]] || {
    echo "native app resource is missing: $resource" >&2
    exit 1
  }
done
for resource in agents.json agent-catalog.json agent-launchers.json instruction-files.json provider-templates.json provider-models.json provider-runtime.json servers.json gateway-directory.json aliases.json surfaces.json providers/aliases.json; do
  jq -e . "$contents/Resources/$resource" >/dev/null || {
    echo "native app resource is invalid JSON: $resource" >&2
    exit 1
  }
done
resources="$contents/Resources"
jq -e '(.sha256 | type == "string" and test("^[0-9a-f]{64}$")) and (.protocols | type == "array" and length > 0) and (.providers | type == "array" and length > 0)' "$resources/provider-templates.json" >/dev/null || {
  echo 'provider template snapshot is incomplete or invalid.' >&2
  exit 1
}
jq -e 'type == "object" and length > 0' "$resources/provider-models.json" >/dev/null || {
  echo 'provider model snapshot is empty or invalid.' >&2
  exit 1
}
jq -e 'type == "object" and length > 0' "$resources/provider-runtime.json" >/dev/null || {
  echo 'provider runtime catalog is empty or invalid.' >&2
  exit 1
}
jq -e '(.servers | type == "array" and length > 0) and (.metadata.count == (.servers | length))' "$resources/servers.json" >/dev/null || {
  echo 'MCP registry snapshot is incomplete or invalid.' >&2
  exit 1
}
for folder in agents emblems providers; do
  [[ -d "$contents/Resources/$folder" && -n "$(find "$contents/Resources/$folder" -type f -print -quit)" ]] || {
    echo "native app resource folder is empty: $folder" >&2
    exit 1
  }
done
for folder in agents emblems providers; do
  [[ -n "$(find "$contents/Resources/$folder" -type f \( -name '*.png' -o -name '*.svg' -o -name '*.ico' \) -print -quit)" ]] || {
    echo "native app icon resources are missing: $folder" >&2
    exit 1
  }
done

"$codesign_tool" --verify --deep --strict --verbose=2 "$app"
signature=$("$codesign_tool" -dv --verbose=4 "$app" 2>&1 || true)
[[ "$signature" == *'Signature=adhoc'* ]] || {
  echo 'Agent Gateway must be ad-hoc signed for this native product.' >&2
  exit 1
}
cli_signature=$("$codesign_tool" -dv --verbose=4 "$contents/MacOS/agent-gateway" 2>&1 || true)
[[ "$cli_signature" == *'Signature=adhoc'* ]] || {
  echo 'The bundled native CLI must also be ad-hoc signed.' >&2
  exit 1
}
