#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 3 ]]; then
  echo 'usage: assemble-native-cli.sh <repository-root> <swift-build-bin> <output-directory>' >&2
  exit 64
fi
root=$(cd "$1" && pwd)
bin=$2
output=$3
[[ -x "$bin/agent-gateway" ]] || { echo "Swift CLI product is missing from $bin" >&2; exit 1; }
[[ ! -e "$output" ]] || { echo "refusing to replace an existing CLI directory: $output" >&2; exit 1; }

mkdir -p "$output/bin" "$output/Resources/agents" "$output/Resources/providers" "$output/Resources/emblems"
install -m 755 "$bin/agent-gateway" "$output/bin/agent-gateway"
for name in agents agent-catalog agent-launchers instruction-files provider-templates provider-models provider-runtime servers gateway-directory; do
  install -m 644 "$root/packages/data/$name.json" "$output/Resources/$name.json"
done
install -m 644 "$root/apps/macos/Artwork/agents/aliases.json" "$output/Resources/aliases.json"
install -m 644 "$root/apps/macos/Artwork/agents/surfaces.json" "$output/Resources/surfaces.json"
install -m 644 "$root/packages/provider-icons/aliases.json" "$output/Resources/providers/aliases.json"
install -m 644 "$root/version.txt" "$output/Resources/version.txt"
install -m 644 "$root/apps/macos/Artwork/AgentGateway.icns" "$output/Resources/AgentGateway.icns"
cp -R "$root/apps/macos/Artwork/agents/." "$output/Resources/agents/"
cp -R "$root/apps/macos/Artwork/emblems/." "$output/Resources/emblems/"
cp -R "$root/packages/provider-icons/assets/." "$output/Resources/providers/"
