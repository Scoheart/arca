#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 2 ]]; then
  echo 'usage: build-native-cli.sh <repository-root> <output-directory>' >&2
  exit 64
fi
root=$(cd "$1" && pwd)
output=$2
[[ ! -e "$output" ]] || { echo "refusing to replace an existing CLI directory: $output" >&2; exit 1; }
swift_root="$root/apps/macos"
scratch="${GATEWAY_CLI_SWIFT_SCRATCH_PATH:-${TMPDIR:-/tmp}/gateway-native-cli-release}"
[[ -f "$swift_root/Package.swift" ]] || { echo "Swift app source is not present in $root" >&2; exit 1; }

cd "$swift_root"
swift build --scratch-path "$scratch" --configuration release --product agent-gateway
bin=$(swift build --scratch-path "$scratch" --configuration release --show-bin-path)
bash "$root/.github/scripts/assemble-native-cli.sh" "$root" "$bin" "$output"
