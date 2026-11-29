import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, renameSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("..", import.meta.url));
const target = join(root, "packages", "data", "ArcaProviders.json");
const arguments_ = process.argv.slice(2);
const check = arguments_.length === 1 && arguments_[0] === "--check";
if (arguments_.length && !check) throw new Error("Usage: npm run catalog:sync -- [--check]");

execFileSync("cargo", ["build", "--locked", "-p", "arca-cli"], { cwd: root, stdio: "inherit" });
const metadata = JSON.parse(execFileSync("cargo", ["metadata", "--locked", "--no-deps", "--format-version", "1"], {
  cwd: root,
  encoding: "utf8",
}));
const cli = join(metadata.target_directory, "debug", process.platform === "win32" ? "arca.exe" : "arca");

const home = mkdtempSync(join(tmpdir(), "arca-export-catalog-"));
let contents;
try {
  const run = (...args) => execFileSync(cli, args, {
    cwd: root,
    encoding: "utf8",
    env: { PATH: process.env.PATH, HOME: home, ARCA_HOME: join(home, ".arca"), ARCA_NO_UPDATE_CHECK: "1" },
    maxBuffer: 8 * 1024 * 1024,
  });
  const { providers } = JSON.parse(run("model", "provider", "templates", "--json")).data;
  if (!Array.isArray(providers) || !providers.length) {
    throw new Error("Unrecognized Arca Provider catalog");
  }
  const protocols = JSON.parse(readFileSync(join(root, "packages", "data", "model-protocols.json"), "utf8"));
  const templates = providers.map(({ id, name, base_url, default_base_url, default_protocol,
    default_auth_requirement, protocols: routes, setup }) => ({
    id, name, base_url, default_base_url, default_protocol, default_auth_requirement, protocols: routes, setup,
  }));
  contents = JSON.stringify({ protocols, providers: templates }, null, 2) + "\n";
} finally {
  rmSync(home, { force: true, recursive: true });
}

if (check) {
  if (readFileSync(target, "utf8") !== contents) {
    throw new Error("Provider catalog is out of date. Run npm run catalog:sync.");
  }
  console.log("Shared Provider catalog is current");
} else {
  const staging = mkdtempSync(join(dirname(target), ".provider-catalog-"));
  try {
    const staged = join(staging, "ArcaProviders.json");
    writeFileSync(staged, contents);
    renameSync(staged, target);
  } finally {
    rmSync(staging, { force: true, recursive: true });
  }
  console.log("Updated packages/data/ArcaProviders.json");
}
