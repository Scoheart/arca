import assert from "node:assert/strict";
import { mkdtemp, mkdir, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";

import { collectVersionMismatches, nextReleaseVersion } from "./release-version.mjs";

async function createFixture({ version = "1.2.18", referenceVersion = version } = {}) {
  const root = await mkdtemp(join(tmpdir(), "agent-gateway-release-version-"));
  const referenceDirectory = join(root, "apps", "website", ".vitepress");
  await mkdir(referenceDirectory, { recursive: true });
  await writeFile(join(root, "version.txt"), `${version}\n`);
  await writeFile(
    join(referenceDirectory, "reference.json"),
    `${JSON.stringify({ version: referenceVersion }, null, 2)}\n`,
  );
  return root;
}

test("release version metadata contains only the version source and website reference", async () => {
  const root = await createFixture();
  assert.deepEqual(await collectVersionMismatches(root), []);
});

test("uses the explicitly selected semantic release scope", () => {
  assert.equal(nextReleaseVersion("1.8.239", "patch"), "1.8.240");
  assert.equal(nextReleaseVersion("1.8.239", "minor"), "1.9.0");
  assert.equal(nextReleaseVersion("1.8.239", "major"), "2.0.0");
  assert.equal(nextReleaseVersion("12.0.99999999999999999999", "patch"), "12.0.100000000000000000000");
  assert.throws(() => nextReleaseVersion("v1.8.5", "patch"), /invalid semantic version/);
  for (const scope of [undefined, "", "auto", "toString"]) {
    assert.throws(() => nextReleaseVersion("1.8.239", scope), /release type must be/);
  }
});

test("reports a website reference version mismatch", async () => {
  const root = await createFixture({ referenceVersion: "1.2.17" });
  const mismatches = await collectVersionMismatches(root);
  assert.ok(mismatches.some((message) => message.includes("reference.json.version")));
});

test("rejects a stable tag that does not match the version source", async () => {
  const root = await createFixture();
  const mismatches = await collectVersionMismatches(root, { stableTag: "v1.2.17" });
  assert.ok(mismatches.some((message) => message.includes("stable tag")));
});

test("rejects malformed version.txt values", async () => {
  const root = await createFixture({ version: "v1.2.18" });
  await assert.rejects(collectVersionMismatches(root), /version\.txt must contain/);
});
