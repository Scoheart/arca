import assert from "node:assert/strict";
import { readFile, readdir } from "node:fs/promises";
import { dirname, join, resolve } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");

async function read(relativePath) {
  return readFile(join(root, relativePath), "utf8");
}

test("quality remains paused and cannot run producers or mutate releases", async () => {
  const workflow = await read(".github/workflows/quality-monitor.yml");
  assert.match(workflow, /on:\s*\n\s+workflow_dispatch:/);
  assert.doesNotMatch(workflow, /\n\s+(?:push|pull_request|schedule):/);
  assert.match(workflow, /permissions:\s*\n\s+contents: read/);
  assert.match(workflow, /jobs:\s*\n\s+paused:/);
  assert.doesNotMatch(workflow, /\n\s+(?:rust|tauri|desktop|website|verify|monitor):/);
  assert.doesNotMatch(workflow, /cargo (?:test|clippy|fmt)|npm (?:test|run)|gh (?:api|workflow)|secrets\./);
});

test("one explicit main release request creates one Draft and hands off to the local Mac", async () => {
  const workflow = await read(".github/workflows/direct-stable-release.yml");
  assert.doesNotMatch(workflow, /\n  push:/);
  assert.match(workflow, /workflow_dispatch:/);
  assert.match(workflow, /release_type:[\s\S]*required:\s*true/);
  assert.match(workflow, /options:\s*\[patch, minor, major\]/);
  assert.match(workflow, /release-version\.mjs prepare-direct --source "\$SOURCE_SHA" --bump "\$RELEASE_TYPE"/);
  assert.match(workflow, /git add \\\n            version\.txt \\\n            CHANGELOG\.md \\\n            apps\/website/);
  assert.doesNotMatch(workflow, /Cargo|cargo|apps\/desktop|src-tauri|package-lock/);
  assert.match(workflow, /gh api --method POST "repos\/\$GITHUB_REPOSITORY\/releases"/);
  assert.match(workflow, /-F draft=true/);
  assert.match(workflow, /git tag "\$RELEASE_TAG" "\$RELEASE_SHA"/);
  assert.doesNotMatch(workflow, /gh workflow run|actions: write|runs-on: macos/);
  assert.match(workflow, /release-local\.sh/);
});

