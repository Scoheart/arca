#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 2 ]]; then
  echo "usage: build-dual-app-dmg.sh <tauri-installer.dmg> <Agent Gateway.app>" >&2
  exit 64
fi

dmg=$1
native_app=$2
[[ -s "$dmg" && -d "$native_app" ]] || {
  echo 'The Tauri installer and Swift app bundle are both required.' >&2
  exit 1
}

work=$(mktemp -d "${TMPDIR:-/tmp}/arca-dual-dmg.XXXXXX")
mount="$work/mount"
stage="$work/stage"
output="$work/installer.dmg"
mounted=0
mkdir -p "$mount" "$stage"
cleanup() {
  if [[ "$mounted" -eq 1 ]]; then hdiutil detach "$mount" >/dev/null 2>&1 || true; fi
  rm -rf "$work"
}
trap cleanup EXIT

hdiutil attach -readonly -nobrowse -noautoopen -mountpoint "$mount" "$dmg" >/dev/null
mounted=1
[[ -d "$mount/Arca.app" ]] || {
  echo 'The Tauri installer does not contain Arca.app at its root.' >&2
  exit 1
}
ditto "$mount/Arca.app" "$stage/Arca.app"
hdiutil detach "$mount" >/dev/null
mounted=0
ln -s /Applications "$stage/Applications"
ditto "$native_app" "$stage/Agent Gateway.app"

hdiutil create -ov -format UDZO -volname Arca -srcfolder "$stage" "$output" >/dev/null
hdiutil verify "$output" >/dev/null
mv -f "$output" "$dmg"
