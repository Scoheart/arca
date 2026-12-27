#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 2 ]]; then
  echo "usage: build-native-app.sh <repository-root> <output.app>" >&2
  exit 64
fi

root=$(cd "$1" && pwd)
swift_root="$root/apps/macos"
scratch="${GATEWAY_SWIFT_SCRATCH_PATH:-${TMPDIR:-/tmp}/gateway-native-swift-release}"
output=$2
if [[ "$output" != /* ]]; then output="$PWD/$output"; fi
[[ -f "$swift_root/Package.swift" ]] || {
  echo "Swift app source is not present in $root" >&2
  exit 1
}

cd "$swift_root"
swift build --scratch-path "$scratch" --configuration release
bin=$(swift build --scratch-path "$scratch" --configuration release --show-bin-path)
bash "$root/.github/scripts/assemble-native-app.sh" "$root" "$bin" "$output"
