#!/usr/bin/env bash
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
package="$root/Package.swift"
app="$root/Sources/GatewayMac/App/GatewayMacApp.swift"
build="$root/script/build_and_run.sh"
release="$root/../../.github/scripts/assemble-native-app.sh"
cli="$root/../../.github/scripts/assemble-native-cli.sh"
rg -q 'name: "AgentGateway"' "$package"
rg -q '\.library\(name: "GatewayCore", targets: \["GatewayCore"\]\)' "$package"
rg -q '\.executable\(name: "GatewayMac", targets: \["GatewayMac"\]\)' "$package"
rg -q '\.executable\(name: "agent-gateway", targets: \["GatewayCLI"\]\)' "$package"
rg -q '@main struct GatewayMacApp: App' "$app"
rg -q 'com\.scoheart\.agent-gateway\.dev' "$build"
rg -q 'com\.scoheart\.agent-gateway' "$release"
rg -q '\$output/bin/agent-gateway' "$cli"
rg -q '\$output/Resources/version.txt' "$cli"
if rg -n 'ArcaCore|ArcaMac|ArcaCLI|com\.scoheart\.arca\.native|#filePath' "$package" "$build" "$app" "$root/Sources/GatewayCLI/main.swift" "$release" "$cli"; then
  echo 'legacy native identity remains' >&2
  exit 1
fi
