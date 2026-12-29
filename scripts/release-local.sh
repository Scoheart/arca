#!/usr/bin/env bash
# Produce the three native assets on the Mac. Only the Linux signer publishes.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
tag=${1:-}
mode=${2:---publish}
[[ "$tag" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ && $# -le 2 && ( "$mode" == --package-only || "$mode" == --publish ) ]] ||
  { echo 'Usage: scripts/release-local.sh vX.Y.Z [--package-only|--publish]' >&2; exit 64; }
[[ "$(uname -sm)" == 'Darwin arm64' ]] || { echo 'Use an Apple silicon Mac.' >&2; exit 1; }
repo=Scoheart/agent-gateway
sha=$(gh api "repos/$repo/git/ref/tags/$tag" --jq 'select(.object.type=="commit") | .object.sha')
[[ "$sha" =~ ^[0-9a-f]{40}$ ]]
git fetch --quiet origin main "refs/tags/$tag:refs/tags/$tag"
[[ $(git rev-parse "refs/tags/$tag") == "$sha" ]]
git merge-base --is-ancestor "$sha" origin/main
version=${tag#v}
[[ $(git show "$sha:version.txt") == "$version" ]]
[[ $(git log -1 --format=%s "$sha") == "chore(main): release $version" ]]
base="$HOME/Library/Caches/Agent-Gateway/local-releases/$tag-$sha"
mkdir -p "$base"
mkdir "$base/lock" || { echo "Check active packaging for $base before retrying." >&2; exit 1; }
work=$(mktemp -d "$base/build.XXXXXXXX")
trap 'rm -rf "$work"; rmdir "$base/lock"' EXIT
out="$base/assets"
dmg="Agent-Gateway-${tag}-macOS-Apple-Silicon.dmg"
cli="agent-gateway_${tag}_aarch64-apple-darwin.tar.gz"
update="Agent-Gateway-AutoUpdate-${tag}-macOS-Apple-Silicon.app.tar.gz"
if [[ ! -d "$out" ]]; then
  mkdir "$work/source" "$work/assets"
  digest=$(git show "$sha:apps/macos/Runtime/runtime.lock.json" | jq -er .transport)
  transport="${GATEWAY_TRANSPORT:-$HOME/Library/Caches/Agent-Gateway/runtime-transport/$digest/agw-transport}"
  [[ "$transport" = /* && -x "$transport" ]] || {
    echo "Provide the reviewed absolute GATEWAY_TRANSPORT path." >&2
    exit 1
  }
  git archive "$sha" -- apps/macos apps/runtime packages/data packages/provider-icons version.txt .github/scripts |
    tar -xf - -C "$work/source"
  (
    cd "$work/source"
    app="$work/Agent Gateway.app"
    build=(swift build --package-path apps/macos --scratch-path "$work/swift" -c release --jobs 2)
    nice -n 12 "${build[@]}"
    bin=$("${build[@]}" --show-bin-path)
    bash .github/scripts/assemble-native-app.sh "$PWD" "$bin" "$app"
    uv sync --project apps/runtime --frozen --python 3.12
    apps/runtime/.venv/bin/python -B apps/macos/Runtime/package.py "$transport" "$app/Contents/Resources/Runtime.tar.gz"
    bash .github/scripts/check-runtime.sh "$app/Contents/Resources/Runtime.tar.gz" "$version"
    bash .github/scripts/assemble-native-cli.sh "$PWD" "$bin" "$work/cli"
    for item in "$app/Contents/MacOS/agent-gateway" "$app" "$work/cli/bin/agent-gateway"; do
      codesign --force --sign - --timestamp=none "$item"
    done
    bash .github/scripts/verify-native-app.sh "$app" "$version" arm64
    codesign --verify --strict "$work/cli/bin/agent-gateway"
    [[ "$("$work/cli/bin/agent-gateway" --version)" == "agent-gateway $version" ]]
    for resource in agents agent-catalog agent-launchers instruction-files provider-templates provider-models provider-runtime servers gateway-directory; do
      cmp "packages/data/$resource.json" "$app/Contents/Resources/$resource.json"
      cmp "packages/data/$resource.json" "$work/cli/Resources/$resource.json"
    done
    export COPYFILE_DISABLE=1
    tar -czf "$work/assets/$cli" -C "$work/cli" bin Resources
    tar -czf "$work/assets/$update" -C "$work" 'Agent Gateway.app'
    bash .github/scripts/build-native-dmg.sh "$app" "$work/assets/$dmg"
    cd "$work/assets"
    shasum -a 256 "$dmg" "$cli" "$update" > SHA256SUMS
  )
  mv "$work/assets" "$out"
fi
cd "$out"
shasum -a 256 --check SHA256SUMS
printf 'Local packages: %s\n' "$out"
[[ "$mode" != --package-only ]] || exit 0
[[ ! -e "$base/dispatched" ]] || { echo "Signing already requested. Inspect $base/dispatched" >&2; exit 1; }
draft() {
  gh api --paginate --slurp "repos/$repo/releases?per_page=100" |
    jq -cer --arg tag "$tag" --arg sha "$sha" '[.[][] | select(.tag_name==$tag and .target_commitish==$sha and .draft and (.prerelease|not))] | if length==1 then .[0] else error("Expected one matching draft") end'
}
release=$(draft)
jq -e --arg d "$dmg" --arg c "$cli" --arg u "$update" \
  'all(.assets[]; .name==$d or .name==$c or .name==$u)' <<<"$release" >/dev/null
hashes=()
for name in "$dmg" "$cli" "$update"; do
  digest=$(shasum -a 256 "$name" | awk '{print $1}')
  hashes+=("$digest")
  if ! jq -e --arg n "$name" 'any(.assets[]; .name==$n)' <<<"$release" >/dev/null; then
    gh release upload "$tag" "$name" --repo "$repo"
    release=$(draft)
  fi
  jq -e --arg n "$name" --arg hash "sha256:$digest" \
    '[.assets[]|select(.name==$n and .state=="uploaded" and .digest==$hash)]|length==1' <<<"$release" >/dev/null ||
    { echo "Refusing to replace mismatched $name" >&2; exit 1; }
done
# A lost response is ambiguous. Reconcile the run on GitHub before removing the receipt.
date -u >"$base/dispatched"
gh workflow run build-desktop.yml --repo "$repo" --ref main \
  -f "stable_tag=$tag" -f "source_sha=$sha" -f "installer_sha=${hashes[0]}" \
  -f "cli_sha=${hashes[1]}" -f "updater_sha=${hashes[2]}" | tee -a "$base/dispatched"
