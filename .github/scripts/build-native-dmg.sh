#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 2 ]]; then
  echo 'usage: build-native-dmg.sh <Agent Gateway.app> <output.dmg>' >&2
  exit 64
fi

app=$1
output=$2
[[ -d "$app" && "$(basename "$app")" == 'Agent Gateway.app' ]] || {
  echo 'A built Agent Gateway.app bundle is required.' >&2
  exit 1
}
[[ ! -e "$output" ]] || {
  echo "refusing to replace an existing disk image: $output" >&2
  exit 1
}
output_dir=$(dirname "$output")
[[ -d "$output_dir" ]] || { echo "output directory does not exist: $output_dir" >&2; exit 1; }

work=$(mktemp -d "${TMPDIR:-/tmp}/gateway-dmg.XXXXXX")
stage="$work/stage"
mount="$work/mount"
temporary="$work/Agent Gateway.dmg"
mounted=0
mkdir -p "$stage" "$mount"
cleanup() {
  if [[ "$mounted" -eq 1 ]]; then hdiutil detach "$mount" >/dev/null 2>&1 || true; fi
  rm -rf "$work"
}
trap cleanup EXIT

ditto "$app" "$stage/Agent Gateway.app"
ln -s /Applications "$stage/Applications"
hdiutil create -format UDZO -volname 'Agent Gateway' -srcfolder "$stage" "$temporary" >/dev/null
hdiutil verify "$temporary" >/dev/null
hdiutil attach -readonly -nobrowse -noautoopen -mountpoint "$mount" "$temporary" >/dev/null
mounted=1
[[ -d "$mount/Agent Gateway.app" && -L "$mount/Applications" ]] || {
  echo 'The mounted disk image is missing its app bundle or Applications link.' >&2
  exit 1
}
[[ "$(readlink "$mount/Applications")" == /Applications ]] || {
  echo 'The mounted disk image has an invalid Applications link.' >&2
  exit 1
}
hdiutil detach "$mount" >/dev/null
mounted=0
mv -n "$temporary" "$output"
[[ ! -e "$temporary" && -s "$output" ]] || {
  echo "could not publish the new disk image without replacing an existing file: $output" >&2
  exit 1
}
