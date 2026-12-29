#!/usr/bin/env node

import { execFileSync } from "node:child_process";
import { readFile, writeFile } from "node:fs/promises";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const VERSION_PATTERN = /^\d+\.\d+\.\d+$/;
const TAG_PATTERN = /^v(\d+\.\d+\.\d+)$/;
const REPOSITORY_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");

export function nextReleaseVersion(version, releaseType) {
  const match = version.match(/^(\d+)\.(\d+)\.(\d+)$/);
  if (!match) throw new Error(`invalid semantic version: ${JSON.stringify(version)}`);
  const index = ["major", "minor", "patch"].indexOf(releaseType);
  if (index < 0) throw new Error("release type must be major, minor, or patch");
  const parts = match.slice(1).map(BigInt);
  parts[index] += 1n;
  parts.fill(0n, index + 1);
  return parts.join(".");
}

async function expectedVersion(root) {
  const version = (await readFile(join(root, "version.txt"), "utf8")).trim();
  if (!VERSION_PATTERN.test(version)) throw new Error("version.txt must contain MAJOR.MINOR.PATCH");
  return version;
}

export async function collectVersionMismatches(root = REPOSITORY_ROOT, { stableTag } = {}) {
  const version = await expectedVersion(root);
  const referencePath = join(root, "apps/website/.vitepress/reference.json");
  const reference = JSON.parse(await readFile(referencePath, "utf8"));
  const mismatches = [];
  if (reference.version !== version) {
    mismatches.push(`apps/website/.vitepress/reference.json.version: expected ${version}, got ${reference.version}`);
  }
  if (stableTag !== undefined) {
    const match = stableTag.match(TAG_PATTERN);
    if (!match) mismatches.push(`stable tag must match vMAJOR.MINOR.PATCH, received ${JSON.stringify(stableTag)}`);
    else if (match[1] !== version) mismatches.push(`stable tag ${stableTag} does not match version ${version}`);
  }
  return mismatches;
}

function updateReference(contents, version, path) {
  const parsed = JSON.parse(contents);
  if (typeof parsed.version !== "string") throw new Error(`${path}.version must be a string`);
  parsed.version = version;
  return `${JSON.stringify(parsed, null, 2)}\n`;
}

function changelogCommits(root, previousVersion, sourceSha) {
  const range = `v${previousVersion}..${sourceSha}`;
  const output = execFileSync("git", ["log", "--reverse", "--format=%H%x09%s", range], {
    cwd: root,
    encoding: "utf8",
  }).trim();
  if (!output) throw new Error(`no commits found in ${range}`);
  return output.split("\n").map((line) => {
    const separator = line.indexOf("\t");
    if (separator !== 40) throw new Error(`unexpected git log entry in ${range}`);
    const sha = line.slice(0, separator);
    const title = line.slice(separator + 1).replaceAll("[", "\\[");
    return `* ${title} ([${sha.slice(0, 7)}](https://github.com/Scoheart/agent-gateway/commit/${sha}))`;
  });
}

export async function prepareDirectRelease(root, sourceSha, releaseType) {
  if (!/^[0-9a-f]{40}$/.test(sourceSha)) throw new Error("prepare-direct requires a full lowercase commit SHA");
  execFileSync("git", ["cat-file", "-e", `${sourceSha}^{commit}`], { cwd: root, stdio: "pipe" });
  const versionPath = join(root, "version.txt");
  const previousVersion = await expectedVersion(root);
  const version = nextReleaseVersion(previousVersion, releaseType);
  const referencePath = join(root, "apps/website/.vitepress/reference.json");
  const reference = await readFile(referencePath, "utf8");
  await writeFile(referencePath, updateReference(reference, version, referencePath));
  await writeFile(versionPath, `${version}\n`);

  const changelogPath = join(root, "CHANGELOG.md");
  const changelog = await readFile(changelogPath, "utf8");
  const heading = "# Changelog\n";
  if (!changelog.startsWith(heading)) throw new Error("CHANGELOG.md must start with # Changelog");
  if (changelog.includes(`## [${version}]`)) throw new Error(`CHANGELOG.md already contains ${version}`);
  const date = new Date().toISOString().slice(0, 10);
  const commits = changelogCommits(root, previousVersion, sourceSha);
  const entry = [
    "",
    `## [${version}](https://github.com/Scoheart/agent-gateway/compare/v${previousVersion}...v${version}) (${date})`,
    "",
    "### Changes",
    "",
    ...commits,
    "",
  ].join("\n");
  await writeFile(changelogPath, `${heading}${entry}${changelog.slice(heading.length)}`);
  await check(root);
  console.log(`Prepared direct stable version ${version}.`);
  return version;
}

async function check(root, stableTag) {
  const mismatches = await collectVersionMismatches(root, { stableTag });
  if (mismatches.length) {
    for (const mismatch of mismatches) console.error(`- ${mismatch}`);
    throw new Error(`release version check failed with ${mismatches.length} error(s)`);
  }
  console.log("Release version metadata is consistent.");
}

function parseArguments(argv) {
  const [command, ...args] = argv;
  let root = REPOSITORY_ROOT;
  let stableTag;
  let sourceSha;
  let releaseType;
  for (let index = 0; index < args.length; index += 1) {
    if (args[index] === "--root" && args[index + 1]) root = resolve(args[++index]);
    else if (args[index] === "--tag" && args[index + 1]) stableTag = args[++index];
    else if (args[index] === "--source" && args[index + 1]) sourceSha = args[++index];
    else if (args[index] === "--bump" && args[index + 1]) releaseType = args[++index];
    else throw new Error(`unknown argument: ${args[index]}`);
  }
  return { command, root, stableTag, sourceSha, releaseType };
}

async function main() {
  const { command, root, stableTag, sourceSha, releaseType } = parseArguments(process.argv.slice(2));
  if (command === "check") await check(root, stableTag);
  else if (command === "prepare-direct") {
    if (sourceSha === undefined) throw new Error("prepare-direct requires --source");
    if (releaseType === undefined) throw new Error("prepare-direct requires --bump <patch|minor|major>");
    await prepareDirectRelease(root, sourceSha, releaseType);
  } else throw new Error("usage: node scripts/release-version.mjs <check|prepare-direct> [options]");
}

const isEntrypoint = process.argv[1] && pathToFileURL(resolve(process.argv[1])).href === import.meta.url;
if (isEntrypoint) main().catch((error) => {
  console.error(error.message);
  process.exitCode = 1;
});