test("native stable build creates only the Swift app, native CLI and four new assets", async () => {
  const workflow = await read(".github/workflows/build-desktop.yml");
  const publisher = await read(".github/scripts/publish-release-assets.sh");
  const verifier = await read(".github/scripts/verify-stable-release.sh");
  const appVerifier = await read(".github/scripts/verify-native-app.sh");
  const cliSource = await read("apps/macos/Sources/GatewayCLI/main.swift");
  const workspaceSource = await read("apps/macos/Sources/GatewayCore/GatewayWorkspaceStore.swift");
  const providerPacks = await read("scripts/provider-packs.mjs");
  const providerSync = await read("scripts/sync-provider-catalog.mjs");
  const local = await read("scripts/release-local.sh");
  assert.match(workflow, /runs-on:\s*ubuntu-latest/);
  assert.doesNotMatch(workflow, /runs-on: macos|swift build|xcodebuild|tar -x|hdiutil/);
  assert.match(workflow, /sha256sum --check/);
  assert.match(workflow, /inputs\.source_sha/);
  assert.match(local, /git archive/);
  assert.match(local, /swift build/);
  assert.match(local, /assemble-native-app\.sh/);
  assert.match(local, /assemble-native-cli\.sh/);
  assert.match(local, /verify-native-app\.sh/);
  assert.match(local, /build-native-dmg\.sh/);
  assert.match(local, /gh release upload/);
  assert.doesNotMatch(local, /--clobber|TAURI_SIGNING_PRIVATE_KEY|gh release edit/);
  assert.match(local, /gh workflow run build-desktop\.yml/);
  assert.match(local, /agent-gateway_\$\{tag\}_aarch64-apple-darwin\.tar\.gz/);
  assert.match(workflow, /TAURI_SIGNING_PRIVATE_KEY:\s*\$\{\{ secrets\.TAURI_SIGNING_PRIVATE_KEY \}\}/);
  assert.match(workflow, /TAURI_SIGNING_PRIVATE_KEY_PASSWORD:\s*\$\{\{ secrets\.TAURI_SIGNING_PRIVATE_KEY_PASSWORD \}\}/);
  assert.match(workflow, /test -n "\$TAURI_SIGNING_PRIVATE_KEY"/);
  assert.doesNotMatch(workflow, /test -n "\$TAURI_SIGNING_PRIVATE_KEY_PASSWORD"/);
  assert.match(workflow, /--app-version "\$VERSION"/);
  assert.doesNotMatch(workflow, /--private-key|--password|tauri build|latest\.json|apps\/desktop\/node_modules/);
  assert.match(workflow, /npm ci --prefix \.github\/updater-signer/);
  assert.match(workflow, /agent-gateway-update\.json/);
  assert.match(workflow, /Agent-Gateway-\$\{RELEASE_TAG\}-macOS-/);
  assert.match(publisher, /agent-gateway-update\.json/);
  assert.doesNotMatch(publisher, /latest\.json|--clobber/);
  assert.match(publisher, /make_latest=legacy/);
  assert.match(verifier, /keys == \["darwin-aarch64"\]/);
  assert.match(verifier, /agent-gateway-updater\.pub/);
  assert.match(verifier, /bin\/agent-gateway/);
  assert.match(verifier, /cli-mcps\.json/);
  assert.match(appVerifier, /instruction-files\.json/);
  assert.match(cliSource, /deletingLastPathComponent\(\)\.deletingLastPathComponent\(\)\.appending\(path: "Resources\/version\.txt"\)/);
  assert.match(cliSource, /GatewayInstructionsStore\(resources: resourceRoot\(\)\)/);
  assert.match(workspaceSource, /executable\.deletingLastPathComponent\(\)\.deletingLastPathComponent\(\)\.appending\(path: "Resources"\)/);
  assert.match(providerPacks, /index\.version !== 4/);
  assert.doesNotMatch(providerPacks, /index\.version !== [23]/);
  assert.match(providerPacks, /model\.free === true/);
  assert.match(providerSync, /free: model\.free === true/);
  for (const resource of ["provider-templates", "provider-models", "provider-runtime"]) {
    assert.match(local, new RegExp(`${resource}`));
    assert.match(verifier, new RegExp(`${resource}\\.json`));
    assert.match(appVerifier, new RegExp(`${resource}\\.json`));
  }
  assert.doesNotMatch(verifier, /Arca\.app|latest\.json|tauri\.conf\.json|native-source/);
});

test("every repository Action uses an immutable commit", async () => {
  const workflowDirectory = join(root, ".github", "workflows");
  const workflowNames = (await readdir(workflowDirectory)).filter((name) =>
    name.endsWith(".yml"),
  );

  for (const workflowName of workflowNames) {
    const workflow = await read(`.github/workflows/${workflowName}`);
    for (const match of workflow.matchAll(/^\s*uses:\s*([^\s#]+).*$/gm)) {
      const action = match[1];
      if (action.startsWith("./")) continue;
      if (action.startsWith("docker://")) {
        assert.match(action, /@sha256:[0-9a-f]{64}$/);
        continue;
      }
      const separator = action.lastIndexOf("@");
      assert.notEqual(separator, -1, `${workflowName}: ${action}`);
      assert.match(
        action.slice(separator + 1),
        /^[0-9a-f]{40}$/,
        `${workflowName}: ${action}`,
      );
    }
  }
});

function ruleByType(ruleset, type) {
  const rule = ruleset.rules.find((candidate) => candidate.type === type);
  assert.ok(rule, `${ruleset.name}: missing ${type} rule`);
  return rule;
}

test("stable tag Ruleset allows creation but blocks mutation", async () => {
  const ruleset = JSON.parse(await read(".github/rulesets/tags.json"));

  assert.equal(ruleset.target, "tag");
  assert.equal(ruleset.enforcement, "evaluate");
  assert.deepEqual(ruleset.bypass_actors, []);
  assert.deepEqual(ruleset.conditions.ref_name.include, ["refs/tags/v*"]);
  const types = ruleset.rules.map((rule) => rule.type);
  assert.ok(!types.includes("creation"));
  for (const type of ["update", "deletion", "non_fast_forward"]) {
    assert.ok(types.includes(type));
  }
  assert.equal(
    ruleByType(ruleset, "update").parameters.update_allows_fetch_and_merge,
    false,
  );
});
