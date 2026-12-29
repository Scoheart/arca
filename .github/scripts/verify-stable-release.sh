#!/usr/bin/env bash

set -euo pipefail
unset FORCE_COLOR GH_FORCE_TTY CLICOLOR_FORCE
export NO_COLOR=1

usage() {
  cat <<'EOF'
Usage: verify-agent-gateway-release.sh [options] vX.Y.Z

Download and independently verify a native Agent Gateway macOS stable Release.

Options:
  --repo OWNER/REPO    GitHub repository (default: Scoheart/agent-gateway)
  --source-root PATH   Source checkout containing Agent Gateway release verifiers
  --wait               Wait for the Draft to become a complete published Release
  --timeout SECONDS    Maximum --wait duration (default: 900)
  --keep               Preserve the temporary verification evidence folder
  --cache-dir PATH     Reuse digest-bound assets (default: ~/Library/Caches/Agent-Gateway/release-assets)

This verifier only writes local verification evidence and the asset cache.
EOF
}

REPOSITORY="Scoheart/agent-gateway"
SOURCE_ROOT=""
KEEP=0
WAIT_FOR_RELEASE=0
WAIT_TIMEOUT=900
CACHE_DIR="${AGENT_GATEWAY_RELEASE_CACHE_DIR:-$HOME/Library/Caches/Agent-Gateway/release-assets}"
TAG=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --repo)
      [[ $# -ge 2 ]] || { usage >&2; exit 2; }
      REPOSITORY=$2
      shift 2
      ;;
    --source-root)
      [[ $# -ge 2 ]] || { usage >&2; exit 2; }
      SOURCE_ROOT=$2
      shift 2
      ;;
    --keep)
      KEEP=1
      shift
      ;;
    --cache-dir)
      [[ $# -ge 2 ]] || { usage >&2; exit 2; }
      CACHE_DIR=$2
      shift 2
      ;;
    --wait)
      WAIT_FOR_RELEASE=1
      shift
      ;;
    --timeout)
      [[ $# -ge 2 ]] || { usage >&2; exit 2; }
      WAIT_TIMEOUT=$2
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    v[0-9]*.[0-9]*.[0-9]*)
      [[ -z "$TAG" ]] || { printf '%s\n' 'Only one tag may be supplied.' >&2; exit 2; }
      TAG=$1
      shift
      ;;
    *)
      printf 'Unknown argument: %s\n' "$1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

[[ "$TAG" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || {
  printf '%s\n' 'A stable tag in vX.Y.Z form is required.' >&2
  exit 2
}

[[ "$WAIT_TIMEOUT" =~ ^[1-9][0-9]*$ ]] || {
  printf '%s\n' '--timeout must be a positive integer.' >&2
  exit 2
}

[[ "$(uname -s)" == "Darwin" ]] || {
  printf '%s\n' 'Full Agent Gateway release verification requires macOS.' >&2
  exit 1
}

for command in gh jq shasum tar hdiutil codesign lipo node python3; do
  command -v "$command" >/dev/null 2>&1 || {
    printf 'Missing required command: %s\n' "$command" >&2
    exit 1
  }
done

gh auth status >/dev/null

if [[ -z "$SOURCE_ROOT" ]]; then
  SOURCE_ROOT=$(git rev-parse --show-toplevel 2>/dev/null || true)
fi

[[ -n "$SOURCE_ROOT" && -f "$SOURCE_ROOT/version.txt" && -f "$SOURCE_ROOT/.github/scripts/verify-updater-signature.mjs" && -f "$SOURCE_ROOT/.github/scripts/verify-native-app.sh" ]] || {
  printf '%s\n' 'Provide --source-root pointing to the Agent Gateway source checkout.' >&2
  exit 1
}

VERSION=${TAG#v}
ARCH_LABEL="Apple-Silicon"
UPDATER="Agent-Gateway-AutoUpdate-${TAG}-macOS-${ARCH_LABEL}.app.tar.gz"
INSTALLER="Agent-Gateway-${TAG}-macOS-${ARCH_LABEL}.dmg"
CLI="agent-gateway_${TAG}_aarch64-apple-darwin.tar.gz"
MANIFEST="agent-gateway-update.json"
EXPECTED_ASSETS=("$MANIFEST" "$UPDATER" "$INSTALLER" "$CLI")

SCRIPT_STARTED=$SECONDS
WORK=$(mktemp -d "${TMPDIR:-/tmp}/agent-gateway-${TAG}-verify.XXXXXX")
MOUNT=""
cleanup() {
  if [[ -n "$MOUNT" && -d "$MOUNT" ]]; then
    hdiutil detach "$MOUNT" >/dev/null 2>&1 || true
    rmdir "$MOUNT" >/dev/null 2>&1 || true
  fi
  if [[ "$KEEP" -eq 0 ]]; then
    rm -rf "$WORK"
  else
    printf 'evidence: %s\n' "$WORK"
  fi
}
trap cleanup EXIT

RELEASE_JSON="$WORK/release.json"
WAIT_STARTED=$SECONDS
if [[ "$WAIT_FOR_RELEASE" -eq 1 ]]; then
  WAIT_DEADLINE=$((SECONDS + WAIT_TIMEOUT))
  while true; do
    CANDIDATE="$WORK/release.candidate.json"
    if gh release view "$TAG" --repo "$REPOSITORY" \
      --json tagName,name,isDraft,isPrerelease,isImmutable,publishedAt,targetCommitish,url,assets \
      >"$CANDIDATE" 2>/dev/null &&
      jq -e '
        .isDraft == false and
        .isPrerelease == false and
        (.publishedAt | type == "string" and length > 0) and
        (.assets | length == 4)
      ' "$CANDIDATE" >/dev/null; then
      mv "$CANDIDATE" "$RELEASE_JSON"
      break
    fi
    if [[ "$SECONDS" -ge "$WAIT_DEADLINE" ]]; then
      printf 'Timed out after %s seconds waiting for %s to publish.\n' \
        "$WAIT_TIMEOUT" "$TAG" >&2
      exit 1
    fi
    sleep 5
  done
else
  gh release view "$TAG" --repo "$REPOSITORY" \
    --json tagName,name,isDraft,isPrerelease,isImmutable,publishedAt,targetCommitish,url,assets \
    >"$RELEASE_JSON"
fi
WAIT_SECONDS=$((SECONDS - WAIT_STARTED))

jq -e --arg tag "$TAG" '
  .tagName == $tag and
  .isDraft == false and
  .isPrerelease == false and
  (.publishedAt | type == "string" and length > 0) and
  (.targetCommitish | test("^[0-9a-f]{40}$"))
' "$RELEASE_JSON" >/dev/null

TARGET=$(jq -r .targetCommitish "$RELEASE_JSON")
TAG_TYPE=$(gh api "repos/${REPOSITORY}/git/ref/tags/${TAG}" >"$WORK/tag.json"; jq -r .object.type "$WORK/tag.json")
TAG_SHA=$(jq -r .object.sha "$WORK/tag.json")
[[ "$TAG_TYPE" == "commit" && "$TAG_SHA" == "$TARGET" ]] || {
  printf 'Tag/Release target mismatch: type=%s tag=%s release=%s\n' \
    "$TAG_TYPE" "$TAG_SHA" "$TARGET" >&2
  exit 1
}

[[ $(jq '.assets | length' "$RELEASE_JSON") -eq ${#EXPECTED_ASSETS[@]} ]] || {
  printf '%s\n' 'Stable Release does not contain the expected four assets:' >&2
  jq -r '.assets[].name' "$RELEASE_JSON" >&2
  exit 1
}

verify_digest() {
  local name=$1 expected actual count
  count=$(jq --arg name "$name" '[.assets[] | select(.name == $name)] | length' "$RELEASE_JSON")
  [[ "$count" -eq 1 ]] || {
    printf 'Expected exactly one asset named %s, got %s.\n' "$name" "$count" >&2
    exit 1
  }
  expected=$(jq -r --arg name "$name" '.assets[] | select(.name == $name) | .digest' "$RELEASE_JSON")
  [[ "$expected" =~ ^sha256:[0-9a-f]{64}$ ]] || {
    printf 'Missing GitHub SHA-256 digest for %s.\n' "$name" >&2
    exit 1
  }
  [[ -f "$WORK/assets/$name" ]] || {
    printf 'Downloaded asset is missing: %s\n' "$name" >&2
    exit 1
  }
  actual="sha256:$(shasum -a 256 "$WORK/assets/$name" | awk '{print $1}')"
  [[ "$actual" == "$expected" ]] || {
    printf 'Digest mismatch for %s: expected %s, got %s.\n' "$name" "$expected" "$actual" >&2
    exit 1
  }
  printf '%s  %s\n' "${actual#sha256:}" "$name" >>"$WORK/SHA256SUMS"
}

mkdir -p "$WORK/assets"
DOWNLOAD_STARTED=$SECONDS
python3 "$SOURCE_ROOT/.github/scripts/download-release-assets.py" \
  --repo "$REPOSITORY" --tag "$TAG" --release-json "$RELEASE_JSON" \
  --output "$WORK/assets" --cache "$CACHE_DIR" "${EXPECTED_ASSETS[@]}"
DOWNLOAD_SECONDS=$((SECONDS - DOWNLOAD_STARTED))

for asset in "${EXPECTED_ASSETS[@]}"; do
  verify_digest "$asset"
done

VERIFY_STARTED=$SECONDS

EXPECTED_URL="https://github.com/${REPOSITORY}/releases/download/${TAG}/${UPDATER}"
jq -e --arg version "$VERSION" --arg url "$EXPECTED_URL" '
  .version == $version and
  (.pub_date | type == "string" and length > 0) and
  (.platforms | keys == ["darwin-aarch64"]) and
  .platforms["darwin-aarch64"].url == $url and
  (.platforms["darwin-aarch64"].signature | type == "string" and length > 100)
' "$WORK/assets/$MANIFEST" >/dev/null

# Read the updater public key from the immutable release source.
if ! gh api "repos/$REPOSITORY/contents/.github/agent-gateway-updater.pub?ref=$TARGET" --jq .content 2>/dev/null \
  | base64 --decode >"$WORK/agent-gateway-updater.pub"; then
  gh api "repos/$REPOSITORY/contents/.github/agent-gateway-updater.pub?ref=$TARGET" --jq .content \
    | base64 --decode >"$WORK/agent-gateway-updater.pub"
fi
test -s "$WORK/agent-gateway-updater.pub"
node "$SOURCE_ROOT/.github/scripts/verify-updater-signature.mjs" \
  "$WORK/assets/$MANIFEST" "$WORK/agent-gateway-updater.pub" "$WORK/assets/$UPDATER"

mkdir -p "$WORK/updater"
tar -xzf "$WORK/assets/$UPDATER" -C "$WORK/updater"
UPDATER_APP=$(find "$WORK/updater" -maxdepth 2 -type d -name '*.app' -print -quit)
[[ -n "$UPDATER_APP" ]] || { printf '%s\n' 'Updater archive contains no app.' >&2; exit 1; }
bash "$SOURCE_ROOT/.github/scripts/verify-native-app.sh" "$UPDATER_APP" "$VERSION" arm64
cp -R "$UPDATER_APP/Contents/Resources" "$WORK/updater-resources"

hdiutil verify "$WORK/assets/$INSTALLER"
MOUNT=$(mktemp -d "${TMPDIR:-/tmp}/agent-gateway-${TAG}-mount.XXXXXX")
hdiutil attach -readonly -nobrowse -noautoopen -mountpoint "$MOUNT" "$WORK/assets/$INSTALLER" >/dev/null
DMG_APP="$MOUNT/Agent Gateway.app"
[[ -d "$DMG_APP" ]] || { printf '%s\n' 'DMG does not contain Agent Gateway.app.' >&2; exit 1; }
NATIVE_APP="$MOUNT/Agent Gateway.app"
bash "$SOURCE_ROOT/.github/scripts/verify-native-app.sh" "$NATIVE_APP" "$VERSION" arm64
test -s "$NATIVE_APP/Contents/Resources/instruction-files.json"
diff -qr "$WORK/updater-resources" "$NATIVE_APP/Contents/Resources" >/dev/null
cp -R "$NATIVE_APP/Contents/Resources" "$WORK/installer-resources"
[[ -L "$MOUNT/Applications" && "$(readlink "$MOUNT/Applications")" == /Applications ]] || {
  printf '%s\n' 'The installer is missing its Applications shortcut.' >&2
  exit 1
}
hdiutil detach "$MOUNT" >/dev/null
rmdir "$MOUNT"
MOUNT=""

mkdir -p "$WORK/cli"
tar -xzf "$WORK/assets/$CLI" -C "$WORK/cli"
CLI_BIN="$WORK/cli/bin/agent-gateway"
for resource in agents.json agent-catalog.json agent-launchers.json instruction-files.json provider-templates.json provider-models.json provider-runtime.json servers.json gateway-directory.json aliases.json surfaces.json version.txt AgentGateway.icns providers/aliases.json; do
  [[ -s "$WORK/cli/Resources/$resource" ]] || {
    printf 'CLI archive is missing required resource: %s\n' "$resource" >&2
    exit 1
  }
done
[[ -x "$CLI_BIN" ]] || { printf '%s\n' 'CLI archive is missing bin/agent-gateway.' >&2; exit 1; }
[[ "$(tr -d '[:space:]' <"$WORK/cli/Resources/version.txt")" == "$VERSION" ]] || {
  printf '%s\n' 'CLI archive resource version mismatch.' >&2
  exit 1
}
for resource in agents.json agent-catalog.json agent-launchers.json instruction-files.json provider-templates.json provider-models.json provider-runtime.json servers.json gateway-directory.json aliases.json surfaces.json providers/aliases.json; do
  jq -e . "$WORK/cli/Resources/$resource" >/dev/null || {
    printf 'CLI archive resource is invalid JSON: %s\n' "$resource" >&2
    exit 1
  }
done
jq -e '(.sha256 | type == "string" and test("^[0-9a-f]{64}$")) and (.protocols | type == "array" and length > 0) and (.providers | type == "array" and length > 0)' "$WORK/cli/Resources/provider-templates.json" >/dev/null
jq -e 'type == "object" and length > 0' "$WORK/cli/Resources/provider-models.json" >/dev/null
jq -e 'type == "object" and length > 0' "$WORK/cli/Resources/provider-runtime.json" >/dev/null
jq -e '(.servers | type == "array" and length > 0) and (.metadata.count == (.servers | length))' "$WORK/cli/Resources/servers.json" >/dev/null
for folder in agents emblems providers; do
  [[ -d "$WORK/cli/Resources/$folder" && -n "$(find "$WORK/cli/Resources/$folder" -type f -print -quit)" ]] || {
    printf 'CLI archive resource folder is empty: %s\n' "$folder" >&2
    exit 1
  }
done
[[ -n "$(find "$WORK/cli/Resources/agents" -type f \( -name '*.png' -o -name '*.svg' -o -name '*.ico' \) -print -quit)" ]] || {
  printf '%s\n' 'CLI archive has no agent icon resources.' >&2
  exit 1
}
CLI_ARCHS=$(lipo -archs "$CLI_BIN")
[[ " $CLI_ARCHS " == *" arm64 "* ]] || { printf 'CLI lacks arm64: %s\n' "$CLI_ARCHS" >&2; exit 1; }
[[ $("$CLI_BIN" --version) == "agent-gateway $VERSION" ]] || { printf '%s\n' 'Standalone CLI version mismatch.' >&2; exit 1; }
codesign --verify --strict "$CLI_BIN"
CLI_SIGNATURE=$(codesign -dv --verbose=4 "$CLI_BIN" 2>&1 || true)
[[ "$CLI_SIGNATURE" == *'Signature=adhoc'* ]] || { printf '%s\n' 'Standalone CLI is not ad-hoc signed.' >&2; exit 1; }
if [[ -f "$WORK/installer-resources/Runtime.tar.gz" ]] || [[ "$(printf '%s\n' "$VERSION" 5.12.0 | sort -V | head -1)" == 5.12.0 ]]; then
  bash "$SOURCE_ROOT/.github/scripts/check-runtime.sh" "$WORK/installer-resources/Runtime.tar.gz" "$VERSION"
  [[ ! -e "$WORK/cli/Resources/Runtime.tar.gz" ]]
fi
diff -qr -x Runtime.tar.gz "$WORK/installer-resources" "$WORK/cli/Resources" >/dev/null
mkdir -p "$WORK/isolated-home"
HOME="$WORK/isolated-home" GATEWAY_HOME="$WORK/isolated-home/workspace" \
  "$CLI_BIN" agents >"$WORK/cli-agents.json"
jq -e 'type == "array" and length > 0' "$WORK/cli-agents.json" >/dev/null
HOME="$WORK/isolated-home" GATEWAY_HOME="$WORK/isolated-home/workspace" \
  "$CLI_BIN" library mcp >"$WORK/cli-mcps.json"
jq -e 'type == "array" and length > 0' "$WORK/cli-mcps.json" >/dev/null

latest_tag=$(gh api "repos/$REPOSITORY/releases/latest" --jq .tag_name)
[[ "$latest_tag" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]]
expected_latest=$(gh api --paginate --slurp "repos/$REPOSITORY/releases?per_page=100" | jq -er '[.[][] | select(.draft == false and .prerelease == false and (.tag_name | test("^v[0-9]+\\.[0-9]+\\.[0-9]+$")))] | sort_by(.tag_name | ltrimstr("v") | split(".") | map(tonumber)) | last.tag_name')
[[ "$latest_tag" == "$expected_latest" ]] || { echo 'Latest channel does not point at greatest stable version.' >&2; exit 1; }

VERIFY_SECONDS=$((SECONDS - VERIFY_STARTED))
TOTAL_SECONDS=$((SECONDS - SCRIPT_STARTED))
printf '\nAgent Gateway stable release verification: PASS\n'
printf 'release: %s\ntag: %s\ntarget: %s\nversion: %s\n' \
  "$(jq -r .url "$RELEASE_JSON")" "$TAG" "$TARGET" "$VERSION"
cat "$WORK/SHA256SUMS"
printf 'timing.wait_seconds: %s\n' "$WAIT_SECONDS"
printf 'timing.download_seconds: %s\n' "$DOWNLOAD_SECONDS"
printf 'timing.verify_seconds: %s\n' "$VERIFY_SECONDS"
printf 'timing.total_seconds: %s\n' "$TOTAL_SECONDS"
